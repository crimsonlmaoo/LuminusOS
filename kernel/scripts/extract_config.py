#!/usr/bin/env python3
"""Print the .config and version banner embedded in a kernel (CONFIG_IKCONFIG), offline.

    python -u -X utf8 kernel/scripts/extract_config.py boot.img --out artifacts/kernel/stock.config

Accepts a raw arm64 Image or a boot image that holds one uncompressed, as on hollywood.
"""
import argparse
import pathlib
import re
import sys
import zlib


def extract(data):
    start = data.find(b"IKCFG_ST")
    if start < 0:
        raise ValueError("no embedded config (IKCFG_ST) found")
    stream = zlib.decompressobj(31)
    config = stream.decompress(data[start + 8:])
    if not stream.eof or not config.startswith(b"#"):
        raise ValueError("the embedded config is damaged")
    banner = re.search(rb"Linux version \d[^\0\n]*", data)
    return config, banner[0].decode("ascii", "replace") if banner else "unknown"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", type=pathlib.Path)
    ap.add_argument("--out", type=pathlib.Path)
    a = ap.parse_args()
    try:
        config, banner = extract(a.image.read_bytes())
        if a.out:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_bytes(config)
    except (OSError, ValueError, zlib.error) as e:
        print(f"extract_config: {e}", file=sys.stderr)
        return 1
    print(banner, file=sys.stderr)
    if not a.out:
        sys.stdout.buffer.write(config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
