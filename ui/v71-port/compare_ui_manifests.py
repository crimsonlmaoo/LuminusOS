#!/usr/bin/env python3
"""Compare two staged Quest UI manifests by APK package, path, and asset hash."""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import sys


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def package_apks(manifest: dict) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for record in manifest.get("files", []):
        if record.get("category") not in {"apk", "overlay_apk"}:
            continue
        package = record.get("package")
        if package:
            result[package][record["source_path"]] = record.get("sha256", "")
    return dict(result)


def assets_by_category(manifest: dict) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for record in manifest.get("files", []):
        category = record.get("category", "unknown")
        if category in {"apk", "overlay_apk", "dex_cache", "native_library", "apk_native_library"}:
            continue
        result[category][record.get("source_path", "")] = record.get("sha256", "")
    return dict(result)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="for example the v71 manifest")
    parser.add_argument("comparison", type=Path, help="for example the current-stock manifest")
    parser.add_argument("--asset-limit", type=int, default=30,
                        help="maximum added/removed/changed asset paths per category (default: 30)")
    args = parser.parse_args(argv)
    try:
        left, right = load(args.baseline), load(args.comparison)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"compare_ui_manifests: cannot read input: {exc}", file=sys.stderr)
        return 2
    left_apks, right_apks = package_apks(left), package_apks(right)
    left_names, right_names = set(left_apks), set(right_apks)
    print(f"Builds: {left.get('build_id')} (Android {left.get('android_version')}) -> "
          f"{right.get('build_id')} (Android {right.get('android_version')})")
    print(f"Packages: {len(left_names)} -> {len(right_names)}")
    print("Added packages:")
    for name in sorted(right_names - left_names):
        print(f"  {name}: {', '.join(sorted(right_apks[name]))}")
    print("Removed packages:")
    for name in sorted(left_names - right_names):
        print(f"  {name}: {', '.join(sorted(left_apks[name]))}")
    changed = []
    for name in sorted(left_names & right_names):
        if left_apks[name] != right_apks[name]:
            changed.append(name)
    print(f"Changed APK package/path/hash sets ({len(changed)}):")
    for name in changed:
        print(f"  {name}")
        for path in sorted(set(left_apks[name]) | set(right_apks[name])):
            before = left_apks[name].get(path, "missing")
            after = right_apks[name].get(path, "missing")
            if before != after:
                print(f"    {path}: {before[:16]} -> {after[:16]}")
    for title, manifest in (("baseline", left), ("comparison", right)):
        counts = collections.Counter(record.get("category", "unknown") for record in manifest.get("files", []))
        print(f"{title} asset counts: " + ", ".join(f"{name}={count}" for name, count in sorted(counts.items())))
    left_assets, right_assets = assets_by_category(left), assets_by_category(right)
    for category in sorted(set(left_assets) | set(right_assets)):
        before, after = left_assets.get(category, {}), right_assets.get(category, {})
        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        changed_paths = sorted(path for path in set(before) & set(after) if before[path] != after[path])
        if added or removed or changed_paths:
            print(f"{category}: added={len(added)} removed={len(removed)} changed={len(changed_paths)}")
            for title, paths in (("added", added), ("removed", removed), ("changed", changed_paths)):
                for path in paths[:max(0, args.asset_limit)]:
                    print(f"  {title}: {path}")
                if len(paths) > args.asset_limit:
                    print(f"  {title}: ... and {len(paths) - args.asset_limit} more; see manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
