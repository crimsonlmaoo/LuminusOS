#!/usr/bin/env python3
"""Compile the HZOS Oculus-service compatibility shims for Android 14 (arm64).

The v71 Oculus native daemons (settingsserver = PreferencesService,
vrfocusserver = vrfocus) were built against Android 12 system libraries. On the
Android 14 HZOS GSI they need a few symbols that were removed or changed, plus
three proprietary libraries that are only stubbed because the reachable code
paths do not use them. This script builds those shims with the Android NDK
clang into an output directory (normally ignored artifacts/):

  libhzos_binder_compat.so  LD_PRELOAD shim for both daemons
      - android::PermissionController::getPackageForPid(int, String16&)  (removed from libbinder)
      - android::setVolumetricTokenForSession(...)                       (not in GSI libaudioclient)
  libinsights.so            OVR::OS::Insights::isEventInVerification -> false
  libreportstatsevent.so    telemetry::reportClientAtom -> no-op
  libepsclient.so           dummy symbol only (DT_NEEDED of libhzos.meta.so)

The shims export their symbols with `asm()` labels carrying the exact mangled
names the v71 binaries import. Output is compiled for aarch64 API 29 with no
C++ standard library dependency (only libc/libdl are NEEDED), so it loads into
the system linker namespace alongside the GSI's Android 14 libs.

Usage:
    build_shims.py [--out artifacts/oculus-services/shim]
Environment:
    ANDROID_NDK_HOME or ANDROID_NDK_ROOT (default: newest NDK under the Android SDK)
"""
from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]

SHIMS = {
    "libhzos_binder_compat.so": "shim.cpp",
    "libinsights.so": "insights.cpp",
    "libreportstatsevent.so": "reportstatsevent.cpp",
    "libepsclient.so": "epsclient.cpp",
}
TARGET = "aarch64-linux-android29"


def find_sdk() -> pathlib.Path:
    configured = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    if configured:
        return pathlib.Path(configured).expanduser()
    if os.name == "nt":
        local_app_data = pathlib.Path(os.environ.get("LOCALAPPDATA", pathlib.Path.home() / "AppData" / "Local"))
        return local_app_data / "Android" / "Sdk"
    return pathlib.Path.home() / "Android" / "Sdk"


def find_ndk() -> pathlib.Path:
    candidates = [os.environ.get("ANDROID_NDK_HOME"), os.environ.get("ANDROID_NDK_ROOT")]
    ndk_dir = find_sdk() / "ndk"
    if ndk_dir.is_dir():
        candidates.extend(str(p) for p in sorted(ndk_dir.iterdir(), reverse=True))
    for candidate in candidates:
        if candidate and pathlib.Path(candidate).is_dir():
            return pathlib.Path(candidate)
    raise RuntimeError("Android NDK not found; set ANDROID_NDK_HOME/ANDROID_NDK_ROOT or install it under ANDROID_SDK_ROOT/ANDROID_HOME")


def clang_plus_plus(ndk: pathlib.Path) -> pathlib.Path:
    exe = "clang++.exe" if os.name == "nt" else "clang++"
    prebuilt = "windows-x86_64" if os.name == "nt" else ("darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64")
    path = ndk / "toolchains" / "llvm" / "prebuilt" / prebuilt / "bin" / exe
    if not path.is_file():
        raise RuntimeError(f"NDK clang++ not found at {path}")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=pathlib.Path, default=REPO / "artifacts" / "oculus-services" / "shim")
    args = parser.parse_args(argv)
    ndk = find_ndk()
    clang = clang_plus_plus(ndk)
    args.out.mkdir(parents=True, exist_ok=True)
    for soname, source in SHIMS.items():
        output = args.out / soname
        command = [
            str(clang), f"--target={TARGET}", "-shared", "-fPIC", "-O2", "-nostdlib++",
            f"-Wl,-soname,{soname}", "-o", str(output), str(HERE / source),
        ]
        print("+", subprocess.list2cmdline(command), flush=True)
        subprocess.run(command, check=True)
        print(f"built {output} ({output.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
