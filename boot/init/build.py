#!/usr/bin/env python3
"""Build the HZOS first-stage boot shim with an Android NDK and check the ELF it produces.

    python -u -X utf8 boot/init/build.py                 # arm64 -> artifacts/boot/init/hzos-init
    python -u -X utf8 boot/init/build.py --abi x86_64    # same code, for the tests in tests/
"""
import argparse
import os
import pathlib
import struct
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = REPO / "artifacts" / "boot" / "init"
SOURCES = ["main.c", "log.c", "config.c", "text.c", "overlay.c", "handoff.c"]
# From this level on, the NDK's crtbegin_static.o aligns PT_TLS to 64 bytes. bionic on arm64 aborts
# at startup with less ("TLS segment is underaligned"); the legacy build patched the ELF instead.
API = 29
ABIS = {"arm64": ("aarch64-linux-android", 183), "x86_64": ("x86_64-linux-android", 62)}
CFLAGS = ["-static", "-O2", "-s", "-std=c11", "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong",
          "-D_FORTIFY_SOURCE=2"]
PT_INTERP, PT_TLS = 3, 7
MIN_TLS_ALIGN = 64


class BuildError(Exception):
    pass


def find_clang(ndk=None):
    roots = [ndk] if ndk else [os.environ.get(v) for v in ("ANDROID_NDK_HOME", "ANDROID_NDK_ROOT")]
    for root in filter(None, roots):
        for host in ("windows-x86_64", "linux-x86_64", "darwin-x86_64"):
            exe = "clang.exe" if host.startswith("windows") else "clang"
            clang = pathlib.Path(root) / "toolchains" / "llvm" / "prebuilt" / host / "bin" / exe
            if clang.is_file():
                return clang
    raise BuildError("no Android NDK found; pass --ndk or set ANDROID_NDK_HOME/ANDROID_NDK_ROOT")


def program_headers(elf):
    if elf[:6] != b"\x7fELF\x02\x01":
        raise BuildError("not a little-endian ELF64 file")
    phoff = struct.unpack_from("<Q", elf, 32)[0]
    size, count = struct.unpack_from("<HH", elf, 54)
    for i in range(count):
        kind, _flags, _offset, vaddr, _paddr, _filesz, _memsz, align = struct.unpack_from("<IIQQQQQQ", elf, phoff + i * size)
        yield kind, vaddr, align


def check_elf(path, machine):
    """Fail on anything that would only show up as a boot loop on the device."""
    elf = pathlib.Path(path).read_bytes()
    headers = list(program_headers(elf))
    if struct.unpack_from("<H", elf, 18)[0] != machine:
        raise BuildError(f"{path}: wrong machine type")
    if any(kind == PT_INTERP for kind, _, _ in headers):
        raise BuildError(f"{path}: dynamically linked, but the ramdisk has no linker")
    for kind, vaddr, align in headers:
        if machine == ABIS["arm64"][1] and kind == PT_TLS and (align < MIN_TLS_ALIGN or vaddr % align):
            raise BuildError(f"{path}: PT_TLS p_align={align:#x} p_vaddr={vaddr:#x}, need alignment {MIN_TLS_ALIGN:#x}")
    return len(elf)


def compile_static(clang, abi, sources, out, extra=()):
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(clang), f"--target={ABIS[abi][0]}{API}", *extra, "-o", str(out), *map(str, sources)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise BuildError(f"clang failed:\n{result.stderr}")
    return out


def build_legacy_helper(out, ndk=None):
    """The unmodified GSI helper from src/, for the boot/profiles/gsi payload."""
    source = REPO / "src" / "apex-helper" / "apex_setup.c"
    compile_static(find_clang(ndk), "arm64", [source], out, ["-static", "-O2", "-s"])
    check_elf(out, ABIS["arm64"][1])
    return pathlib.Path(out)


def build_init(abi="arm64", out=None, ndk=None):
    out = pathlib.Path(out or OUT / ("hzos-init" if abi == "arm64" else f"hzos-init-{abi}"))
    compile_static(find_clang(ndk), abi, [HERE / "src" / s for s in SOURCES], out, CFLAGS)
    check_elf(out, ABIS[abi][1])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--abi", choices=sorted(ABIS), default="arm64")
    ap.add_argument("--ndk", type=pathlib.Path)
    ap.add_argument("--out", type=pathlib.Path)
    a = ap.parse_args()
    try:
        out = build_init(a.abi, a.out, a.ndk)
    except BuildError as e:
        print(f"build: {e}", file=sys.stderr)
        return 1
    print(f"{out} ({out.stat().st_size} bytes, static)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
