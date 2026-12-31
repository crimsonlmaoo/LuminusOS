#!/usr/bin/env python3
"""Inspect the staged v2.10 MemoryBroker permission strings and patch sites.

This is an offline artifact helper. It does not touch a headset or modify files.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
STAGE_LIB64 = REPO / "artifacts" / "xr" / "stage" / "system_ext" / "lib64"
PERMISSION = re.compile(
    rb"(?:horizonos|com\.oculus|android)\.permission\.[A-Za-z0-9_.]+"
)
LIBRARIES = (
    "libmemorybroker.so",
    "libmemorybrokerclient.so",
    "memorybrokerservice-aidl-V2-ndk.so",
)
PATCH_SITES = (0x10F8C, 0x184AC)


def permissions(path: Path) -> list[tuple[int, str]]:
    data = path.read_bytes()
    found: dict[str, int] = {}
    for match in PERMISSION.finditer(data):
        found.setdefault(match.group().decode("ascii"), match.start())
    return sorted((offset, name) for name, offset in found.items())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--original",
        type=Path,
        help="optional unpatched v2.10 libmemorybroker.so for byte comparison",
    )
    args = parser.parse_args()

    for name in LIBRARIES:
        path = STAGE_LIB64 / name
        if not path.is_file():
            print(f"missing: {path}")
            continue
        print(f"[{path.relative_to(REPO)}]")
        for offset, permission in permissions(path):
            print(f"  {offset:#06x} {permission}")

    staged = STAGE_LIB64 / "libmemorybroker.so"
    if staged.is_file():
        data = staged.read_bytes()
        original_data = args.original.read_bytes() if args.original else None
        print("[libmemorybroker patch sites]")
        for offset in PATCH_SITES:
            current = data[offset : offset + 4].hex()
            line = f"  {offset:#07x} staged={current}"
            if original_data is not None:
                line += f" original={original_data[offset : offset + 4].hex()}"
            print(line)


if __name__ == "__main__":
    main()
