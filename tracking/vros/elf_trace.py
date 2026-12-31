#!/usr/bin/env python3
"""Offline AArch64 ELF string-xref and disassembly helper.

Examples (Windows host):
  python tracking/vros/elf_trace.py runtime.so --xref "New VROS control status:"
  python tracking/vros/elf_trace.py runtime.so --xref "vros_signal" --xref "HandTrackingControlInterface"
  python tracking/vros/elf_trace.py runtime.so --around 0x606000 --count 80

The xref pass follows simple ADRP + ADD string-address constructions. It reads
ELFs only and does not need a device, IDA, or a working Android image.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from elftools.elf.elffile import ELFFile


def number(text: str) -> int:
    return int(text.strip().lstrip("#"), 0)


def elf_symbols(elf: ELFFile):
    result = []
    section = elf.get_section_by_name(".symtab")
    if section is None:
        return result
    for symbol in section.iter_symbols():
        if symbol.name and symbol["st_info"]["type"] == "STT_FUNC":
            result.append((int(symbol["st_value"]), int(symbol["st_size"]), symbol.name))
    return sorted(result)


def owner(symbols, address: int) -> str:
    nearest = None
    for start, size, name in symbols:
        if start > address:
            break
        if size == 0 or address < start + size:
            nearest = (start, name)
    return "<no function symbol>" if nearest is None else f"{nearest[1]}+{address - nearest[0]:#x}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("elf", type=Path)
    ap.add_argument("--xref", action="append", default=[], help="search for this exact string; repeatable")
    ap.add_argument("--offset", action="append", default=[], help="search for an ELF virtual address; repeatable")
    ap.add_argument("--around", help="disassemble from this virtual address")
    ap.add_argument("--count", type=int, default=48, help="instruction count for --around (default: 48)")
    ap.add_argument("--scan-start", help="start xref scan at this virtual address")
    ap.add_argument("--scan-end", help="stop xref scan at this virtual address")
    args = ap.parse_args()

    raw = args.elf.read_bytes()
    with args.elf.open("rb") as stream:
        elf = ELFFile(stream)
        text = elf.get_section_by_name(".text")
        if text is None:
            ap.error("ELF has no .text section")
        code = text.data()
        code_addr = int(text["sh_addr"])
        symbols = elf_symbols(elf)
        section_map = [
            (int(section["sh_offset"]), int(section["sh_offset"]) + int(section["sh_size"]),
             int(section["sh_addr"]))
            for section in elf.iter_sections()
        ]

    if args.around is not None:
        start = number(args.around)
        # --around is centered approximately at start; useful function heads can
        # be printed directly by choosing the address where output should begin.
        skip = max(0, start - code_addr)
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        shown = 0
        for ins in md.disasm(code[skip:], code_addr + skip):
            if shown == 0:
                print(f"{ins.address:#x}: {owner(symbols, ins.address)}")
            print(f"{ins.address:08x}: {ins.mnemonic:7s} {ins.op_str}")
            shown += 1
            if shown >= args.count:
                break
        return 0

    wanted: dict[int, list[str]] = defaultdict(list)
    for needle in args.xref:
        needle_bytes = needle.encode("utf-8")
        file_off = raw.find(needle_bytes)
        if file_off < 0:
            print(f"string not found: {needle!r}")
            continue
        va = None
        for start, end, address in section_map:
            if start <= file_off < end:
                va = address + file_off - start
                break
        if va is None:
            print(f"string file offset {file_off:#x} has no containing section: {needle!r}")
            continue
        wanted[va].append(needle)
        print(f"string {needle!r}: file={file_off:#x}, vaddr={va:#x}")
    for value in args.offset:
        va = number(value)
        wanted[va].append(f"@{va:#x}")
        print(f"address {va:#x}:")
    if not wanted:
        return 0

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    regs: dict[str, int] = {}
    hits: dict[int, list[int]] = defaultdict(list)
    scan_start = number(args.scan_start) if args.scan_start else code_addr
    scan_end = number(args.scan_end) if args.scan_end else code_addr + len(code)
    first = max(0, scan_start - code_addr)
    last = min(len(code), scan_end - code_addr)
    for ins in md.disasm(code[first:last], code_addr + first):
        parts = [part.strip() for part in ins.op_str.split(",")]
        if ins.mnemonic == "adr" and len(parts) >= 2:
            try:
                candidate = number(parts[1])
                if candidate in wanted:
                    hits[candidate].append(ins.address)
                regs[parts[0]] = candidate
            except ValueError:
                regs.pop(parts[0], None)
            continue
        if ins.mnemonic == "adrp" and len(parts) >= 2:
            try:
                regs[parts[0]] = number(parts[1])
            except ValueError:
                regs.pop(parts[0], None)
            continue
        if ins.mnemonic == "add" and len(parts) == 3 and parts[0] == parts[1]:
            try:
                candidate = regs[parts[1]] + number(parts[2])
            except (KeyError, ValueError):
                regs.pop(parts[0], None)
            else:
                if candidate in wanted:
                    hits[candidate].append(ins.address)
                regs[parts[0]] = candidate
            continue
        # Keep only register values that survive instructions which do not
        # overwrite their destination. ADRP/ADD are the sequence of interest.
        if parts and re.fullmatch(r"[xw](?:[0-9]|[12][0-9]|30)", parts[0]):
            if ins.mnemonic not in ("str", "strb", "strh", "stp", "cmp", "tst", "cbz", "cbnz", "tbz", "tbnz"):
                regs.pop(parts[0], None)

    for va, labels in wanted.items():
        print(f"xref results for {', '.join(repr(v) for v in labels)} @ {va:#x}:")
        for address in hits.get(va, []):
            print(f"  {address:#x}  {owner(symbols, address)}")
        if not hits.get(va):
            print("  no ADRP+ADD xref found (alternate address materialization may be used)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
