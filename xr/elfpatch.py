"""In-place ELF edits that keep every offset: reuse optional .dynamic entries and suffixes of existing strings."""
from __future__ import annotations

import io
import struct

from elftools.elf.elffile import ELFFile

DT_NULL, DT_NEEDED, DT_SYMENT, DT_SONAME = 0, 1, 11, 14
DT_RELACOUNT, DT_FLAGS_1 = 0x6FFFFFF9, 0x6FFFFFFB
EXPENDABLE = (DT_NULL, DT_RELACOUNT, DT_FLAGS_1, DT_SYMENT)


def _dynamic(data: bytes):
    elf = ELFFile(io.BytesIO(data))
    segment = next(elf.iter_segments("PT_DYNAMIC"))
    strtab = next(t.entry.d_val for t in segment.iter_tags("DT_STRTAB"))
    strsz = next(t.entry.d_val for t in segment.iter_tags("DT_STRSZ"))
    offset = next(elf.address_offsets(strtab))
    return segment["p_offset"], segment["p_filesz"], data[offset:offset + strsz]


def suffix(data: bytes, name: str) -> int:
    """Offset of NAME inside .dynstr, where it may be the tail of a longer string."""
    index = _dynamic(data)[2].find(name.encode() + b"\0")
    if index < 0:
        raise ValueError(f"{name!r} is not a suffix of any .dynstr entry")
    return index


def add_needed(data: bytes, name: str) -> bytes:
    """Turn one entry that bionic ignores or treats as optional into DT_NEEDED."""
    out = bytearray(data)
    start, size, _ = _dynamic(data)
    value = suffix(data, name)
    slots = {}
    for pos in range(start, start + size - 16, 16):  # the last entry must stay DT_NULL
        tag, old = struct.unpack_from("<qQ", out, pos)
        # bionic always binds immediately, so DF_1_NOW (1) on its own carries no information.
        if tag in EXPENDABLE and not (tag == DT_FLAGS_1 and old != 1):
            slots.setdefault(tag, pos)
        if tag == DT_NULL:
            break
    for tag in EXPENDABLE:
        if tag in slots:
            struct.pack_into("<qQ", out, slots[tag], DT_NEEDED, value)
            return bytes(out)
    raise ValueError("no dynamic entry to reuse")


def set_soname(data: bytes, name: str) -> bytes:
    out = bytearray(data)
    start, size, _ = _dynamic(data)
    value = suffix(data, name)
    for pos in range(start, start + size, 16):
        if struct.unpack_from("<q", out, pos)[0] == DT_SONAME:
            struct.pack_into("<Q", out, pos + 8, value)
            return bytes(out)
    raise ValueError("no DT_SONAME")


def patch_code(data: bytes, address: int, old: bytes, new: bytes) -> bytes:
    """Replace instructions at a virtual address, only if they are the ones that were analysed."""
    offset = next(ELFFile(io.BytesIO(data)).address_offsets(address))
    if len(old) != len(new) or data[offset:offset + len(old)] != old:
        raise ValueError(f"unexpected code at {address:#x}")
    return data[:offset] + new + data[offset + len(old):]
