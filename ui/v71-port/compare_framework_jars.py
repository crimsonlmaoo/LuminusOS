#!/usr/bin/env python3
"""Compare Android/Oculus framework JARs inside extracted system partitions."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
from pathlib import Path
import sys


def load_reader(path: Path):
    spec = importlib.util.spec_from_file_location("hzos_v71_framework_reader", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load partition reader: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def inventory(manifest_path: Path, reader) -> dict[str, tuple[int, str]]:
    import json

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source = reader.Source(Path(manifest["source_root"]))
    result: dict[str, tuple[int, str]] = {}
    try:
        for partition in source.trees:
            for path in source.paths(partition):
                lowered = path.casefold()
                if not lowered.endswith(".jar"):
                    continue
                # Keep platform/framework jars and Meta/Horizon/VR jars. This excludes
                # unrelated application-local jars and test fixtures in APKs.
                name = Path(path).name.casefold()
                in_framework = "/framework/" in lowered or lowered.startswith("system/framework/")
                vendor_named = any(token in name for token in ("oculus", "horizon", "vr", "guardian", "openxr", "runtime"))
                if not in_framework and not vendor_named:
                    continue
                data = source.read(path)
                result[path] = (len(data), hashlib.sha256(data).hexdigest())
    finally:
        source.close()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("comparison", type=Path)
    args = parser.parse_args(argv)
    reader_path = Path(__file__).resolve().parents[2] / "vendor" / "meta" / "hollywood" / "extract-files.py"
    try:
        reader = load_reader(reader_path)
        baseline = inventory(args.baseline.resolve(), reader)
        comparison = inventory(args.comparison.resolve(), reader)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"compare_framework_jars: error: {exc}", file=sys.stderr)
        return 2

    added = sorted(comparison.keys() - baseline.keys())
    removed = sorted(baseline.keys() - comparison.keys())
    changed = sorted(path for path in baseline.keys() & comparison.keys()
                     if baseline[path][1] != comparison[path][1])
    print(f"Platform/vendor JAR candidates: {len(baseline)} -> {len(comparison)}")
    print(f"Added: {len(added)}, removed: {len(removed)}, changed: {len(changed)}")
    for label, paths, inventory_set in (("ADDED", added, comparison), ("REMOVED", removed, baseline)):
        for path in paths:
            size, digest = inventory_set[path]
            print(f"{label} {path} ({size} bytes, sha256 {digest[:16]}…)")
    for path in changed:
        old_size, old_hash = baseline[path]
        new_size, new_hash = comparison[path]
        print(f"CHANGED {path}: {old_size} -> {new_size} bytes, sha256 {old_hash[:16]}… -> {new_hash[:16]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
