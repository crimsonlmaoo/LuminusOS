#!/usr/bin/env python3
"""Print a compact package or asset inventory from extract_v71_ui.py's manifest."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="staged manifest.json")
    parser.add_argument("--category", help="limit output to a category, e.g. audio or native_library")
    parser.add_argument("--component", help="limit output to a component, e.g. vrshell or systemui")
    parser.add_argument("--packages", action="store_true", help="print package names and source APK paths")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"list_ui_assets: cannot read manifest: {exc}", file=sys.stderr)
        return 2
    if args.packages:
        for package, details in sorted(data.get("packages", {}).items()):
            print(f"{package} [{details.get('component', 'unknown')}]")
            for path in details.get("source_paths", []):
                print(f"  {path}")
        return 0
    records = [record for record in data.get("files", [])
               if (not args.category or record.get("category") == args.category)
               and (not args.component or record.get("component") == args.component)]
    for record in records:
        print("\t".join((
            record.get("category", ""),
            record.get("component", ""),
            record.get("package") or "-",
            str(record.get("size_bytes", "")),
            record.get("source_path", ""),
            record.get("staged_path", ""),
        )))
    print(f"Listed {len(records)} files", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
