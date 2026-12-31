#!/usr/bin/env python3
"""Assemble the HZOS Oculus v71 staging tree (system_ext additions) offline.

Reads the read-only v71 partition images under --v71-root, the shim libraries
built by build_shims.py, the merged platform jar and the patched VrShell APK
built by ui/v71-port/build_vrshell_v71ui.py, and writes a mirror of the files
that are staged into a DSU system_ext image (and documented in
docs/OOCULUS_SERVICES.md / docs/VRSHELL_RUNTIME.md):

  system/system_ext/hzos_oculus/bin/{settingsserver,vrfocusserver}
  system/system_ext/hzos_oculus/lib64/*.so              (v71 private libs + shims)
  system/system_ext/bin/hzos_{settingsserver,vrfocusserver}
  system/system_ext/framework/com.oculus.os.platform.jar (merged single-dex jar)
  system/system_ext/priv-app/VrShell/VrShell.apk          (v71ui hardened APK)
  system/system_ext/etc/permissions/com.oculus.vrshell-hzos.xml
  system/etc/init/hzos-oculus.rc

Nothing here touches a device and nothing proprietary is written to tracked
paths (outputs stay under ignored artifacts/). A stage_manifest.json lists each
file's target path, mode, size and SHA-256 for the image builder / push script.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_V71_ROOT = REPO / "artifacts" / "ota" / "extracted" / "q2_51203760112800150"
DEFAULT_SHIM_DIR = REPO / "artifacts" / "oculus-services" / "shim"
DEFAULT_WORK_DIR = REPO / "artifacts" / "v71-quick" / "work"
DEFAULT_OUT = REPO / "artifacts" / "oculus-services" / "stage"

# (partition, source path inside the partition, target relative to stage/system_ext or system tree)
# Source paths confirmed by listing the v71 images with the repository Ext4Image reader.
V71_FILES = [
    ("system_ext", "bin/settingsserver", "system_ext/hzos_oculus/bin/settingsserver", 0o755),
    ("system", "system/bin/vrfocusserver", "system_ext/hzos_oculus/bin/vrfocusserver", 0o755),
    ("system_ext", "lib64/libpreferencesservice.so", "system_ext/hzos_oculus/lib64/libpreferencesservice.so", 0o644),
    ("system_ext", "lib64/libkvstore.so", "system_ext/hzos_oculus/lib64/libkvstore.so", 0o644),
    ("system_ext", "lib64/libhzos.meta.so", "system_ext/hzos_oculus/lib64/libhzos.meta.so", 0o644),
    ("system", "system/lib64/libosutils.so", "system_ext/hzos_oculus/lib64/libosutils.so", 0o644),
    ("system", "system/lib64/libuserutil.so", "system_ext/hzos_oculus/lib64/libuserutil.so", 0o644),
    ("system", "system/lib64/libvrfocus_interface-cpp.so",
     "system_ext/hzos_oculus/lib64/libvrfocus_interface-cpp.so", 0o644),
    ("system", "system/lib64/libprotobuf-cpp-full.so", "system_ext/hzos_oculus/lib64/libprotobuf-cpp-full.so", 0o644),
]
SHIM_LIBS = [
    "libhzos_binder_compat.so",
    "libinsights.so",
    "libreportstatsevent.so",
    "libepsclient.so",
]
EXTRA_FILES = [
    (HERE / "hzos-oculus.rc", "system/etc/init/hzos-oculus.rc", 0o644),
    (HERE / "com.oculus.vrshell-hzos.xml", "system_ext/etc/permissions/com.oculus.vrshell-hzos.xml", 0o644),
]
# Staged from build outputs under artifacts/ (kept as separate "inputs" so a missing build is obvious).
WORK_INPUTS = [
    ("hzos_platform_merged_single.jar", "system_ext/framework/com.oculus.os.platform.jar", 0o644),
    ("VrShell-v71ui-resigned.apk", "system_ext/priv-app/VrShell/VrShell.apk", 0o644),
]
# Mirrors of the two daemons under the /system_ext/bin linker-namespace directory (see hzos-oculus.rc).
BIN_COPIES = [
    ("system_ext/hzos_oculus/bin/settingsserver", "system_ext/bin/hzos_settingsserver"),
    ("system_ext/hzos_oculus/bin/vrfocusserver", "system_ext/bin/hzos_vrfocusserver"),
]


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_ext4_reader():
    path = REPO / "vendor" / "meta" / "hollywood" / "extract-files.py"
    spec = importlib.util.spec_from_file_location("hzos_vendor_ext4_reader", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Ext4Image


def extract(reader_type, image: pathlib.Path, source: str, destination: pathlib.Path) -> int:
    reader = reader_type(image)
    try:
        if not reader.is_file(source):
            raise SystemExit(f"missing in {image.name}: {source}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with destination.open("wb") as handle:
            for chunk in reader.chunks(source):
                handle.write(chunk)
                written += len(chunk)
        return written
    finally:
        reader.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--v71-root", type=pathlib.Path, default=DEFAULT_V71_ROOT)
    parser.add_argument("--shim-dir", type=pathlib.Path, default=DEFAULT_SHIM_DIR)
    parser.add_argument("--work-dir", type=pathlib.Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    for required in [args.v71_root / "system.img", args.v71_root / "system_ext.img",
                     *(args.shim_dir / name for name in SHIM_LIBS),
                     *(args.work_dir / name for name, _, _ in WORK_INPUTS)]:
        if not required.is_file():
            print(f"error: missing input {required}", file=sys.stderr)
            return 2

    out = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    reader_type = load_ext4_reader()
    entries = []

    def record(path: pathlib.Path, mode: int, origin: str) -> None:
        entries.append({
            "path": "/" + path.relative_to(out).as_posix(),
            "mode": oct(mode),
            "size_bytes": path.stat().st_size,
            "sha256": sha256(path),
            "origin": origin,
        })

    for partition, source, target, mode in V71_FILES:
        destination = out / target
        size = extract(reader_type, args.v71_root / f"{partition}.img", source, destination)
        destination.chmod(0o644)
        record(destination, mode, f"v71 {partition}.img:{source}")
        print(f"{partition}.img:{source} -> {target} ({size:,} bytes)")

    for name in SHIM_LIBS:
        destination = out / "system_ext" / "hzos_oculus" / "lib64" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.shim_dir / name, destination)
        record(destination, 0o644, f"shim build {name}")
        print(f"shim {name} -> {destination.relative_to(out).as_posix()}")

    for source, target, mode in EXTRA_FILES:
        destination = out / target
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        record(destination, mode, f"tracked {source.relative_to(REPO).as_posix()}")
        print(f"{source.name} -> {target}")

    for name, target, mode in WORK_INPUTS:
        destination = out / target
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.work_dir / name, destination)
        record(destination, mode, f"build output {name}")
        print(f"{name} -> {target}")

    for source_rel, target_rel in BIN_COPIES:
        source = out / source_rel
        destination = out / target_rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        record(destination, 0o755, f"copy of {source_rel}")
        print(f"{source_rel} -> {target_rel}")

    directories = sorted({str(p.parent.relative_to(out).as_posix()) for p in out.rglob("*") if p.is_file()})
    manifest = {
        "format": 1,
        "note": "Staging mirror of the Oculus v71 service/VrShell additions for a DSU system_ext image; "
                "not yet wired into image/build_hzos_gsi.py (see docs/OOCULUS_SERVICES.md).",
        "directories": [d for d in directories if d != "."],
        "files": entries,
    }
    (out / "stage_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"staged {len(entries)} files, {sum(e['size_bytes'] for e in entries):,} bytes -> {out}")
    print("manifest:", out / "stage_manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
