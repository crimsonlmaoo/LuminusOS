#!/usr/bin/env python3
"""Inspect, split and build DTBO images (Android dt_table format, stdlib only, offline).

  info    IMAGE                 table and overlay summary, plus the AVB hash check if present
  unpack  IMAGE DIR             one .dtbo file per entry
  build   OUT.img A.dtbo ...    dt_table image without an AVB footer

The bootloader picks the overlay by the qcom,board-id inside it, so the table's id and rev stay 0
like in the stock image. HZOS never writes the dtbo partition. A temporary `fastboot boot` uses
the stock one, so a kernel for that flow must work with the stock overlays.
"""
import argparse
import hashlib
import pathlib
import struct
import sys

from bootimg import Avb, BootImageError, FDT_MAGIC, describe_dtb, write_new

MAGIC = 0xD7B7AB1E
HEADER = struct.Struct(">8I")
ENTRY = struct.Struct(">8I")
PAGE = 4096


def parse(data):
    """Return the overlays of a dt_table image as bytes objects, in table order."""
    if len(data) < HEADER.size:
        raise BootImageError("dtbo: too small")
    magic, total, header_size, entry_size, count, entries_off, _page, version = HEADER.unpack_from(data)
    if magic != MAGIC or header_size != HEADER.size or entry_size != ENTRY.size or version != 0:
        raise BootImageError("dtbo: not a version 0 dt_table image")
    if total > len(data) or entries_off + count * entry_size > total:
        raise BootImageError("dtbo: table runs past the image")
    overlays = []
    for i in range(count):
        size, offset = ENTRY.unpack_from(data, entries_off + i * entry_size)[:2]
        blob = data[offset:offset + size]
        if offset + size > total or size < 40 or struct.unpack_from(">II", blob) != (FDT_MAGIC, size):
            raise BootImageError(f"dtbo: entry {i} is not a device tree")
        overlays.append(blob)
    return overlays


def build(overlays):
    if not overlays:
        raise BootImageError("dtbo: no overlays")
    offset = HEADER.size + ENTRY.size * len(overlays)
    table, body, boards = b"", b"", set()
    for blob in overlays:
        if len(blob) < 40 or struct.unpack_from(">II", blob) != (FDT_MAGIC, len(blob)):
            raise BootImageError("dtbo: input is not a device tree")
        info = describe_dtb(blob)
        board = tuple(info["board_id"])
        if not board or board in boards:
            raise BootImageError(f"dtbo: {info['model']!r} has a missing or duplicate board-id {board}")
        boards.add(board)
        table += ENTRY.pack(len(blob), offset, 0, 0, 0, 0, 0, 0)
        body += blob
        offset += len(blob)
    return HEADER.pack(MAGIC, offset, HEADER.size, ENTRY.size, len(overlays), HEADER.size, PAGE, 0) + table + body


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("info")
    p.add_argument("image", type=pathlib.Path)
    p = sub.add_parser("unpack")
    p.add_argument("image", type=pathlib.Path)
    p.add_argument("dir", type=pathlib.Path)
    p = sub.add_parser("build")
    p.add_argument("out", type=pathlib.Path)
    p.add_argument("overlays", nargs="+", type=pathlib.Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build":
            data = build([p.read_bytes() for p in a.overlays])
            path = write_new(a.out, data, a.overlays)
            print(f"{path} ({len(data)} bytes, {len(a.overlays)} overlays) sha256={hashlib.sha256(data).hexdigest()}")
            return 0
        data = a.image.read_bytes()
        for i, blob in enumerate(parse(data)):
            info = describe_dtb(blob)
            name = f"{i}-board-{'-'.join(map(str, info['board_id']))}.dtbo"
            if a.cmd == "unpack":
                write_new(a.dir / name, blob, [a.image])
            print(f"{name:28s} {info['size']:8d}  {info['model']}")
        if data[-64:-60] == b"AVBf":
            avb = Avb.parse(data)
            state = "ok" if avb.matches(data) else "MISMATCH"
            print(f"partition {len(data)} bytes, avb partition {avb.partition}, hash {state}")
            return 0 if state == "ok" else 1
    except (BootImageError, OSError) as e:
        print(f"dtbo: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
