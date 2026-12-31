#!/usr/bin/env python3
"""Check or apply the two fixed-offset v2.10 MemoryBroker instruction patches.

Writes only the requested output copy. The input is never modified.
"""
from __future__ import annotations

import argparse
from pathlib import Path


PATCHES = (
    (0x184AC, bytes.fromhex("00 03 00 36"), bytes.fromhex("1f 20 03 d5"), "suppressor bypass"),
    (0x10F8C, bytes.fromhex("48 f5 ff 35"), bytes.fromhex("aa ff ff 17"), "allocation access bypass"),
)
ACCESS_BRANCH_OFFSET = 0x10F8C
EXPECTED_TARGET = 0x10E34


def sign_extend(value: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (value ^ sign) - sign


def branch_target(word: int, pc: int, kind: str) -> int:
    if kind == "b":
        immediate = sign_extend(word & 0x03FFFFFF, 26)
    elif kind == "cbnz-w8":
        immediate = sign_extend((word >> 5) & 0x7FFFF, 19)
    else:
        raise ValueError(f"unknown AArch64 branch kind: {kind}")
    return pc + (immediate << 2)


def check_access_branch(data: bytes, patched: bool) -> None:
    encoded = data[ACCESS_BRANCH_OFFSET : ACCESS_BRANCH_OFFSET + 4]
    if len(encoded) != 4:
        raise ValueError("input is too short to contain the access branch")
    word = int.from_bytes(encoded, "little")
    if patched:
        if word & 0xFC000000 != 0x14000000:
            raise ValueError(f"0x10f8c is not an unconditional AArch64 B: {encoded.hex(' ')}")
        target = branch_target(word, ACCESS_BRANCH_OFFSET, "b")
    else:
        if word & 0x7F00001F != 0x35000008:
            raise ValueError(f"0x10f8c is not the expected CBNZ W8: {encoded.hex(' ')}")
        target = branch_target(word, ACCESS_BRANCH_OFFSET, "cbnz-w8")
    if target != EXPECTED_TARGET:
        raise ValueError(f"0x10f8c branch target is 0x{target:x}, expected 0x{EXPECTED_TARGET:x}")


def patch_copy(data: bytes) -> bytes:
    output = bytearray(data)
    for offset, original, replacement, name in PATCHES:
        actual = bytes(output[offset : offset + len(original)])
        if len(actual) != len(original):
            raise ValueError(f"input is too short for {name} at 0x{offset:x}")
        if actual == original:
            output[offset : offset + len(original)] = replacement
        elif actual != replacement:
            raise ValueError(
                f"unexpected bytes for {name} at 0x{offset:x}: "
                f"found {actual.hex(' ')}, expected {original.hex(' ')} or {replacement.hex(' ')}"
            )
    result = bytes(output)
    check_patched(result)
    return result


def check_patched(data: bytes) -> None:
    if len(data) < ACCESS_BRANCH_OFFSET + 4:
        raise ValueError("input is too short for the MemoryBroker patch offsets")
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("input is not a little-endian ELF64 file")
    if int.from_bytes(data[18:20], "little") != 183:
        raise ValueError("input ELF machine is not AArch64")
    for offset, _original, replacement, name in PATCHES:
        actual = data[offset : offset + len(replacement)]
        if actual != replacement:
            raise ValueError(
                f"{name} at 0x{offset:x}: found {actual.hex(' ')}, "
                f"expected patched bytes {replacement.hex(' ')}"
            )
    check_access_branch(data, patched=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="original or already-patched ELF")
    parser.add_argument("--output", type=Path, help="new patched copy path; must not already exist")
    parser.add_argument("--check", action="store_true", help="verify that both patches are already present")
    args = parser.parse_args()

    source = args.input.resolve(strict=True)
    data = source.read_bytes()
    if args.check:
        if args.output is not None:
            parser.error("--check does not accept --output")
        check_patched(data)
        print(f"OK: both patches and branch target verified in {source}")
        return 0

    if args.output is None:
        parser.error("--output is required unless --check is used")
    destination = args.output.resolve()
    if destination == source:
        parser.error("output must differ from input; the input is never modified")
    if destination.exists():
        parser.error(f"output already exists: {destination}")

    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        parser.error("input is not a little-endian ELF64 file")
    if int.from_bytes(data[18:20], "little") != 183:
        parser.error("input ELF machine is not AArch64")
    output = patch_copy(data)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as stream:
        stream.write(output)
    print(f"OK: wrote patched copy to {destination}")
    print(f"OK: 0x{ACCESS_BRANCH_OFFSET:x} branches to 0x{EXPECTED_TARGET:x}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
