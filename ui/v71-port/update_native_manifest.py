#!/usr/bin/env python3
"""Refresh native dependency evidence for an already staged UI manifest."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
EXTRACTOR = HERE / "extract_v71_ui.py"
VENDOR_READER = REPO / "vendor" / "meta" / "hollywood" / "extract-files.py"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: update_native_manifest.py <manifest.json>", file=sys.stderr)
        return 2
    manifest_path = Path(args[0]).expanduser().resolve()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        extractor = load(EXTRACTOR, "hzos_v71_extractor")
        vendor_reader = load(VENDOR_READER, "hzos_vendor_extract_files_for_deps")
        source = vendor_reader.Source(Path(manifest["source_root"]))
        try:
            all_paths = [path for partition in source.trees for path in source.paths(partition)]
            paths_by_name: dict[str, list[str]] = {}
            for path in all_paths:
                name = Path(path).name
                if name.casefold().endswith(".so") and "/lib" in path.casefold():
                    paths_by_name.setdefault(name, []).append(path)
            apk_paths = sorted({record["source_path"] for record in manifest.get("files", [])
                                if record.get("category") in {"apk", "overlay_apk"}})
            dependencies, evidence = extractor.resolve_native_dependencies(
                source, apk_paths, vendor_reader, paths_by_name
            )
            existing = {record.get("source_path") for record in manifest.get("files", [])}
            output = manifest_path.parent
            for path in sorted(dependencies):
                if path not in existing:
                    manifest["files"].append(extractor.stage_stream(
                        source, path, output, path, component=extractor.component_for(path),
                        package=None, category="native_library"
                    ))
            manifest["files"].sort(key=lambda record: (
                record.get("category", ""), record.get("source_path", "").casefold()
            ))
            manifest["native_dependency_resolution"] = evidence
            manifest["notes"] = [note for note in manifest.get("notes", [])
                                 if "dependency evidence" not in note.casefold()]
            manifest["notes"].append(
                "Native dependency evidence resolves APK-local ELF libraries before partition libraries; unresolved names still need runtime review."
            )
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            unresolved = sum(1 for item in evidence if item.get("resolution") == "unresolved in extracted partitions")
            print(f"Updated {manifest_path}: {len(apk_paths)} APKs, {len(dependencies)} partition libraries, {unresolved} unresolved DT_NEEDED names")
            return 0
        finally:
            source.close()
    except (OSError, KeyError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"update_native_manifest: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
