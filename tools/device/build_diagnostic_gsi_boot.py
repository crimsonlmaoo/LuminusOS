#!/usr/bin/env python3
"""Build the HZOS-patched legacy diagnostic boot image for GSI testing (offline).

Why this exists
---------------
The LineageOS 21 TrebleDroid GSI used by HZOS has a patched init whose
LoadProperties() unconditionally forces ro.apex.updatable to "true", so the two
mount namespaces (bootstrap/default) cannot be collapsed with build.prop
overrides. The stock v134 diagnostic boot image mounts the flattened APEXes
(/system/system_ext/apex/*) from its compat helper only in the bootstrap
namespace; PID1 switches to the default namespace before post-fs-data, leaving
/apex/com.android.runtime and /apex/com.android.sdkext missing there. Then
linkerconfig, derive_sdk, derive_classpath and APEX rc parsing fail and zygote
aborts with an empty BOOTCLASSPATH.

What this changes
-----------------
Starting from the v134 diagnostic boot image (kernel, DTBs, all tracking/CIL
assets unchanged) this rebuilds two userspace files:

1. /init (claude-overlay-init + compat.c): after staging the static apex helper
   to /dev/claude-apex-setup, preserve /system/bin/apexd as
   /dev/claude-real-apexd and bind the helper over /system/bin/apexd. init
   special-cases the path "/system/bin/apexd" to run in PID1's current mount
   namespace, so the late-fs `apexd` service (after enter_default_mount_ns)
   runs the helper inside the default namespace.

2. /claude-apex-setup.elf (apex_setup.c): in the non-`--bootstrap` run it
   mounts the flattened APEXes into the default namespace but skips modules that
   also ship as /system/apex/<name>.capex (those are left to the real apexd so
   PackageManager can scan them), then execs the real /dev/claude-real-apexd.
   The `--bootstrap` run keeps mounting all flattened APEXes in the bootstrap
   namespace for early boot.

The staged init rc (claude-apexd-v114.rc) is adjusted so `apexd-snapshotde`
runs the real apexd (/dev/claude-real-apexd --snapshotde). `apexd` keeps
`interface aidl apexservice`, as in AOSP: apexd exits when idle and servicemanager
restarts it through that line. The helper then execs the real apexd directly.

Tested result (2026-12-30): GSI boots to sys.boot_completed=1 in ~22 s with
HZOS Shell as HOME, all four Oculus framework jars visible, and a re-signed
v71 VrShell (manifest patched with <uses-library com.oculus.os.platform>)
launching without class errors.

SAFETY: offline only; no adb/fastboot/device access. Boot the output only via
`fastboot boot` (temporary RAM boot) with the one-shot DSU image.
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import os
import shutil
import struct
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "boot"))
import bootimg  # type: ignore  # noqa: E402

DEFAULT_BASE_IMAGE = os.environ.get("LUMINUS_DIAGNOSTIC_BASE_IMAGE")
DEFAULT_SOURCE_DIR = REPO / "src"
DEFAULT_CLANG = os.environ.get("ANDROID_NDK_CLANG")
DEFAULT_OUTPUT = REPO / "artifacts" / "boot" / "hzos-diagnostic-v137-apexflat.img"
BIND_HELPER_BLOCK = r'''  // HZOS: bind the static apex helper over /system/bin/apexd. init special-cases the path
  // "/system/bin/apexd" to run in PID1's current mount namespace, so the late-fs `apexd`
  // service (after enter_default_mount_ns) mounts flattened APEXes in the DEFAULT namespace.
  {
    int rfd = open("system/bin/apexd", O_RDONLY | O_CLOEXEC);
    if (rfd >= 0) {
      int wfd = open("dev/claude-real-apexd", O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0755);
      if (wfd >= 0) {
        char ab[16384]; ssize_t an;
        while ((an = read(rfd, ab, sizeof(ab))) > 0) write(wfd, ab, an);
        fsync(wfd); close(wfd); chmod("dev/claude-real-apexd", 0755);
      } else compat_note("preserve real apexd open failed", errno);
      close(rfd);
      if (mount("dev/claude-apex-setup", "system/bin/apexd", NULL, MS_BIND, NULL))
        compat_note("bind claude-apex-setup over system/bin/apexd failed", errno);
      else compat_note("system/bin/apexd bound to helper OK", 0);
    } else compat_note("system/bin/apexd open failed", errno);
  }
'''

HELPER_OLD_MAIN = '''int main(int argc, char **argv) {
  (void)argc; (void)argv;
  klog("entered main v123 bootstrap helper", 0, 0);
  setup_apexes();
  mask_devicelock_feature();
  write_static_ld_config();
  ensure_ext4_data();
  klog("v123 bootstrap helper done (leaving apexd.status to real apexd)", 0, 0);
  return 0;
}'''

HELPER_NEW_MAIN = '''int main(int argc, char **argv) {
  int bootstrap = (argc > 1 && argv[1] && strcmp(argv[1], "--bootstrap") == 0);
  if (argc > 1 && argv[1] && strcmp(argv[1], "--snapshotde") == 0) return 0;
  klog("entered main hzos apex helper", bootstrap ? 1 : 0, 0);
  /* On-demand restart after boot: the APEXes are mounted, only the binder service is needed. */
  char status[PROP_VALUE_MAX] = {0};
  __system_property_get("apexd.status", status);
  if (!bootstrap && (!strcmp(status, "activated") || !strcmp(status, "ready"))) {
    execl("/dev/claude-real-apexd", "apexd", (char*)NULL);
    klog("exec real apexd failed", errno, 0);
    return 1;
  }
  if (!bootstrap) g_skip_compressed = 1;
  setup_apexes();
  mask_devicelock_feature();
  write_static_ld_config();
  ensure_ext4_data();
  if (bootstrap) {
    klog("hzos apex helper bootstrap done", 0, 0);
    return 0;
  }
  klog("hzos apex helper exec real apexd", 0, 0);
  execl("/dev/claude-real-apexd", "apexd", (char*)NULL);
  __system_property_set("apexd.status", "activated");
  klog("exec real apexd failed", errno, 0);
  return 0;
}'''


def patch_tls_align(data: bytes) -> bytes:
    b = bytearray(data)
    phoff = struct.unpack_from("<Q", b, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", b, 54)
    for i in range(phnum):
        p = phoff + i * phentsize
        if struct.unpack_from("<I", b, p)[0] == 7:
            struct.pack_into("<Q", b, p + 48, 64)
    return bytes(b)


WIFI_FEATURE = r'"    <feature name=\"android.hardware.wifi\" />\n"'
WIFI_DIRECT_FEATURE = r'"    <feature name=\"android.hardware.wifi.direct\" />\n"'


def patch_compat(text: str) -> str:
    if WIFI_DIRECT_FEATURE not in text:
        if text.count(WIFI_FEATURE) != 1:
            raise SystemExit("compat.c wifi feature line not found exactly once")
        text = text.replace(WIFI_FEATURE, WIFI_FEATURE + " " + WIFI_DIRECT_FEATURE, 1)
    anchor = '''      fsync(out); close(out); chmod("dev/claude-apex-setup", 0755);
      compat_note("dev/claude-apex-setup staged OK", access("dev/claude-apex-setup", X_OK));
    } else compat_note("dev/claude-apex-setup open failed", errno);
    close(asetup_fd);
  } else compat_note("asetup ramdisk fd missing", errno);
'''
    if text.count(anchor) != 1:
        raise SystemExit("compat.c anchor not found exactly once")
    return text.replace(anchor, anchor + BIND_HELPER_BLOCK, 1)


def patch_helper(text: str) -> str:
    if text.count(HELPER_OLD_MAIN) != 1:
        raise SystemExit("apex_setup.c main() not found exactly once")
    text = text.replace(HELPER_OLD_MAIN, HELPER_NEW_MAIN, 1)
    marker = "static void setup_apexes(void) {\n"
    if text.count(marker) != 1:
        raise SystemExit("apex_setup.c setup_apexes() not found exactly once")
    text = text.replace(marker, "static int g_skip_compressed = 0;\n\n" + marker, 1)
    loop_old = "    if (stat(src, &st) || !S_ISDIR(st.st_mode)) continue;\n"
    loop_new = loop_old + '''    if (g_skip_compressed) {
      char cp[600];
      snprintf(cp, sizeof(cp), "/system/apex/%s.capex", e->d_name);
      if (access(cp, F_OK) == 0) continue;
    }
'''
    if text.count(loop_old) != 1:
        raise SystemExit("apex_setup.c setup loop not found exactly once")
    return text.replace(loop_old, loop_new, 1)


def patch_rc(data: bytes) -> bytes:
    old_snap = b"service apexd-snapshotde /system/bin/apexd --snapshotde"
    new_snap = b"service apexd-snapshotde /dev/claude-real-apexd --snapshotde"
    iface = b"service apexd /system/bin/apexd\n    interface aidl apexservice\n"
    if data.count(old_snap) != 1 or data.count(iface) != 1:
        raise SystemExit("claude-apexd-v114.rc anchors not found exactly once")
    return data.replace(old_snap, new_snap)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-image", type=pathlib.Path,
                    default=pathlib.Path(DEFAULT_BASE_IMAGE) if DEFAULT_BASE_IMAGE else None,
                    help="v134 diagnostic boot image; pass --base-image or set LUMINUS_DIAGNOSTIC_BASE_IMAGE")
    ap.add_argument("--source-dir", type=pathlib.Path, default=DEFAULT_SOURCE_DIR,
                    help="repository src root containing wrapper/ and apex-helper/")
    ap.add_argument("--clang", type=pathlib.Path,
                    default=pathlib.Path(DEFAULT_CLANG) if DEFAULT_CLANG else None,
                    help="Android NDK clang (or set ANDROID_NDK_CLANG)")
    ap.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    ap.add_argument("--work-dir", type=pathlib.Path, default=None, help="scratch dir (default: temp)")
    args = ap.parse_args(argv)    if args.base_image is None:
        ap.error("pass --base-image or set LUMINUS_DIAGNOSTIC_BASE_IMAGE")
    if args.clang is None:
        ap.error("pass --clang or set ANDROID_NDK_CLANG")

    base_image = args.base_image.resolve()
    source_root = args.source_dir.resolve()
    output = args.output.resolve()
    compat_source = source_root / "wrapper" / "compat.c"
    apex_source = source_root / "apex-helper" / "apex_setup.c"
    init_source = source_root / "wrapper" / "claude-overlay-init.c"
    for p in (base_image, compat_source, apex_source, init_source, args.clang):
        if not p.exists():
            print(f"error: missing input {p}", file=sys.stderr)
            return 2
    if output == base_image:
        print("error: output must not overwrite the input image", file=sys.stderr)
        return 2
    work = args.work_dir.resolve() if args.work_dir else pathlib.Path(
        __import__("tempfile").mkdtemp(prefix="hzos-diag-boot-"))
    work.mkdir(parents=True, exist_ok=True)

    (work / "compat.c").write_text(patch_compat(compat_source.read_text(encoding="utf-8")), encoding="utf-8")
    (work / "apex_setup.c").write_text(patch_helper(apex_source.read_text(encoding="utf-8")), encoding="utf-8")
    shutil.copyfile(init_source, work / "claude-overlay-init.c")

    def compile_c(src: pathlib.Path, out: pathlib.Path, *extra: str) -> bytes:
        subprocess.run([str(args.clang), "--target=aarch64-linux-android28", "-static", "-O2",
                        *extra, "-o", str(out), str(src)], check=True)
        return patch_tls_align(out.read_bytes())

    init_bytes = compile_c(work / "claude-overlay-init.c", work / "init.raw", "-DSENSORS_HAL_FIX_MODE=3")
    helper_bytes = compile_c(work / "apex_setup.c", work / "helper.raw")

    image = bootimg.BootImage.parse(base_image.read_bytes())
    entries = bootimg.read_cpio(bootimg.unzip_ramdisk(image.ramdisk))
    seen = set()
    for entry in entries:
        if entry.name == "init":
            entry.data = init_bytes
            seen.add("init")
        elif entry.name == "claude-apex-setup.elf":
            entry.data = helper_bytes
            seen.add("helper")
        elif entry.name == "claude-apexd-v114.rc":
            entry.data = patch_rc(entry.data)
            seen.add("rc")
    missing = {"init", "helper", "rc"} - seen
    if missing:
        print(f"error: base ramdisk is missing expected entries: {sorted(missing)}", file=sys.stderr)
        return 3
    image.ramdisk = bootimg.zip_ramdisk(entries)
    image.id = image.compute_id()
    data = image.pack()
    problems = bootimg.verify(data)
    if problems:
        print("error: output failed bootimg verify:", "; ".join(problems), file=sys.stderr)
        return 4
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    print(f"init={len(init_bytes)} helper={len(helper_bytes)} ramdisk_gz={len(image.ramdisk)}")
    print(f"wrote {output} ({len(data)} bytes) sha256={hashlib.sha256(data).hexdigest()}")
    print("bootimg verify: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
