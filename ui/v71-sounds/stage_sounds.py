#!/usr/bin/env python3
"""Stage v71 audio replacements for the stock HZOS LineageOS GSI.

The raw GSI is read-only. Copies and a provenance manifest are written under
artifacts/v71-sounds/; this script does not modify an image or contact a device.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import uuid
from collections import Counter, defaultdict
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GSI_IMAGE = ROOT / "artifacts" / "gsi" / "lineage21-base.img"
DEFAULT_V71_ROOT = ROOT / "artifacts" / "v71-ui" / "51203760112800150"
DEFAULT_OUTPUT = ROOT / "artifacts" / "v71-sounds"
V71_BUILD_ID = "51203760112800150"
AUDIO_SUFFIXES = {
    ".3gp", ".3gpp", ".aac", ".ac3", ".aiff", ".alac", ".amr", ".awb",
    ".caf", ".flac", ".m4a", ".m4b", ".mid", ".midi", ".mka", ".mp3",
    ".oga", ".ogg", ".opus", ".qcp", ".wav", ".weba", ".wma", ".wem",
}
AUDIO_CATEGORIES = {"alarms", "notifications", "ringtones", "ui"}

# Applied only when no same-category filename match exists. The NFC names are
# semantic suggestions; all other unmatched files use a category fallback.
UI_ALIASES = {
    "nfcfailure.ogg": "KeypressInvalid.ogg",
    "nfcinitiated.ogg": "Effect_Tick.ogg",
    "nfcsuccess.ogg": "Trusted.ogg",
    "nfctransfercomplete.ogg": "Trusted.ogg",
    "nfctransferinitiated.ogg": "Effect_Tick.ogg",
}
CATEGORY_FALLBACKS = {
    "alarms": "Timer.ogg",
    "notifications": "Ariel.ogg",
    "ringtones": "Atria.ogg",
    "ui": "Effect_Tick.ogg",
}


class StageError(RuntimeError):
    """Raised when an input is missing, inconsistent, or unsafe to stage."""


def load_ext4_reader() -> Any:
    module_path = ROOT / "vendor" / "meta" / "hollywood" / "extract-files.py"
    spec = importlib.util.spec_from_file_location("hzos_v71_sounds_ext4_reader", module_path)
    if spec is None or spec.loader is None:
        raise StageError(f"cannot load repository ext4 reader: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.Ext4Image


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stock_audio_paths(image: Path) -> list[str]:
    reader_type = load_ext4_reader()
    reader = reader_type(image)
    try:
        paths = []
        for raw in reader.paths():
            path = PurePosixPath("/" + raw.lstrip("/"))
            parts = [part.casefold() for part in path.parts]
            if "media" not in parts:
                continue
            try:
                media_index = parts.index("media")
                if parts[media_index + 1] != "audio" or parts[media_index + 2] not in AUDIO_CATEGORIES:
                    continue
            except IndexError:
                continue
            if path.suffix.casefold() in AUDIO_SUFFIXES:
                paths.append(path.as_posix())
        return sorted(set(paths), key=str.casefold)
    finally:
        reader.close()


def load_v71_audio(v71_root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    manifest_path = v71_root / "manifest.json"
    if not manifest_path.is_file():
        raise StageError(f"v71 staged manifest is missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("build_id") != V71_BUILD_ID:
        raise StageError(f"expected Quest 2 v71 build {V71_BUILD_ID}, got {manifest.get('build_id')!r}")

    by_category: dict[str, dict[str, Any]] = defaultdict(dict)
    by_source_path: dict[str, str] = {}
    root = v71_root.resolve()
    for record in manifest.get("files", []):
        source_path = record.get("source_path", "")
        if not (record.get("category") == "audio" and source_path.startswith("product/media/audio/")):
            continue
        parts = PurePosixPath(source_path).parts
        if len(parts) < 5 or parts[3] not in AUDIO_CATEGORIES:
            continue
        staged_name = record.get("staged_path")
        if not staged_name:
            continue
        source_file = (v71_root / staged_name).resolve()
        try:
            source_file.relative_to(root)
        except ValueError as error:
            raise StageError(f"v71 source escapes extraction root: {staged_name}") from error
        if not source_file.is_file():
            raise StageError(f"staged v71 audio is missing: {source_file}")
        source_digest = sha256_file(source_file)
        if source_digest != record.get("sha256"):
            raise StageError(f"v71 manifest SHA-256 mismatch: {source_path}")
        entry = {
            "source_path": source_path,
            "staged_path": staged_name,
            "source_file": source_file,
            "sha256": source_digest,
            "size_bytes": source_file.stat().st_size,
        }
        key = PurePosixPath(source_path).name.casefold()
        if key in by_category[parts[3]]:
            raise StageError(f"duplicate v71 audio filename in {parts[3]}: {source_path}")
        by_category[parts[3]][key] = entry
        by_source_path[source_path] = source_digest

    if not by_source_path:
        raise StageError("v71 manifest contains no standalone product/media/audio files")
    missing_categories = sorted(AUDIO_CATEGORIES - set(by_category))
    if missing_categories:
        raise StageError("v71 audio is missing categories: " + ", ".join(missing_categories))
    return dict(by_category), by_source_path


def choose_source(target_path: str, by_category: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], str, str]:
    target = PurePosixPath(target_path)
    parts = [part.casefold() for part in target.parts]
    category = parts[parts.index("audio") + 1]
    inventory = by_category[category]
    target_name = target.name

    exact = inventory.get(target_name.casefold())
    if exact:
        return exact, "filename_match", "same filename and category"

    cross_category = [
        entries[target_name.casefold()]
        for other_category, entries in sorted(by_category.items())
        if other_category != category and target_name.casefold() in entries
    ]
    if len(cross_category) == 1:
        return cross_category[0], "filename_match_other_category", "same v71 filename exists in another audio category; target category is preserved"
    if len(cross_category) > 1:
        sources = ", ".join(item["source_path"] for item in cross_category)
        raise StageError(f"ambiguous cross-category v71 filename {target_name}: {sources}")

    if category == "alarms" and target.stem.casefold().endswith("-old"):
        canonical_name = target.stem[:-4] + target.suffix
        canonical = inventory.get(canonical_name.casefold())
        if canonical:
            return canonical, "name_alias", "GSI -old variant mapped to the v71 current-name file"

    if category == "ui":
        alias_name = UI_ALIASES.get(target_name.casefold())
        if alias_name:
            alias = inventory.get(alias_name.casefold())
            if alias:
                return alias, "semantic_alias", "named NFC event mapped to a related v71 UI sound"

    fallback_name = CATEGORY_FALLBACKS[category]
    fallback = inventory.get(fallback_name.casefold())
    if fallback is None:
        raise StageError(f"required {category} fallback is missing from the v71 inventory: {fallback_name}")
    return fallback, "category_fallback", f"no same-name v71 file; use the {category} fallback {fallback_name}"


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gsi-image", type=Path, default=DEFAULT_GSI_IMAGE,
                        help="read-only raw ext4 base GSI image (default: artifacts/gsi/lineage21-base.img)")
    parser.add_argument("--v71-root", type=Path, default=DEFAULT_V71_ROOT,
                        help="staged Quest 2 v71 UI extraction root")
    args = parser.parse_args(argv)

    gsi_image = args.gsi_image.expanduser().resolve()
    v71_root = args.v71_root.expanduser().resolve()
    if not gsi_image.is_file():
        raise StageError(f"GSI image is missing: {gsi_image}")
    if gsi_image.stat().st_size == 0:
        raise StageError(f"GSI image is empty: {gsi_image}")

    v71_audio, _ = load_v71_audio(v71_root)
    stock_paths = stock_audio_paths(gsi_image)
    if not stock_paths:
        raise StageError(f"no supported media/audio files found in GSI image: {gsi_image}")

    partial = DEFAULT_OUTPUT.with_name(DEFAULT_OUTPUT.name + ".partial-" + uuid.uuid4().hex[:8])
    tree_root = partial / "tree"
    records: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    try:
        tree_root.mkdir(parents=True)
        for target_path in stock_paths:
            source, method, rationale = choose_source(target_path, v71_audio)
            staged_path = tree_root.joinpath(*PurePosixPath(target_path.lstrip("/")).parts)
            staged_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source["source_file"], staged_path)
            copied_sha256 = sha256_file(staged_path)
            if copied_sha256 != source["sha256"]:
                raise StageError(f"staged copy SHA-256 mismatch for {target_path}")
            records.append({
                "target_path": target_path,
                "staged_path": staged_path.relative_to(partial).as_posix(),
                "source_path": source["source_path"],
                "sha256": copied_sha256,
                "size_bytes": staged_path.stat().st_size,
                "mapping": method,
                "exact_filename_match": method in {"filename_match", "filename_match_other_category"},
                "mapping_note": rationale,
            })
            counts[method] += 1

        unmatched = [record for record in records if not record["exact_filename_match"]]
        by_category: dict[str, Counter[str]] = defaultdict(Counter)
        for record in records:
            parts = PurePosixPath(record["target_path"]).parts
            category = parts[[part.casefold() for part in parts].index("audio") + 1]
            by_category[category][record["mapping"]] += 1

        v71_inventory = []
        for category in sorted(v71_audio):
            for key in sorted(v71_audio[category]):
                source = v71_audio[category][key]
                v71_inventory.append({
                    "source_path": source["source_path"],
                    "sha256": source["sha256"],
                    "size_bytes": source["size_bytes"],
                })

        manifest = {
            "schema_version": 1,
            "gsi_image": str(gsi_image),
            "v71_build_id": V71_BUILD_ID,
            "v71_manifest": str(v71_root / "manifest.json"),
            "staged_tree": str(DEFAULT_OUTPUT / "tree"),
            "summary": {
                "stock_audio_files": len(records),
                "same_category_filename_matches": counts["filename_match"],
                "cross_category_filename_matches": counts["filename_match_other_category"],
                "exact_filename_matches": counts["filename_match"] + counts["filename_match_other_category"],
                "name_aliases": counts["name_alias"],
                "semantic_aliases": counts["semantic_alias"],
                "category_fallbacks": counts["category_fallback"],
                "without_exact_v71_filename": len(unmatched),
                "by_category": {category: dict(sorted(values.items()))
                                for category, values in sorted(by_category.items())},
            },
            "v71_audio_inventory": v71_inventory,
            "files": records,
            "unmatched_stock_sounds": [
                {key: record[key] for key in ("target_path", "source_path", "mapping", "mapping_note", "sha256")}
                for record in unmatched
            ],
            "notes": [
                "Stock GSI image was opened read-only; no image or device was modified.",
                "Every supported stock audio target is copied into the staging tree, using an exact filename from the same category or another v71 audio category when available.",
                "Files without an exact v71 filename are explicit proposals: aliases for -old alarms and NFC UI events, then same-category fallback audio.",
                "Category fallback choices are practical staging defaults, not verified semantic equivalents; review them on-device.",
            ],
        }
        write_json(partial / "manifest.json", manifest)
        (partial / "README.txt").write_text(
            "Local v71 sound staging output\n\n"
            "tree/ mirrors the target GSI filesystem paths recorded in manifest.json.\n"
            "The input GSI image was read-only. Re-run ui/v71-sounds/stage_sounds.py to regenerate.\n"
            "Files not present by name in v71 use documented approximate mappings in manifest.json.\n"
            "Extracted firmware sounds are proprietary local assets; do not redistribute this folder.\n",
            encoding="utf-8",
        )
        if DEFAULT_OUTPUT.exists():
            shutil.rmtree(DEFAULT_OUTPUT)
        os.replace(partial, DEFAULT_OUTPUT)
    except Exception:
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)
        raise

    print(f"Staged {len(records)} stock sound targets in {DEFAULT_OUTPUT / 'tree'}")
    print(f"Exact filename matches: {counts['filename_match'] + counts['filename_match_other_category']} "
          f"({counts['filename_match']} same category, {counts['filename_match_other_category']} cross category)")
    print(f"No exact v71 filename: {len(unmatched)} "
          f"(name aliases {counts['name_alias']}, semantic aliases {counts['semantic_alias']}, "
          f"category fallbacks {counts['category_fallback']})")
    print(f"Manifest: {DEFAULT_OUTPUT / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError, StageError) as error:
        print(f"stage_sounds: error: {error}", file=sys.stderr)
        raise SystemExit(2)
