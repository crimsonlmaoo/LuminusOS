#!/usr/bin/env python3
"""Inventory UI-related files in extracted Android OTA trees and partitions.

The scanner uses Python's standard library. Binary Android manifests are decoded with
apkanalyzer or aapt2 when those Android SDK tools are available. Ext4 partition images are
inspected through debugfs (and simg2img for sparse images); extracted OTA directory trees and
APK directories work without external tools.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from typing import Any


SCHEMA_VERSION = 1
ANDROID_NS = "http://schemas.android.com/apk/res/android"
APK_EXT = ".apk"
FONT_EXTS = {".ttf", ".otf", ".ttc"}
AUDIO_EXTS = {".ogg", ".wav", ".mp3", ".flac", ".m4a", ".aac", ".opus"}
IMAGE_EXTS = {".png", ".webp", ".jpg", ".jpeg"}
IMAGE_DIRS = {"wallpaper", "wallpapers", "environment", "skybox", "backgrounds"}
UI_HINTS = {
    "vrshell", "vrguardian", "vrlockscreen", "metacam", "horizon", "systemui",
    "launcher", "settings", "overlay", "framework-res", "bootanimation", "font",
    "wallpaper", "environment", "quicksettings", "home", "shell", "audio/ui",
}
PARTITION_DIRS = ("app", "priv-app", "overlay", "media", "fonts")


def _android_attr(element: ET.Element, name: str) -> str | None:
    return element.attrib.get(f"{{{ANDROID_NS}}}{name}") or element.attrib.get(f"android:{name}")


def _normalize_activity(name: str, package_name: str | None) -> str:
    if not package_name:
        return name
    if name.startswith("."):
        return package_name + name
    if "." not in name:
        return package_name + "." + name
    return name


def parse_manifest_xml(data: bytes | str) -> dict[str, Any]:
    """Parse a text AndroidManifest.xml and return stable inventory fields."""
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig", errors="replace")
    root = ET.fromstring(data)
    package_name = root.attrib.get("package")
    details: dict[str, Any] = {
        "package": package_name,
        "permissions": [],
        "activities": [],
        "target_package": None,
        "min_sdk": None,
        "target_sdk": None,
        "is_overlay": False,
        "manifest_parse": "xml",
    }
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in {"uses-permission", "uses-permission-sdk-23", "uses-permission-sdk-m"}:
            permission = _android_attr(node, "name")
            if permission:
                details["permissions"].append(permission)
        elif tag == "uses-sdk":
            details["min_sdk"] = _android_attr(node, "minSdkVersion")
            details["target_sdk"] = _android_attr(node, "targetSdkVersion")
        elif tag in {"activity", "activity-alias"}:
            activity_name = _android_attr(node, "name")
            if activity_name:
                details["activities"].append(activity_name)
        elif tag == "overlay":
            details["is_overlay"] = True
            details["target_package"] = _android_attr(node, "targetPackage")
    details["permissions"] = sorted(set(details["permissions"]))
    details["activities"] = sorted({_normalize_activity(name, package_name)
                                    for name in details["activities"]})
    return details


def _sdk_candidates() -> tuple[list[pathlib.Path], list[pathlib.Path]]:
    roots: list[pathlib.Path] = []
    for value in (os.environ.get("ANDROID_SDK_ROOT"), os.environ.get("ANDROID_HOME"),
                  str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk"))):
        if value:
            root = pathlib.Path(value)
            if root not in roots and root.exists():
                roots.append(root)
    aapt2: list[pathlib.Path] = []
    apkanalyzer: list[pathlib.Path] = []
    for root in roots:
        for tool_dir in sorted((root / "build-tools").glob("*"), reverse=True):
            for name in ("aapt2.exe", "aapt2"):
                candidate = tool_dir / name
                if candidate.is_file() and candidate not in aapt2:
                    aapt2.append(candidate)
        for candidate in sorted((root / "cmdline-tools").glob("*/bin/apkanalyzer*")):
            if candidate.is_file() and candidate not in apkanalyzer:
                apkanalyzer.append(candidate)
    return aapt2, apkanalyzer


def _tool_output(command: list[str], timeout: int = 40) -> str:
    if os.name == "nt" and command and command[0].lower().endswith((".bat", ".cmd")):
        command = ["cmd.exe", "/d", "/c", *command]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return result.stdout if result.returncode == 0 else ""


def _parse_aapt_badging(apk: pathlib.Path, aapt2: pathlib.Path) -> dict[str, Any]:
    output = _tool_output([str(aapt2), "dump", "badging", str(apk)])
    details: dict[str, Any] = {"package": None, "permissions": [], "activities": [],
                               "target_package": None, "min_sdk": None, "target_sdk": None,
                               "is_overlay": False, "manifest_parse": "aapt2"}
    match = re.search(r"^package: name='([^']+)'", output, re.MULTILINE)
    if match:
        details["package"] = match.group(1)
    for key, field in (("minSdkVersion", "min_sdk"), ("targetSdkVersion", "target_sdk")):
        match = re.search(rf"^{key}:'([^']+)'", output, re.MULTILINE)
        if match:
            details[field] = match.group(1)
    details["activities"] = sorted(set(re.findall(
        r"^launchable-activity:\s+name='([^']+)'", output, re.MULTILINE)))
    permission_output = _tool_output([str(aapt2), "dump", "permissions", str(apk)])
    details["permissions"] = sorted(set(re.findall(
        r"(?:uses-permission|uses-permission-sdk-\w*):\s*name='([^']+)'", permission_output)))
    xmltree = _tool_output([str(aapt2), "dump", "xmltree", "--file", "AndroidManifest.xml", str(apk)])
    target = re.search(r"(?:targetPackage|target-package)[^\n]*?=\"([^\"]+)\"", xmltree)
    if target:
        details["target_package"] = target.group(1)
        details["is_overlay"] = True
    activity_blocks = re.findall(r"E:\s+activity(?:-alias)?\b([^\n]*(?:\n(?!\s*E:).*)*)", xmltree)
    for block in activity_blocks:
        name = re.search(r"android:name(?:\([^)]*\))?=\"([^\"]+)\"", block)
        if name:
            details["activities"].append(name.group(1))
    details["activities"] = sorted({_normalize_activity(name, details.get("package"))
                                    for name in details["activities"]})
    if not details["package"]:
        details["manifest_parse"] = "unparsed"
    return details


def parse_apk_manifest(apk: pathlib.Path, aapt2: list[pathlib.Path] | None = None,
                       apkanalyzer: list[pathlib.Path] | None = None) -> dict[str, Any]:
    """Read a plain-text manifest directly or use installed SDK tools for binary XML."""
    try:
        with zipfile.ZipFile(apk) as archive:
            data = archive.read("AndroidManifest.xml")
        if data.lstrip().startswith(b"<"):
            return parse_manifest_xml(data)
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
        pass

    if aapt2 is None or apkanalyzer is None:
        aapt2, apkanalyzer = _sdk_candidates()
    for tool in apkanalyzer:
        output = _tool_output([str(tool), "manifest", "print", str(apk)])
        if output.lstrip().startswith("<"):
            try:
                details = parse_manifest_xml(output)
                details["manifest_parse"] = "apkanalyzer"
                return details
            except ET.ParseError:
                continue
    if aapt2:
        try:
            return _parse_aapt_badging(apk, aapt2[0])
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {"package": None, "permissions": [], "activities": [], "target_package": None,
            "min_sdk": None, "target_sdk": None, "is_overlay": False,
            "manifest_parse": "binary_unparsed"}


def _path_hints(path: str) -> bool:
    folded = path.replace("\\", "/").casefold()
    return any(hint in folded for hint in UI_HINTS)


def _asset_kind(path: str, details: dict[str, Any] | None = None) -> str | None:
    path_obj = pathlib.PurePosixPath(path.replace("\\", "/"))
    name = path_obj.name.casefold()
    suffix = path_obj.suffix.casefold()
    if suffix == APK_EXT:
        return "overlay" if (details or {}).get("is_overlay") or "overlay" in path_obj.parts else "apk"
    if "bootanimation" in name and suffix in {".zip", ".desc", ".txt"}:
        return "bootanimation"
    if suffix in FONT_EXTS and any(part.casefold() in {"font", "fonts"} for part in path_obj.parts):
        return "font"
    if suffix in AUDIO_EXTS and _path_hints(path):
        return "audio"
    if suffix in IMAGE_EXTS and any(hint in path.casefold() for hint in IMAGE_DIRS):
        return "image"
    if suffix == ".xml" and "overlay" in path.casefold():
        return "overlay_resource"
    return None


def _is_ui_apk(path: str, details: dict[str, Any]) -> bool:
    if details.get("is_overlay") or details.get("target_package"):
        return True
    if _path_hints(path):
        return True
    package = str(details.get("package") or "").casefold()
    return any(token in package for token in (
        "com.oculus.", "systemui", "launcher", "settings", "horizon", "vrguardian",
        "vrlockscreen", "metacam", "vrshell", "overlay"))


def _inventory_file(file_path: pathlib.Path, source: pathlib.Path, rel_path: str,
                    *, image_member: str | None = None) -> dict[str, Any] | None:
    details: dict[str, Any] | None = None
    if file_path.suffix.casefold() == APK_EXT:
        details = parse_apk_manifest(file_path)
    kind = _asset_kind(rel_path, details)
    if kind is None:
        return None
    if kind == "apk" and not _is_ui_apk(rel_path, details or {}):
        return None
    if kind == "overlay_resource" and not _path_hints(rel_path):
        return None
    result: dict[str, Any] = {
        "kind": kind,
        "path": rel_path.replace("\\", "/"),
        "source": str(source.resolve()),
        "size_bytes": file_path.stat().st_size,
    }
    if image_member:
        result["image_member_path"] = image_member
    if details is not None:
        result.update({key: details.get(key) for key in (
            "package", "permissions", "activities", "target_package", "min_sdk", "target_sdk",
            "is_overlay", "manifest_parse")})
    return result


def scan_root(root: pathlib.Path) -> list[dict[str, Any]]:
    """Scan an extracted OTA root, APK directory or a single APK."""
    root = root.resolve()
    items: list[dict[str, Any]] = []
    files: list[pathlib.Path]
    if root.is_file():
        files = [root]
        base = root.parent
    else:
        base = root
        files = []
        for current, dirs, names in os.walk(root):
            dirs[:] = [name for name in dirs if name.casefold() not in {".git", "__pycache__", "build"}]
            for name in names:
                files.append(pathlib.Path(current) / name)
    for file_path in files:
        rel_path = file_path.relative_to(base).as_posix()
        item = _inventory_file(file_path, base, rel_path)
        if item:
            items.append(item)
    return sorted(items, key=lambda item: (item["kind"], item["path"].casefold()))


def _materialize_ext4(image: pathlib.Path, scratch: pathlib.Path) -> tuple[pathlib.Path | None, str | None]:
    with image.open("rb") as stream:
        data = stream.read(4)
    if data == bytes.fromhex("3aff26ed"):
        simg2img = shutil.which("simg2img") or shutil.which("simg2img.exe")
        if not simg2img:
            return None, "Android sparse image found but simg2img is unavailable"
        raw = scratch / "partition.raw.img"
        try:
            subprocess.run([simg2img, str(image), str(raw)], check=True, capture_output=True, timeout=240)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            return None, f"simg2img failed: {error}"
        return raw, None
    return image, None


def scan_partition_image(image: pathlib.Path) -> tuple[list[dict[str, Any]], str, list[str]]:
    """Scan common UI directories from a raw/sparse ext4 partition image with debugfs."""
    image = image.resolve()
    debugfs = shutil.which("debugfs") or shutil.which("debugfs.exe")
    if not debugfs:
        return [], "opaque", ["debugfs is unavailable; extract this partition with the OTA workflow and scan its directory root"]
    partition = image.stem
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="hzos-ui-inventory-") as temp_name:
        scratch = pathlib.Path(temp_name)
        image_file, error = _materialize_ext4(image, scratch)
        if image_file is None:
            return [], "opaque", [error or "image could not be decoded"]
        for directory in PARTITION_DIRS:
            destination = scratch / "extracted" / directory
            destination.mkdir(parents=True, exist_ok=True)
            internal_root = "/" + directory
            command_text = f'rdump {internal_root} "{destination}"'
            try:
                result = subprocess.run([debugfs, "-R", command_text, str(image_file)],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace", timeout=120)
            except (OSError, subprocess.TimeoutExpired) as error:
                warnings.append(f"debugfs could not read /{directory}: {error}")
                continue
            if result.returncode != 0 or not any(destination.rglob("*")):
                continue
            for file_path in destination.rglob("*"):
                if not file_path.is_file():
                    continue
                relative = file_path.relative_to(destination).as_posix()
                image_member = internal_root + ("/" + relative if relative else "")
                display_path = f"{partition}/{directory}/{relative}"
                item = _inventory_file(file_path, image, display_path, image_member=image_member)
                if item:
                    items.append(item)
        if not items:
            return [], "opaque", warnings + [
                "no UI candidates were found in common ext4 UI directories; for super.img, unpack logical partitions first"]
    return sorted(items, key=lambda item: (item["kind"], item["path"].casefold())), "scanned", warnings


def build_inventory(inputs: list[pathlib.Path]) -> dict[str, Any]:
    inventory: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "items": [], "inputs": [], "warnings": []}
    for supplied in inputs:
        path = supplied.expanduser().resolve()
        record: dict[str, Any] = {"path": str(path)}
        if not path.exists():
            record["status"] = "missing"
            inventory["warnings"].append(f"input does not exist: {path}")
        elif path.is_file() and path.suffix.casefold() in {".img", ".ext4", ".raw"}:
            items, status, warnings = scan_partition_image(path)
            record["status"] = status
            record["item_count"] = len(items)
            inventory["items"].extend(items)
            inventory["warnings"].extend(f"{path}: {message}" for message in warnings)
        else:
            items = scan_root(path)
            record["status"] = "scanned"
            record["item_count"] = len(items)
            inventory["items"].extend(items)
        inventory["inputs"].append(record)
    inventory["items"].sort(key=lambda item: (item["kind"], item["path"].casefold()))
    return inventory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=pathlib.Path,
                        help="extracted OTA root, APK directory/file, or ext4 partition image(s)")
    parser.add_argument("-o", "--output", type=pathlib.Path,
                        help="write JSON here; by default JSON is printed to stdout")
    args = parser.parse_args(argv)
    inventory = build_inventory(args.inputs)
    rendered = json.dumps(inventory, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {args.output.resolve()} ({len(inventory['items'])} UI entries)")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
