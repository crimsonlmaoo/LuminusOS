#!/usr/bin/env python3
"""Build libmetalogshim.so from source with an explicitly selected Android NDK clang.

Usage:
    python scripts/build_metalogshim.py --clang <ndk-clang> [--out build_tmp/libmetalogshim.so]

The compiler path can also be supplied through ANDROID_NDK_CLANG. Its NDK sysroot
is resolved from the normal toolchains/llvm/prebuilt/<host>/bin layout.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "build_tmp" / "libmetalogshim.so"


class BuildError(Exception):
    pass


def build_metalogshim(clang, out):
    """Compile the checked-in C shim using a caller-supplied NDK clang path."""
    clang = pathlib.Path(clang)
    if not clang.is_file():
        raise BuildError(f"Android NDK clang not found: {clang}")
    sysroot = clang.parent.parent / "sysroot"
    if not sysroot.is_dir():
        raise BuildError(f"Android NDK sysroot not found next to clang: {sysroot}")

    source = ROOT / "src" / "metalogshim" / "metalogshim.c"
    version_script = ROOT / "src" / "metalogshim" / "metalogshim.map"
    if not source.is_file():
        raise BuildError(f"metalogshim source not found: {source}")
    if not version_script.is_file():
        raise BuildError(f"metalogshim version script not found: {version_script}")

    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(clang), "--target=aarch64-linux-android28", f"--sysroot={sysroot}",
        "-shared", "-fPIC", "-O2", "-fno-ident", "-Wl,--build-id=none",
        "-Wl,--no-undefined", "-Wl,-soname,libmetalogshim.so",
        f"-Wl,--version-script={version_script}", "-o", str(out), str(source), "-llog",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except OSError as exc:
        raise BuildError(f"could not run Android NDK clang at {clang}: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise BuildError(f"clang failed to build libmetalogshim.so:\n{detail}")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clang", type=pathlib.Path, default=None,
                        help="Android NDK clang executable (or set ANDROID_NDK_CLANG)")
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT,
                        help=f"output path (default: {DEFAULT_OUT})")
    args = parser.parse_args(argv)
    clang = args.clang
    if clang is None:
        value = os.environ.get("ANDROID_NDK_CLANG")
        clang = pathlib.Path(value) if value else None
    if clang is None:
        parser.error("pass --clang or set ANDROID_NDK_CLANG to the Android NDK clang executable")
    try:
        out = build_metalogshim(clang, args.out)
    except BuildError as exc:
        print(f"build_metalogshim: {exc}", file=sys.stderr)
        return 1
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"built {out} ({out.stat().st_size} bytes, sha256={digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
