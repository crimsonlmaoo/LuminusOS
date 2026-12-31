#!/usr/bin/env python3
"""Stage the headset's own v2.10 XR runtime for the HZOS GSI. Offline: reads images, writes artifacts/xr/.

Steps (all by default, or name them: libs apks tools cms):
  libs   v2.10 daemons, libossdk and their closure -> stage/system_ext, patched to find the shims,
         then a link check of every ELF against the GSI's own libraries; CMSHeadset's native
         library closure -> stage/hzlibs
  apks   VrDriver.apk with the v2.10 Oculus framework classes added, platform-test-key signed;
         a code-free APK that defines the Oculus permissions; the FlatXr OpenXR client
  tools  hzos-xr-tools.jar (flat stereo mirror, runtimeipchelper stub, power/CMS host tools), run with app_process
  cms    stock v2.10 CMSHeadset.apk, Meta framework jars and pairing_ctl -> stage/cms (not committed)

The AOSP platform test key and the OpenXR headers are public downloads, cached under artifacts/xr/in.
"""
from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile

from elftools.elf.elffile import ELFFile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
sys.path[:0] = [str(HERE), str(HERE / "tools"), str(REPO / "ui" / "v71-port"), str(REPO / "image" / "oculus_services")]
import add_manifest_permissions  # noqa: E402
import elfpatch  # noqa: E402
import ota_get  # noqa: E402
from build_shims import clang_plus_plus, find_ndk, find_sdk  # noqa: E402

OUT = REPO / "artifacts" / "xr"
INPUT = OUT / "in"
STAGE = OUT / "stage"
WORK = OUT / "work"
GSI = REPO / "artifacts" / "gsi" / "hzos-gsi-test2.img"
SDK = find_sdk()
BUILD_TOOLS = SDK / "build-tools" / "36.0.0"
ANDROID_JAR = SDK / "platforms" / "android-35" / "android.jar"
VRDRIVER = "priv-app/VrDriver/VrDriver.apk"

KEY_URL = "https://android.googlesource.com/platform/build/+/refs/tags/android-14.0.0_r1/target/product/security/{}?format=TEXT"
PLATFORM_CERT_SHA256 = "c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8"
OPENXR_URL = "https://raw.githubusercontent.com/KhronosGroup/OpenXR-SDK/release-1.0.34/include/openxr/{}"
OPENXR_HEADERS = ("openxr.h", "openxr_platform.h", "openxr_platform_defines.h", "openxr_loader_negotiation.h")

DAEMONS = {  # stock binary -> name on the GSI
    "settingsserver": "hzxr_settingsserver",
    "vrfocusserver": "hzxr_vrfocusserver",
    "vrdevicemanagerserver": "hzxr_vrdevicemanagerserver",
    "runtimeipcbroker": "hzxr_runtimeipcbroker",
    # Mixed Reality system service: with ro.product.device=hollywood it starts, registers the MrSystemService
    # Binder service and hosts the RuntimeIPC servers MrSystemServiceIPCServer / MrServiceIPCServer /
    # OpenXrSupportServer (device-verified 2026-12-30).
    "mrsystemservice": "hzxr_mrsystemservice",
}
# dlopen()ed by name from the runtime, libossdk or its lazy loader.
DLOPEN = ("libossdk.oculus.so", "libripcclient.oculus.so", "libruntimeipcservice.so",
          "libosndk.libripcmanager.lazy.so", "libosndk.lazy.so", "libtrackingserviceclients.so",
          # dlopen()ed by hzxr_mrsystemservice; hosts MrSystemServiceIPCServer / MrServiceIPCServer.
          "libmrengine.so",
          # v2.10 framework-side memory broker implementation: loaded by hzxr_memorybroker (see tools/memorybroker_daemon.cpp)
          "libmemorybroker.so")
# Large v2.10 libs used only by hzxr_mrsystemservice (libmrengine.so hosts the MR RuntimeIPC servers; it is
# dlopen()ed and libperfetto_telemetry.so is its DT_NEEDED). The GSI system_ext ext4 image has no free data
# blocks, so these are staged under stage/hzlibs and pushed to /data/local/tmp/hzxr/hzlibs; hzxr.sh start puts
# that directory first in LD_LIBRARY_PATH for mrsystemservice.
HZLIBS = ("libmrengine.so", "libperfetto_telemetry.so")
# Meta CMSHeadset (com.oculus.os.cm, priv-app/CMSHeadset) launches through CmsHost (xr/java/CmsHost.java)
# and System.loadLibrary()s libcmsservice-headset.so, which pulls in this 26-library closure from the v2.10
# system_ext image. Like HZLIBS these are staged under stage/hzlibs (pushed to /data/local/tmp/hzxr/hzlibs)
# because the GSI system_ext image has no free data blocks; CmsHost runs with hzlibs on LD_LIBRARY_PATH.
CMS_LIBS = (
    "libcmsservice-headset.so",
    "libdeviceconfig.so",
    "libmaintenancebootutils.so",
    "libmbedtls.so",
    "libnativewakelock.so",
    "libnng.so",
    "libnotificationproxy_aidl-cpp.so",
    "libodmparfaithelper.so",
    "libovr_softerror_client.so",
    "libpowermonitor.so",
    "libremotedeviceutils.so",
    "libremoteservice.so",
    "libsensorclientutils.so",
    "libsensortelemetry.so",
    "libsensorutils.so",
    "libtdigesttelemetry.so",
    "libtelemetry.so",
    "libtelemetryproto_hal.so",
    "libtrackingvendorutils.so",
    "libvrsensors-utils.so",
    "libwifirpc.so",
    "parfait-aidl-V3-ndk.so",
    "softerror-aidl-V1-ndk.so",
    "vendor.meta.hardware.extension.light-V1-ndk.so",
    "vendor.meta.hardware.health-V1-ndk.so",
    "vendor.oculus.hardware.maintenanceboot-V1-ndk.so",
)
# Stock Meta's system images flatten APEX libraries into /system/lib64 where any app namespace can find them. The
# Lineage GSI keeps them in APEX directories the classloader namespace cannot read, so stage copies from the GSI:
# - libstatssocket.so is a DT_NEEDED of the staged Meta telemetry libraries; its real name resolves on LD_LIBRARY_PATH.
# - libnativehelper.so (libhzos.meta.so) and libdl_android.so (libvndksupport.so) cannot sit under their own names in
#   hzlibs (app_process breaks when it finds libnativehelper.so on LD_LIBRARY_PATH); CmsHost System.load()s them as
#   these renamed files before any CMS class loads.
GSI_HZLIBS = {
    "libnativehelper.so": "libnativehelper-hzos.so",
    "libdl_android.so": "libdl_android-hzos.so",
    "libstatssocket.so": "libstatssocket.so",
}
CONFIG = ("system/system/etc/device_props.json", "system/system/etc/display.conf")
FRAMEWORK_JARS = ("com.oculus.os.platform.jar", "hzos-framework.jar")
SHIM, FMQ, STOCK_OSNDK = "log.so", "fmq.so", "lazy.so"  # suffixes of liblog.so, libfmq.so, libosndk.lazy.so
CODE_PATCHES = {
    # RuntimeIpcBroker::connect calls IPackageManagerNative::getVersionNameForPackage, which Meta appended to
    # that interface, so on the GSI it jumps past the vtable. Always take the existing "Cannot get
    # package_native service" branch (cbz x8 -> b), which leaves the version empty and carries on.
    "hzxr_runtimeipcbroker": [(0x7CAC, bytes.fromhex("081200b4"), bytes.fromhex("90000014"))],
    # libmemorybroker.so MemoryBrokerService::getSharedMemoryFileDescriptor:
    #     tbz w0, #0, 0x1850c   (TrackingApiSuppressor::allows() == false -> EX_SECURITY "request throttled")
    # The suppressor/access monitor is driven by Meta's system_server (VR focus, app ops, allowlist). In our
    # hzxr_memorybroker daemon it throttles the runtime and OpenXR apps (they are not "ALLOWLISTED"), so their
    # head-tracker/heart-hand shared memory stays unmapped (getHeadTrackerState() invalid -> frozen view). NOP the
    # branch so the region lookup proceeds. Device-tested 2026-12-30.
    # MemoryBroker::getMemoryAllocation (const, 0x10d40):
    #     ldrb w8, [x22, #0x48]   ; Client::hasAccess, computed by TrackingAccessMonitor from VR focus / app ops.
    #                             ; On the GSI there is no VrShell/VR focus controller and the allowlist lives in
    #                             ; Meta's system_server, so ordinary apps stay "does not have access (app ops or
    #                             ; VR focus)" and the host reports EX_SECURITY reason 1 ("missing runtime
    #                             ; permission(s)") for HEAD_TRACKER/HAND_TRACKER.
    #     cbnz w8, 0x10e34        ; -> success path (dup allocation fd, copy name/size, set optional)
    # Make the branch unconditional (b 0x10e34) so any client attached to a live MemoryBroker takes the normal
    # success path. The allocation fd/name/size are still produced by the real code below 0x10e34.
    "libmemorybroker.so": [
        (0x184AC, bytes.fromhex("00030036"), bytes.fromhex("1f2003d5")),
        (0x10F8C, bytes.fromhex("48f5ff35"), bytes.fromhex("aaffff17")),
    ],
    # libmrengine.so (loaded by hzxr_mrsystemservice, staged in stage/hzlibs): deviceNameEnumFromNameString's
    # no-match return. mrsystemservice aborted with "Fatal error: Unknown device name 24." because the calibration
    # JSON's device name string was not recognised; 0x22871c returns enum 24 (0x18). For the Quest 2 diagnostic,
    # return 39 (0x27 = AstroHollywood) instead: mov w0, #0x18 -> mov w0, #0x27. Temporary Quest 2 fallback;
    # see docs/HAND_TRACKING_VROS.md.
}
STOCK_FACTORY, ASYNC_FACTORY = "androidx.core.app.CoreComponentFactory", "com.hzos.xr.app.AsyncRuntimeAppFactory"
EVENT_FLAG = "_ZN7android8hardware9EventFlag15createEventFlagEilPPS1_"


def run(*command, **kwargs):
    subprocess.run([str(c) for c in command], check=True, **kwargs)


def fetch(url, target, decode=False):
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as response:
            data = response.read()
        target.write_bytes(base64.b64decode(data) if decode else data)
    return target


class Elf:
    def __init__(self, data):
        elf = ELFFile(io.BytesIO(data))
        dynamic = elf.get_section_by_name(".dynamic")
        self.needed = [t.needed for t in dynamic.iter_tags("DT_NEEDED")] if dynamic else []
        self.imports, self.exports = set(), set()
        table = elf.get_section_by_name(".dynsym")
        for symbol in table.iter_symbols() if table else ():
            if not symbol.name:
                continue
            if symbol["st_shndx"] != "SHN_UNDEF":
                self.exports.add(symbol.name)
            elif symbol["st_info"]["bind"] != "STB_WEAK":
                self.imports.add(symbol.name)


class Gsi:
    """Libraries the GSI already provides to the system linker namespace."""

    def __init__(self):
        self.image = ota_get.reader_type()(GSI)
        self.paths = {}
        for path in self.image.paths():
            parts = path.split("/")
            if parts[-1].endswith(".so") and parts[0] == "system" and (
                    parts[1:-1] == ["lib64"] or (parts[1:3] == ["system_ext", "apex"] and "lib64" in parts[4:])):
                if "com.android.vndk" not in path and self.image.is_file(path):  # /system/lib64/libc.so is a symlink
                    self.paths.setdefault(parts[-1], path)
        self.cache = {}

    def get(self, name):
        if name not in self.paths:
            return None
        if name not in self.cache:
            self.cache[name] = Elf(b"".join(self.image.chunks(self.paths[name])))
        return self.cache[name]


def compile_native(sources, output, *extra, static_cxx=False):
    output.parent.mkdir(parents=True, exist_ok=True)
    # static_cxx=True links libc++_static/libc++abi statically. flatxr.cpp needs it: function-local statics
    # reference __cxa_guard_acquire/__cxa_guard_release, which -nostdlib++ leaves undefined and the APK
    # does not ship libc++_shared.so ("cannot locate symbol __cxa_guard_acquire" on device).
    stdlib = ("-static-libstdc++",) if static_cxx else ("-nostdlib++",)
    run(clang_plus_plus(find_ndk()), "--target=aarch64-linux-android29", "-shared", "-fPIC", "-O2", "-Wall", "-Werror",
        "-Wno-return-type-c-linkage", "-fno-exceptions", "-fno-rtti", "-fvisibility=hidden", *stdlib, "-o", output, *sources, *extra)


def build_libs():
    images, gsi = ota_get.Images(), Gsi()
    tree = STAGE / "system_ext"
    if tree.exists():
        shutil.rmtree(tree)
    (tree / "lib64").mkdir(parents=True)
    hzlibs = STAGE / "hzlibs"
    if hzlibs.exists():
        shutil.rmtree(hzlibs)
    hzlibs.mkdir(parents=True)

    def stock_library(name):
        for path in (f"system_ext/lib64/{name}", f"system/system/lib64/{name}"):
            if images.has(path):
                return path, images.read(path)
        return None, None

    # hzxr_memorybroker hosts IMemoryBrokerService/default. The GSI's AOSP system_server does not have the
    # Oculus MemoryBrokerService, so trackingservice's host connection cannot register shared-memory regions and
    # head-tracker clients (runtime / OpenXR apps) get null regions (getHeadTrackerState() always invalid).
    write(STAGE / "system_etc/init/hzxr_memorybroker.rc",
          (HERE / "init/hzxr_memorybroker.rc").read_bytes().replace(b"\r\n", b"\n"))
    # Lineage's GSI ships no android.software.activities_on_secondary_displays feature XML, so
    # ActivityTaskManagerService.mSupportsMultiDisplay is false and ActivityOptions.setLaunchDisplayId()
    # is rerouted to the default display. The HZOS XR shell needs org.hzos.shell/.XrShellActivity on
    # FlatXr's VirtualDisplay. The system ext4 image has no free data blocks (a copied file becomes 0
    # bytes), so hzxr.sh install keeps this XML under /data and symlinks the permissions entry to it.
    write(STAGE / "system_etc_permissions/android.software.activities_on_secondary_displays.xml",
          b'<?xml version="1.0" encoding="utf-8"?>\n<permissions>\n'
          b'    <feature name="android.software.activities_on_secondary_displays" />\n'
          b'</permissions>\n')

    public = []
    for name in ("public.libraries-meta.txt", "public.libraries-oculus.txt"):
        text = images.read(f"system_ext/etc/{name}")
        listed = [line.split()[0] for line in text.decode().splitlines() if line.strip() and line[0] != "#"]
        listed = [lib for lib in listed if images.has(f"system_ext/lib64/{lib}")]
        write(tree / "etc" / name, "".join(lib + "\n" for lib in listed).encode())
        public += listed
    for path in CONFIG:
        write(STAGE / "system_etc" / path.rsplit("/", 1)[1], images.read(path))
    write(tree / "etc/vintf/manifest/hzxr_runtimeipc.xml", images.read("system_ext/etc/vintf/manifest/runtimeipc_manifest.xml"))

    files, origin, missing = {}, {}, {}
    queue = collections.deque()
    for stock, name in DAEMONS.items():
        origin[name] = f"system_ext/bin/{stock}"
        files[name] = images.read(origin[name])
        queue.extend((n, name) for n in Elf(files[name]).needed)
    driver = zipfile.ZipFile(io.BytesIO(vrdriver_apk()))
    for name in driver.namelist():
        if name.startswith("lib/arm64-v8a/"):
            queue.extend((n, name) for n in Elf(driver.read(name)).needed)
    queue.extend((n, "dlopen") for n in (*DLOPEN, *public))
    bundled = {pathlib.PurePosixPath(n).name for n in driver.namelist()}
    # CMSHeadset's native closure is staged unconditionally under hzlibs (the GSI may carry older copies of
    # some of these names, and CMS loads its own v2.10 versions from hzlibs).
    for name in CMS_LIBS:
        path, data = stock_library(name)
        if data is None:
            raise SystemExit(f"CMS library missing from the v2.10 images: {name}")
        files[name], origin[name] = data, path
        queue.extend((n, name) for n in Elf(data).needed)
    while queue:
        name, user = queue.popleft()
        if name in files or name in missing or name in bundled or name in gsi.paths:
            continue
        path, data = stock_library(name)
        if data is None:
            missing.setdefault(name, user)
            continue
        files[name], origin[name] = data, path
        queue.extend((n, name) for n in Elf(data).needed)
    if missing:
        print("not in the v2.10 system images:", missing)

    # Shims. log.so and fmq.so are odd names on purpose: see elfpatch.py.
    shim = tree / "lib64" / SHIM
    compile_native([HERE / "shim/xrshim.cpp"], shim, f"-Wl,-soname,{SHIM}",
                   f"-Wl,--version-script={HERE / 'shim/xrshim.map'}", "-llog", "-Wl,--unresolved-symbols=ignore-all",
                   "-Wl,--no-as-needed", needed_stubs("libutils.so"), needed_stubs("libbinder.so"))
    compile_native([HERE / "shim/prefs.cpp"], tree / "lib64/hzxr_prefs.so", "-Wl,-soname,hzxr_prefs.so", "-llog", "-ldl")
    # Preloaded into hzxr_vrfocusserver so the hosted v71 SystemUX/Library panels pass its caller
    # permission checks while the v2.10 runtime is up (see xr/shim/vrfocus.cpp).
    compile_native([HERE / "shim/vrfocus.cpp"], tree / "lib64/hzxr_vrfocus_shim.so",
                   "-Wl,-soname,hzxr_vrfocus_shim.so", "-llog", "-ldl", "-Wl,--no-as-needed",
                   needed_stubs("libbinder.so"))
    shim_exports = Elf(shim.read_bytes()).exports
    write(tree / "lib64" / FMQ, elfpatch.set_soname(images.read("system/system/lib64/libfmq.so"), FMQ))
    files[STOCK_OSNDK] = elfpatch.set_soname(files.pop("libosndk.lazy.so"), STOCK_OSNDK)
    origin[STOCK_OSNDK] = origin.pop("libosndk.lazy.so")

    # Give each library that imports a shimmed symbol an explicit dependency on the shim.
    patched = collections.defaultdict(list)
    for name in list(files):
        elf = Elf(files[name])
        provided = set().union(*(p.exports for p in (gsi.get(n) or (Elf(files[n]) if n in files else None)
                                                     for n in elf.needed) if p))
        gaps = (elf.imports - provided) & shim_exports
        if gaps:
            files[name] = elfpatch.add_needed(files[name], SHIM)
            patched[name].append(SHIM)
        if EVENT_FLAG in elf.imports:
            files[name] = elfpatch.add_needed(files[name], FMQ)
            patched[name].append(FMQ)
    for name, patches in CODE_PATCHES.items():
        for patch in patches:
            files[name] = elfpatch.patch_code(files[name], *patch)
    for name, data in files.items():
        if name in HZLIBS or name in CMS_LIBS:
            write(hzlibs / name, data)
            continue
        write(tree / ("bin" if name in DAEMONS.values() else "lib64") / name, data)
    for source, target in GSI_HZLIBS.items():
        path = gsi.paths.get(source)
        if path is None:
            raise SystemExit(f"GSI library missing: {source}")
        write(hzlibs / target, b"".join(gsi.image.chunks(path)))
    compile_native([HERE / "shim/osndk_surface.cpp"], tree / "lib64/libosndk.lazy.so", "-Wl,-soname,libosndk.lazy.so",
                   "-Wl,--unresolved-symbols=ignore-all", "-Wl,--no-as-needed", tree / "lib64" / STOCK_OSNDK, "-llog",
                   "-lnativewindow", needed_stubs("libgui.so"), needed_stubs("libutils.so"))

    report = link_check(tree, gsi, driver)
    report["patched"] = patched
    report["origin"] = {**origin, SHIM: "xr/shim/xrshim.cpp", FMQ: "system/system/lib64/libfmq.so",
                        "libosndk.lazy.so": "xr/shim/osndk_surface.cpp"}
    write(OUT / "link_report.json", json.dumps(report, indent=2, sort_keys=True).encode())
    print(f"{len(files)} v2.10 ELFs staged, {len(patched)} patched, unresolved: {report['unresolved'] or 'none'}")
    if report["unresolved"]:
        raise SystemExit("link check failed, see artifacts/xr/link_report.json")


def needed_stubs(soname):
    """An empty library whose only job is to put SONAME in DT_NEEDED."""
    stub = WORK / "stubs" / soname
    empty = WORK / "stubs" / "empty.c"
    empty.parent.mkdir(parents=True, exist_ok=True)
    empty.write_text("")
    run(clang_plus_plus(find_ndk()), "--target=aarch64-linux-android29", "-shared", "-nostdlib", "-x", "c", empty,
        f"-Wl,-soname,{soname}", "-o", stub)
    return stub


def link_check(tree, gsi, driver):
    """Walk every root's DT_NEEDED closure the way bionic does with RTLD_NOW."""
    hzlibs = STAGE / "hzlibs"
    staged = {p.name: Elf(p.read_bytes()) for p in (*(tree / "lib64").iterdir(), *(tree / "bin").iterdir(),
                                                     *(hzlibs.iterdir() if hzlibs.is_dir() else ()))}
    bundled = {n.rsplit("/", 1)[1]: Elf(driver.read(n)) for n in driver.namelist() if n.startswith("lib/arm64-v8a/")}
    unresolved = {}
    for root in (*staged, *bundled):
        find = lambda name: (bundled.get(name) if root in bundled else None) or staged.get(name) or gsi.get(name)
        group, absent, queue = {}, [], collections.deque([root])
        while queue:
            name = queue.popleft()
            if name in group:
                continue
            elf = find(name)
            if elf is None:
                absent.append(name)
                continue
            group[name] = elf
            queue.extend(elf.needed)
        exports = set().union(*(e.exports for e in group.values()))
        for name, elf in group.items():
            if name in staged or name in bundled:
                gaps = sorted(elf.imports - exports)
                if gaps:
                    unresolved.setdefault(name, {})[root] = gaps
        if absent:
            unresolved.setdefault(root, {})["absent libraries"] = sorted(set(absent))
    return {"unresolved": unresolved}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def vrdriver_apk():
    """VrDriver.apk from odm.img -> com.meta.xr.apex -> ext4 payload."""
    cached = INPUT / "VrDriver.apk"
    if not cached.is_file():
        payload = INPUT / "apex_payload.img"
        apex = zipfile.ZipFile(io.BytesIO(ota_get.Images().read("odm/apex/com.meta.xr.apex")))
        write(payload, apex.read("apex_payload.img"))
        write(cached, b"".join(ota_get.reader_type()(payload).chunks(VRDRIVER)))
    return cached.read_bytes()


def platform_key():
    key = fetch(KEY_URL.format("platform.pk8"), INPUT / "platform.pk8", decode=True)
    cert = fetch(KEY_URL.format("platform.x509.pem"), INPUT / "platform.x509.pem", decode=True)
    body = "".join(line for line in cert.read_text().splitlines() if not line.startswith("-"))
    if hashlib.sha256(base64.b64decode(body)).hexdigest() != PLATFORM_CERT_SHA256:
        raise SystemExit("platform.x509.pem is not the AOSP test certificate the GSI is signed with")
    return key, cert


def sign(unsigned, signed):
    key, cert = platform_key()
    aligned = WORK / f"{signed.stem}-aligned.apk"
    run(BUILD_TOOLS / "zipalign.exe", "-p", "-f", "4", unsigned, aligned)
    signed.parent.mkdir(parents=True, exist_ok=True)
    run("java", "-jar", BUILD_TOOLS / "lib/apksigner.jar", "sign", "--key", key, "--cert", cert,
        "--v1-signing-enabled", "false", "--v4-signing-enabled", "false", "--out", signed, aligned)
    run("java", "-jar", BUILD_TOOLS / "lib/apksigner.jar", "verify", "--min-sdk-version", "29", signed)


def build_vrdriver():
    source = zipfile.ZipFile(io.BytesIO(vrdriver_apk()))
    images = ota_get.Images()
    unsigned = WORK / "VrDriver-unsigned.apk"
    unsigned.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(unsigned, "w") as out:
        for info in source.infolist():
            if info.filename.startswith(("META-INF/", "lib/armeabi-v7a/")):
                continue
            entry = zipfile.ZipInfo(info.filename, info.date_time)
            entry.compress_type = info.compress_type
            data = source.read(info)
            if info.filename == "AndroidManifest.xml":
                old, new = STOCK_FACTORY.encode("utf-16le"), ASYNC_FACTORY.encode("utf-16le")
                if data.count(old) != 1 or len(old) != len(new):
                    raise SystemExit("cannot replace appComponentFactory in the VrDriver manifest")
                data = data.replace(old, new)
            out.writestr(entry, data)
        # Stock resolves these from BOOTCLASSPATH, which the GSI does not extend. The boot loader is asked
        # first, so classes the GSI already has keep winning.
        index = 2
        for jar in FRAMEWORK_JARS:
            archive = zipfile.ZipFile(io.BytesIO(images.read(f"system_ext/framework/{jar}")))
            for name in sorted(n for n in archive.namelist() if n.endswith(".dex")):
                out.writestr(zipfile.ZipInfo(f"classes{index}.dex"), archive.read(name), zipfile.ZIP_DEFLATED)
                index += 1
        dex = build_dex([HERE / "runtime/AsyncRuntimeAppFactory.java", HERE / "runtime/SystemServiceHooks.java"],
                        "runtime", sorted((HERE / "runtime/stubs").rglob("*.java")))
        out.write(dex, f"classes{index}.dex", zipfile.ZIP_DEFLATED)
    sign(unsigned, STAGE / "apks/VrDriver-hzos.apk")


# HZOS Shell 0.3 declares these as signature permissions itself; redeclaring them in
# com.hzos.xr.permissions makes PackageManager reject the install (INSTALL_FAILED_DUPLICATE_PERMISSION,
# "already owned by org.hzos.shell"). Device-verified 2026-12-30.
ALREADY_DECLARED_PERMISSIONS = frozenset({
    "com.oculus.permission.READ_FOCUS_STATE",
    "com.oculus.permission.READ_SETTINGS",
    "com.oculus.permission.WRITE_SETTINGS",
})


def requested_permissions():
    """Oculus permissions VrDriver requests, minus ones another installed package already declares."""
    manifest = zipfile.ZipFile(io.BytesIO(vrdriver_apk())).read("AndroidManifest.xml")
    strings, _ = add_manifest_permissions.parse_string_pool(manifest, 8)
    own = ("com.oculus.vrruntimeservice.", "com.oculus.systemdriver.")
    return sorted({s for s in strings if s.startswith(("com.oculus.", "horizonos.permission.")) and ".permission." in s
                   and not s.startswith(own) and " " not in s} - set(ALREADY_DECLARED_PERMISSIONS))


def build_apk(manifest, output, dex=None, libs=(), res=None):
    unsigned = WORK / f"{output.stem}-unsigned.apk"
    unsigned.parent.mkdir(parents=True, exist_ok=True)
    compiled = None
    if res is not None:
        compiled = WORK / f"{output.stem}-res.zip"
        run(BUILD_TOOLS / "aapt2.exe", "compile", "--dir", res, "-o", compiled)
    run(BUILD_TOOLS / "aapt2.exe", "link", "-I", ANDROID_JAR, "--manifest", manifest, "--min-sdk-version", "29",
        "--target-sdk-version", "34", "-o", unsigned, *([compiled] if compiled else []))
    with zipfile.ZipFile(unsigned, "a") as archive:
        if dex:
            archive.write(dex, "classes.dex")
        for lib in libs:
            archive.write(lib, f"lib/arm64-v8a/{lib.name}")
    sign(unsigned, output)


def build_dex(sources, name, stubs=()):
    """STUBS are compiled against but left out of the dex."""
    classes, output, stub_classes = (WORK / f"{name}-{kind}" for kind in ("classes", "dex", "stubs"))
    for path in (classes, output, stub_classes):
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True)
    for files, target in ((stubs, stub_classes), (sources, classes)):
        if files:
            run("javac", "-nowarn", "-source", "11", "-target", "11", "-encoding", "utf-8", "-cp",
                f"{ANDROID_JAR}{os.pathsep}{stub_classes}", "-d", target, *files,
                stderr=subprocess.DEVNULL if os.environ.get("QUIET") else None)
    run("java", "-cp", BUILD_TOOLS / "lib/d8.jar", "com.android.tools.r8.D8", "--min-api", "29", "--lib", ANDROID_JAR,
        "--classpath", stub_classes, "--output", output, *classes.rglob("*.class"))
    return output / "classes.dex"


def build_apks():
    build_vrdriver()
    permissions = WORK / "permissions/AndroidManifest.xml"
    lines = "\n".join(f'    <permission android:name="{p}" android:protectionLevel="signature" />'
                      for p in requested_permissions())
    write(permissions, (HERE / "permissions.xml").read_text(encoding="utf-8").replace("@PERMISSIONS@", lines).encode())
    build_apk(permissions, STAGE / "apks/HzosXrPermissions.apk")

    include = INPUT / "openxr"
    for header in OPENXR_HEADERS:
        fetch(OPENXR_URL.format(header), include / "openxr" / header)
    library = WORK / "libflatxr.so"
    compile_native([HERE / "flatxr/flatxr.cpp"], library, "-I", include, "-llog", "-lEGL", "-lGLESv3", "-landroid", "-ldl",
                   static_cxx=True)
    dex = build_dex([HERE / "flatxr/FlatXrActivity.java", HERE / "flatxr/ShellKeyReceiver.java",
                     HERE / "flatxr/WindowCommandReceiver.java", HERE / "flatxr/XrKeyService.java"], "flatxr")
    # The runtime's libopenxr_forwardloader.so loads the RuntimeIPC client with dlopen("libripcclient.oculus.so").
    # System apps find it in /system_ext/lib64, a data app's linker namespace does not, so bundle the same staged
    # file in FlatXr's own lib dir (its only non-public dependency is libbinder_ndk.so, which is public).
    ripcclient = STAGE / "system_ext/lib64/libripcclient.oculus.so"
    if not ripcclient.is_file():
        raise SystemExit("FlatXr needs the staged libripcclient.oculus.so: run the libs step before apks")
    build_apk(HERE / "flatxr/AndroidManifest.xml", STAGE / "apks/FlatXr.apk", dex, [library, ripcclient],
              res=HERE / "flatxr/res")


def build_tools():
    jar = STAGE / "tools/hzos-xr-tools.jar"
    jar.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(build_dex(sorted((HERE / "java").glob("*.java")), "tools"), "classes.dex")
    run(clang_plus_plus(find_ndk()), "--target=aarch64-linux-android29", "-x", "c", "-O2", "-Wall", "-Werror",
        "-nostdlib++", "-o", STAGE / "tools/setro", HERE / "shim/setro.c")
    # Hosts IMemoryBrokerService/default at early-boot (the GSI's system_server does not provide it).
    run(clang_plus_plus(find_ndk()), "--target=aarch64-linux-android29", "-O2", "-Wall", "-Werror", "-fPIE", "-pie",
        "-static-libstdc++", "-o", STAGE / "system_ext/bin/hzxr_memorybroker",
        HERE / "tools/memorybroker_daemon.cpp", "-llog", "-ldl")
    for script in (HERE / "scripts").glob("*.sh"):
        write(STAGE / "tools" / script.name, script.read_bytes().replace(b"\r\n", b"\n"))
    # Preference schema SQL for PreferencesService, generated from the runtime APK's own raw resources.
    import seed_prefs  # noqa: E402
    sql, count = seed_prefs.build_sql(STAGE / "apks/VrDriver-hzos.apk")
    write(STAGE / "tools/seed_runtime_prefs.sql", sql.encode("utf-8"))
    print(f"seeded {count} runtime preference keys -> tools/seed_runtime_prefs.sql")
    # Hand-tracking preference seed for system.db + attached user0.db (hand_tracking_enabled / opt-in).
    tracking_seed = HERE.parent / "tracking/gen_tracking_prefs_sql.py"
    if tracking_seed.is_file():
        run(sys.executable, "-X", "utf8", tracking_seed, "--output", STAGE / "tools/seed_tracking_prefs.sql")


def build_cms():
    """Stock v2.10 CMSHeadset APK + Meta framework jars + pairing_ctl -> stage/cms for CmsHost."""
    images = ota_get.Images()
    cms = STAGE / "cms"
    for name, source in (
        ("CMSHeadset.apk", "system_ext/priv-app/CMSHeadset/CMSHeadset.apk"),
        ("com.oculus.os.platform.jar", "system_ext/framework/com.oculus.os.platform.jar"),
        ("hzos-framework.jar", "system_ext/framework/hzos-framework.jar"),
        ("pairing_ctl", "system_ext/bin/pairing_ctl"),
    ):
        write(cms / name, images.read(source))
    print(f"staged CMSHeadset.apk + Meta framework jars + pairing_ctl -> {cms}")


def manifest():
    entries = [{"path": p.relative_to(STAGE).as_posix(), "size": p.stat().st_size,
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
               for p in sorted(STAGE.rglob("*")) if p.is_file() and p.name != "stage_manifest.json"]
    write(STAGE / "stage_manifest.json", json.dumps(entries, indent=2).encode())
    print(f"staged {len(entries)} files, {sum(e['size'] for e in entries):,} bytes in {STAGE}")


def main():
    steps = {"libs": build_libs, "apks": build_apks, "tools": build_tools, "cms": build_cms}
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("steps", nargs="*", metavar="step", help="libs, apks, tools, cms (default: all)")
    args = parser.parse_args()
    unknown = set(args.steps) - set(steps)
    if unknown:
        parser.error(f"unknown step: {', '.join(sorted(unknown))}")
    for name in args.steps or steps:
        steps[name]()
    manifest()


if __name__ == "__main__":
    main()
