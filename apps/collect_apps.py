#!/usr/bin/env python3
"""Collect and stage apps from the current Quest 2 headset build (offline).

Primary input is an already-extracted OTA root directory (see ota/extract_ota.py)
or a directory snapshot pulled from the headset earlier. This tool never invokes
adb/usb and never downloads anything.

By default it only analyses and prints a summary. Pass --stage to copy selected
APKs into the ignored artifacts directory for local-only HZOS integration.
Meta/Oculus APKs are proprietary: never commit or redistribute the staged files.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / "artifacts" / "apps" / "current-headset" / "staged"
DEFAULT_MANIFEST = ROOT / "artifacts" / "apps" / "current-headset-manifest.json"
PARTITIONS = ("system", "system_ext", "product", "vendor", "odm", "data", "apex")
APK_MAGIC = b"PK\x03\x04"


def _load_inventory_module():
    """Reuse the offline AXML parser from ota/blob_inventory.py when present."""
    path = ROOT / "ota" / "blob_inventory.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("hzos_ota_blob_inventory", path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # noqa: BLE001 - optional helper
        return None


_INV = _load_inventory_module()


def parse_apk(apk_path: Path) -> tuple[str | None, str]:
    """Return (package_name, parse_method)."""
    try:
        data = apk_path.read_bytes()
    except OSError as exc:
        return None, f"read-error:{exc.__class__.__name__}"
    if _INV is not None and hasattr(_INV, "parse_apk_bytes"):
        try:
            pkg, method = _INV.parse_apk_bytes(data)
            if pkg:
                return pkg, str(method or "axml")
        except Exception:  # noqa: BLE001
            pass
    # Minimal fallback: inspect zip entries only; package is taken from filename later.
    try:
        with zipfile.ZipFile(apk_path) as zf:
            names = zf.namelist()
        if "AndroidManifest.xml" not in names:
            return None, "zip-no-manifest"
        return None, "axml-unparsed"
    except (zipfile.BadZipFile, OSError):
        return None, "not-a-valid-apk"


def abis_from_zip(apk_path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(apk_path) as zf:
            libs = set()
            for name in zf.namelist():
                parts = name.split("/")
                if len(parts) >= 3 and parts[0] == "lib" and parts[-1].endswith(".so"):
                    libs.add(parts[1])
            return sorted(libs)
    except (zipfile.BadZipFile, OSError):
        return []


def partition_of(rel: str) -> str:
    first = PurePosixPath(rel).parts[0].lower() if PurePosixPath(rel).parts else ""
    return first if first in PARTITIONS else "unknown"


def classify(rel: str, package: str | None) -> dict:
    low = rel.lower()
    pkg = (package or "").lower()
    return {
        "partition": partition_of(rel),
        "privileged": "/priv-app/" in low or low.startswith("priv-app/") or "/priv-app/" in f"/{low}",
        "horizon": pkg.startswith(("com.oculus.", "com.meta."))
        or any(tag in low for tag in ("oculus", "horizon", "meta")),
        "is_apex_or_overlay": "/overlay/" in low or low.endswith(".apk") is False,
    }


def scan_root(root: Path, include: re.Pattern | None, exclude: re.Pattern | None) -> list[dict]:
    apps: list[dict] = []
    seen: set[str] = set()
    for apk in sorted(root.rglob("*.apk")):
        if not apk.is_file():
            continue
        rel = apk.relative_to(root).as_posix()
        if rel in seen:
            continue
        seen.add(rel)
        if include and not include.search(rel):
            continue
        if exclude and exclude.search(rel):
            continue
        pkg, method = parse_apk(apk)
        if pkg is None:
            stem = apk.stem
            # Typical stock layout: <Partition>/.../PackageName/PackageName.apk
            pkg = stem if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+", stem) else None
            if pkg:
                method = f"{method}+filename"
        try:
            st = apk.stat()
        except OSError:
            continue
        meta = classify(rel, pkg)
        entry = {
            "path": rel,
            "file_name": apk.name,
            "package": pkg,
            "package_parse": method,
            "size": st.st_size,
            "sha256": hashlib.sha256(apk.read_bytes()).hexdigest(),
            "abis": abis_from_zip(apk),
            **meta,
        }
        apps.append(entry)
    apps.sort(key=lambda a: ((a["package"] or "zzz"), a["path"]))
    return apps


def merge_inventory(apps: list[dict], inventory_path: Path) -> int:
    """Optionally enrich package names from ota/blob_inventory.py JSON output."""
    try:
        data = json.loads(inventory_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return 0
    entries = []
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, dict) and isinstance(value.get("apks"), list):
                entries.extend(value["apks"])
        if isinstance(data.get("apks"), list):
            entries.extend(data["apks"])
    elif isinstance(data, list):
        entries = data
    by_path = {}
    for item in entries:
        if isinstance(item, dict) and item.get("package"):
            p = str(item.get("path", "")).replace("\\", "/").lstrip("/")
            by_path[p] = item["package"]
            by_path[PurePosixPath(p).name] = item["package"]
    filled = 0
    for app in apps:
        if app.get("package"):
            continue
        pkg = by_path.get(app["path"]) or by_path.get(app["file_name"])
        if pkg:
            app["package"] = pkg
            app["package_parse"] = f"{app.get('package_parse')}+inventory"
            app.update(classify(app["path"], pkg))
            filled += 1
    if filled:
        apps.sort(key=lambda a: ((a["package"] or "zzz"), a["path"]))
    return filled


def stage_apps(root: Path, apps: list[dict], dest: Path) -> int:
    copied = 0
    for app in apps:
        src = root / app["path"]
        dst = dest / app["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    return copied


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Collect/stage apps from an extracted Quest 2 stock build (offline).")
    ap.add_argument("--root", type=Path, action="append", required=True,
                    help="extracted stock root directory (may be repeated; layout with system/, product/, ...)")
    ap.add_argument("--inventory", type=Path, help="optional ota/blob_inventory.py JSON to enrich package names")
    ap.add_argument("--include", help="regex on relative path to include")
    ap.add_argument("--exclude", help="regex on relative path to exclude (e.g. 'Overlay|Fonts')")
    ap.add_argument("--horizon-only", action="store_true", help="keep only entries classified as Horizon/Meta-related")
    ap.add_argument("--stage", action="store_true", help="copy selected APKs into --dest (ignored artifacts path)")
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    ap.add_argument("--manifest-out", type=Path, default=DEFAULT_MANIFEST,
                    help="write JSON manifest here (default: ignored artifacts/apps/)")
    ap.add_argument("--no-manifest", action="store_true")
    args = ap.parse_args(argv)

    include = re.compile(args.include) if args.include else None
    exclude = re.compile(args.exclude) if args.exclude else None

    all_apps: list[dict] = []
    for root in args.root:
        if not root.is_dir():
            print(f"collect_apps: error: root is not a directory: {root}", file=sys.stderr)
            return 2
        for app in scan_root(root, include, exclude):
            app["source_root"] = str(root)
            all_apps.append(app)

    if args.inventory:
        merge_inventory(all_apps, args.inventory)
    if args.horizon_only:
        all_apps = [a for a in all_apps if a.get("horizon")]

    apps_root = (ROOT / "artifacts").resolve()
    dest = args.dest.resolve()
    if args.stage and apps_root not in dest.parents and dest != apps_root:
        print(f"collect_apps: warning: --dest is outside the repo artifacts/ directory: {dest}", file=sys.stderr)

    copied = 0
    if args.stage:
        # If multiple roots were used, mirror by partition-qualified path from the first root only.
        by_root = {}
        for app in all_apps:
            by_root.setdefault(app["source_root"], []).append(app)
        if len(by_root) > 1:
            print("collect_apps: note: multiple roots given; staging uses relative paths from each root into the same dest")
        for root_str, items in by_root.items():
            copied += stage_apps(Path(root_str), items, dest)

    manifest = {
        "schema": "hzos.apps.collection.v1",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "disclaimer": "Local-only list of proprietary apps from the user's own device build; staged APKs are never committed or redistributed.",
        "roots": [str(r) for r in args.root],
        "staged": bool(args.stage),
        "stage_dest": str(dest) if args.stage else None,
        "counts": {
            "total": len(all_apps),
            "horizon": sum(1 for a in all_apps if a.get("horizon")),
            "privileged": sum(1 for a in all_apps if a.get("privileged")),
            "staged": copied,
        },
        "apps": all_apps,
    }
    if not args.no_manifest:
        out = args.manifest_out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Wrote manifest: {out}")

    print(f"Found {len(all_apps)} APK(s): {manifest['counts']['horizon']} Horizon/Meta-related, "
          f"{manifest['counts']['privileged']} privileged, {copied} staged.")
    for app in all_apps[:40]:
        tag = "H" if app.get("horizon") else " "
        print(f"  [{tag}] {app.get('package') or app['file_name']:<40s} {app['size']/1024/1024:7.1f} MiB  {app['path']}")
    if len(all_apps) > 40:
        print(f"  ... {len(all_apps) - 40} more (see manifest)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
