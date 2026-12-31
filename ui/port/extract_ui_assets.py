#!/usr/bin/env python3
"""Stage selected local UI assets and emit a component routing report.

This utility never copies APKs or native binaries. It stages only selected static assets into the
repository's ignored artifacts/ directory. Audio is omitted unless --include-audio is supplied.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from typing import Any


REPO = pathlib.Path(__file__).resolve().parents[2]
MAP_FILE = pathlib.Path(__file__).resolve().parent / "component-map.json"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
import ui_inventory  # noqa: E402


STATIC_KINDS = {"bootanimation", "font", "image"}


def safe_relative(value: str) -> pathlib.PurePosixPath:
    path = pathlib.PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or any(part in {"..", ""} for part in path.parts):
        raise ValueError(f"unsafe inventory path: {value}")
    return path


def match_component(item: dict[str, Any], component_map: dict[str, Any]) -> dict[str, Any] | None:
    package = item.get("package")
    target_package = item.get("target_package")
    for component in component_map["components"]:
        if package == component.get("package") or target_package == component.get("package"):
            return component
    return None


def summarize_routes(items: list[dict[str, Any]], component_map: dict[str, Any]) -> list[dict[str, Any]]:
    decisions = []
    for item in items:
        if item.get("kind") not in {"apk", "overlay"}:
            continue
        component = match_component(item, component_map)
        if item.get("kind") == "overlay":
            route = "overlay"
            explanation = "Resource overlay candidate; verify target resources and platform signature before use."
        elif component:
            route = component["route"]
            explanation = component["reason"]
        else:
            route = "review"
            explanation = "Unmapped UI package; review manually before selecting an implementation route."
        decisions.append({
            "path": item["path"],
            "package": item.get("package"),
            "target_package": item.get("target_package"),
            "route": route,
            "component_id": component.get("id") if component else None,
            "implementation": component.get("implementation") if component else None,
            "reason": explanation,
            "manifest_parse": item.get("manifest_parse"),
        })
    return decisions


def image_member_to_file(image: pathlib.Path, member: str, destination: pathlib.Path) -> None:
    debugfs = shutil.which("debugfs") or shutil.which("debugfs.exe")
    if not debugfs:
        raise RuntimeError("debugfs is required to stage an asset from a partition image")
    image_for_debugfs = image
    with tempfile.TemporaryDirectory(prefix="hzos-ui-stage-") as temp_name:
        scratch = pathlib.Path(temp_name)
        with image.open("rb") as stream:
            sparse = stream.read(4) == bytes.fromhex("3aff26ed")
        if sparse:
            simg2img = shutil.which("simg2img") or shutil.which("simg2img.exe")
            if not simg2img:
                raise RuntimeError("simg2img is required to stage from an Android sparse partition image")
            raw = scratch / "partition.raw.img"
            subprocess.run([simg2img, str(image), str(raw)], check=True, timeout=240)
            image_for_debugfs = raw
        command = f'dump "{member}" "{destination}"'
        result = subprocess.run([debugfs, "-R", command, str(image_for_debugfs)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", timeout=120)
        if result.returncode != 0 or not destination.is_file():
            raise RuntimeError(f"debugfs could not extract {member}: {result.stdout[-500:]}")


def stage_asset(item: dict[str, Any], destination: pathlib.Path) -> None:
    source = pathlib.Path(item["source"])
    if item.get("image_member_path"):
        image_member_to_file(source, item["image_member_path"], destination)
        return
    relative = safe_relative(item["path"])
    source_file = (source / pathlib.Path(*relative.parts)) if source.is_dir() else source
    if not source_file.is_file():
        raise FileNotFoundError(source_file)
    shutil.copy2(source_file, destination)


def build_plan(inventory: dict[str, Any], component_map: dict[str, Any],
               target: str, output: pathlib.Path, include_audio: bool) -> dict[str, Any]:
    profile = next((profile for profile in component_map["targets"] if profile["id"] == target), None)
    if profile is None:
        raise ValueError(f"unknown target {target!r}; choose one of "
                         + ", ".join(profile["id"] for profile in component_map["targets"]))
    assets_dir = output / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    staged: list[dict[str, Any]] = []
    errors: list[str] = []
    allowed = set(STATIC_KINDS)
    if include_audio:
        allowed.add("audio")
    for index, item in enumerate(inventory.get("items", [])):
        if item.get("kind") not in allowed:
            continue
        try:
            relative = safe_relative(item["path"])
            destination = assets_dir / f"input-{index:03d}" / pathlib.Path(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            stage_asset(item, destination)
            staged.append({"kind": item["kind"], "source": item["path"],
                           "staged_path": str(destination.resolve()),
                           "size_bytes": destination.stat().st_size})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            errors.append(f"{item.get('path')}: {error}")
    plan = {
        "schema_version": 1,
        "target": profile,
        "inventory_inputs": inventory.get("inputs", []),
        "component_routes": summarize_routes(inventory.get("items", []), component_map),
        "staged_assets": staged,
        "audio_included": include_audio,
        "staging_errors": errors,
        "components": component_map["components"],
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "ui-port-plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n",
                                                encoding="utf-8")
    return plan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=pathlib.Path, dest="roots",
                        help="extracted OTA root, APK directory, or ext4 partition image; repeatable")
    parser.add_argument("--inventory", type=pathlib.Path,
                        help="reuse an existing ui_inventory JSON file instead of scanning --root")
    parser.add_argument("--target", help="target profile id (default: component-map default_target)")
    parser.add_argument("--output", type=pathlib.Path,
                        help="staging directory (default: artifacts/ui-port/<target>)")
    parser.add_argument("--include-audio", action="store_true",
                        help="stage UI sound files as local-only review inputs")
    args = parser.parse_args(argv)
    if bool(args.roots) == bool(args.inventory):
        parser.error("provide one or more --root values or one --inventory file")
    component_map = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    target = args.target or component_map["default_target"]
    output = (args.output or (REPO / "artifacts" / "ui-port" / target)).resolve()
    inventory = json.loads(args.inventory.read_text(encoding="utf-8")) if args.inventory else \
        ui_inventory.build_inventory(args.roots)
    plan = build_plan(inventory, component_map, target, output, args.include_audio)
    counts: dict[str, int] = {}
    for decision in plan["component_routes"]:
        route = decision["route"]
        counts[route] = counts.get(route, 0) + 1
    print(f"Target: {target}")
    for route in ("horizon_compat", "overlay", "reimplement_in_hzos_shell", "aosp_settings", "review"):
        if counts.get(route):
            print(f"  {route}: {counts[route]}")
    print(f"Staged {len(plan['staged_assets'])} asset(s) to {output / 'assets'}")
    print(f"Wrote component report: {output / 'ui-port-plan.json'}")
    if plan["staging_errors"]:
        for error in plan["staging_errors"]:
            print(f"warning: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
