#!/usr/bin/env python3
"""Disassemble one function (exported name or 0xADDR:0xLEN) with PLT and string annotations. usage: fn.py lib.so NAME"""
import sys
import capstone
from elftools.elf.elffile import ELFFile

path, want = sys.argv[1:3]
elf = ELFFile(open(path, "rb"))
raw = open(path, "rb").read()
segs = [(s["p_vaddr"], s["p_offset"], s["p_filesz"], s["p_flags"]) for s in elf.iter_segments("PT_LOAD")]


def off(va):
    for v, o, n, _ in segs:
        if v <= va < v + n:
            return va - v + o
    return None


dynsym = elf.get_section_by_name(".dynsym")
got = {}
for sec in elf.iter_sections():
    if sec["sh_type"] == "SHT_RELA":
        for r in sec.iter_relocations():
            sym = dynsym.get_symbol(r["r_info_sym"])
            got[r["r_offset"]] = sym.name if sym.name else f"*{r['r_addend']:#x}"
names = {s["st_value"]: s.name for s in dynsym.iter_symbols() if s["st_value"]}
md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
plt = {}
p = elf.get_section_by_name(".plt")
if p:
    regs = {}
    start = None
    for i in md.disasm(p.data(), p["sh_addr"]):
        if i.mnemonic == "adrp":
            start, page = i.address, int(i.op_str.split("#")[1], 16)
        elif i.mnemonic == "ldr" and start is not None and "#" in i.op_str:
            plt[start] = got.get(page + int(i.op_str.split("#")[1].rstrip("]!"), 16), "?")
            plt[start - 4] = plt[start]
            start = None


def text(va):
    o = off(va)
    if o is None:
        return None
    s = raw[o:raw.find(b"\0", o)][:140]
    return s.decode() if len(s) > 2 and all(31 < c < 127 or c in (9, 10) for c in s) else None


if want.startswith("0x"):
    a, n = (int(x, 16) for x in want.split(":"))
else:
    s = next(s for s in dynsym.iter_symbols() if s.name == want)
    a, n = s["st_value"], s["st_size"]
page = {}
for i in md.disasm(raw[off(a):off(a) + n], a):
    note = ""
    ops = [x.strip() for x in i.op_str.split(",")]
    if i.mnemonic == "adrp":
        page[ops[0]] = int(ops[1][1:], 16)
    elif i.mnemonic == "add" and len(ops) == 3 and ops[1] in page and ops[2].startswith("#"):
        va = page[ops[1]] + int(ops[2][1:], 16)
        note = repr(text(va)) if text(va) else names.get(va, f"{va:#x}")
    elif i.mnemonic == "adr":
        note = repr(text(int(ops[1][1:], 16)))
    elif i.mnemonic == "ldr" and "[" in i.op_str and "#" in i.op_str:
        base = i.op_str.split("[")[1].split(",")[0]
        if base in page:
            va = page[base] + int(i.op_str.split("#")[1].rstrip("]!"), 16)
            note = got.get(va, f"[{va:#x}]")
    elif i.mnemonic in ("bl", "b") and ops[0].startswith("#"):
        t = int(ops[0][1:], 16)
        note = plt.get(t) or names.get(t, "")
    print(f"{i.address:x}: {i.mnemonic} {i.op_str}   {'; ' + note if note else ''}")
