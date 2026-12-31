#!/usr/bin/env python3
"""Check offline whether prebuilt vendor modules will load on a kernel built here.

    python -u -X utf8 kernel/scripts/check_modules.py --symvers artifacts/kernel/hollywood/Module.symvers \\
        --config artifacts/kernel/hollywood/config MODULE.ko ...

With CONFIG_MODVERSIONS the kernel refuses a module if the CRC of any imported symbol differs, or if
the flags in its vermagic do. The release in front of the flags is not compared.
"""
import argparse
import pathlib
import re
import struct
import sys

VERSION_ENTRY = 64  # struct modversion_info: unsigned long crc; char name[56]


def sections(elf):
    if elf[:6] != b"\x7fELF\x02\x01":
        raise ValueError("not a little-endian ELF64 file")
    shoff = struct.unpack_from("<Q", elf, 40)[0]
    size, count, names = struct.unpack_from("<HHH", elf, 58)
    headers = [struct.unpack_from("<IIQQQQ", elf, shoff + i * size) for i in range(count)]
    strings = headers[names][4]
    for name, _type, _flags, _addr, offset, length in headers:
        start = strings + name
        yield elf[start:elf.index(b"\0", start)].decode(), elf[offset:offset + length]


def read_module(elf):
    """Return ({symbol: crc}, vermagic)."""
    parts = dict(sections(elf))
    versions = parts.get("__versions", b"")
    crcs = {}
    for i in range(0, len(versions), VERSION_ENTRY):
        crc, name = struct.unpack_from("<Q56s", versions, i)
        crcs[name.rstrip(b"\0").decode()] = crc & 0xFFFFFFFF
    magic = re.search(rb"(?:^|\0)vermagic=([^\0]*)", parts.get(".modinfo", b""))
    return crcs, magic[1].decode() if magic else ""


def read_symvers(text):
    return {f[1]: int(f[0], 16) for f in (line.split("\t") for line in text.splitlines()) if len(f) >= 2}


def expected_flags(config):
    """The part of VERMAGIC_STRING after the release, for arm64."""
    flags = [("CONFIG_SMP", "SMP"), ("CONFIG_PREEMPT", "preempt"), ("CONFIG_MODULE_UNLOAD", "mod_unload"),
             ("CONFIG_MODVERSIONS", "modversions")]
    return " ".join([word for key, word in flags if f"\n{key}=y\n" in f"\n{config}\n"] + ["aarch64"])


def check(crcs, vermagic, symvers, flags):
    problems = []
    if not crcs:
        problems.append("has no symbol versions")
    if flags is not None and vermagic.partition(" ")[2].strip() != flags:
        problems.append(f"vermagic flags {vermagic.partition(' ')[2].strip()!r}, kernel has {flags!r}")
    for name, crc in sorted(crcs.items()):
        if name not in symvers:
            problems.append(f"{name} is not exported")
        elif symvers[name] != crc:
            problems.append(f"{name}: module {crc:#010x}, kernel {symvers[name]:#010x}")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--symvers", required=True, type=pathlib.Path)
    ap.add_argument("--config", type=pathlib.Path)
    ap.add_argument("modules", nargs="+", type=pathlib.Path)
    a = ap.parse_args(argv)
    failed = 0
    try:
        symvers = read_symvers(a.symvers.read_text(encoding="utf-8"))
        flags = expected_flags(a.config.read_text(encoding="utf-8")) if a.config else None
        for path in a.modules:
            problems = check(*read_module(path.read_bytes()), symvers, flags)
            failed += bool(problems)
            print(f"{'FAIL' if problems else 'ok  '} {path.name}")
            for p in problems[:10]:
                print(f"       {p}")
            if len(problems) > 10:
                print(f"       and {len(problems) - 10} more")
    except (OSError, ValueError, struct.error) as e:
        print(f"check_modules: {e}", file=sys.stderr)
        return 2
    print(f"{len(a.modules) - failed} of {len(a.modules)} modules match")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
