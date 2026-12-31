#!/usr/bin/env python3
"""Inventory extracted Android roots or raw partition images using stdlib fallbacks."""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

BUILD_PROP_RE = re.compile(rb"(?m)^\s*(ro\.[A-Za-z0-9_.-]+)\s*=\s*([^\x00\r\n]{0,2048})")
APK_EXTS = {".apk"}
UI_EXTS = {".png", ".webp", ".jpg", ".jpeg", ".ktx", ".ttf", ".otf", ".glb", ".gltf", ".fbx", ".unity3d", ".pak", ".zip"}
UI_WORDS = ("vrshell", "horizon", "navigator", "theater", "home", "launcher", "guardian", "environment", "systemui", "shell", "boundary", "bootanimation")
VENDOR_WORDS = ("/vendor/", "/odm/", "vendor/", "odm/", "oculus", "meta", "horizon", "tracking", "sensors", "camera", "parfait")
MAX_RAW_ZIP_ENTRIES = 512
MAX_RAW_APKS = 10000


class InventoryError(RuntimeError):
    pass


def decode_manifest_package(data: bytes) -> tuple[str | None, str | None]:
    """Read package= from text XML or Android binary XML string-pool records."""
    if data.lstrip().startswith(b"<"):
        try:
            root = ET.fromstring(data)
            package = root.attrib.get("package")
            return (package, "text-xml") if package else (None, None)
        except ET.ParseError:
            pass
    if len(data) < 8:
        return None, None
    try:
        root_type, root_header_size, root_size = struct.unpack_from("<HHI", data, 0)
        if root_type != 0x0003 or root_size > len(data):
            return None, None
        pos = root_header_size
        strings: list[str] = []
        while pos + 8 <= root_size:
            chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, pos)
            if chunk_size < header_size or pos + chunk_size > root_size:
                return None, None
            if chunk_type == 0x0001:
                if chunk_size < 28:
                    return None, None
                string_count, style_count, flags, strings_start, _styles_start = struct.unpack_from("<IIIII", data, pos + 8)
                offsets_pos = pos + header_size
                is_utf8 = bool(flags & 0x100)
                if string_count > 200000 or offsets_pos + string_count * 4 > pos + chunk_size:
                    return None, None
                offsets = struct.unpack_from("<" + "I" * string_count, data, offsets_pos) if string_count else ()
                strings = []
                for offset in offsets:
                    cursor = pos + strings_start + offset
                    if cursor >= pos + chunk_size:
                        strings.append("")
                        continue
                    if is_utf8:
                        # UTF-8 pools have UTF-16 and byte lengths before data.
                        _, cursor = _read_axml_length8(data, cursor)
                        byte_len, cursor = _read_axml_length8(data, cursor)
                        raw = data[cursor:cursor + byte_len]
                        strings.append(raw.decode("utf-8", "replace"))
                    else:
                        char_len, cursor = _read_axml_length16(data, cursor)
                        raw = data[cursor:cursor + char_len * 2]
                        strings.append(raw.decode("utf-16le", "replace"))
            elif chunk_type == 0x0102 and strings:
                # ResXMLTree_node (16 bytes) followed by attrExt (20 bytes).
                if header_size < 16 or chunk_size < 36:
                    pos += chunk_size
                    continue
                name_index = struct.unpack_from("<I", data, pos + 20)[0]
                if name_index >= len(strings) or strings[name_index] != "manifest":
                    pos += chunk_size
                    continue
                attr_start, attr_size, attr_count = struct.unpack_from("<HHH", data, pos + 24)
                attr_base = pos + 16 + attr_start
                if attr_size < 20 or attr_count > 1024 or attr_base + attr_count * attr_size > pos + chunk_size:
                    pos += chunk_size
                    continue
                for index in range(attr_count):
                    attr_pos = attr_base + index * attr_size
                    _ns, attr_name = struct.unpack_from("<II", data, attr_pos)
                    raw_value = struct.unpack_from("<I", data, attr_pos + 8)[0]
                    value_type = data[attr_pos + 15]
                    value_data = struct.unpack_from("<I", data, attr_pos + 16)[0]
                    if attr_name < len(strings) and strings[attr_name] == "package":
                        value_index = raw_value if raw_value != 0xFFFFFFFF else value_data
                        if value_type == 0x03 and value_index < len(strings):
                            return strings[value_index], "binary-axml"
                return None, None
            pos += chunk_size
    except (IndexError, struct.error, UnicodeError, ValueError):
        return None, None
    return None, None


def _read_axml_length8(data: bytes, pos: int) -> tuple[int, int]:
    first = data[pos]
    pos += 1
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[pos], pos + 1
    return first, pos


def _read_axml_length16(data: bytes, pos: int) -> tuple[int, int]:
    first = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    if first & 0x8000:
        second = struct.unpack_from("<H", data, pos)[0]
        return ((first & 0x7FFF) << 16) | second, pos + 2
    return first, pos


def parse_apk_bytes(data: bytes) -> tuple[str | None, str | None]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as apk:
            manifest = apk.read("AndroidManifest.xml")
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError):
        return None, None
    return decode_manifest_package(manifest)


def read_build_props(data: bytes) -> dict[str, str]:
    values = {}
    for match in BUILD_PROP_RE.finditer(data):
        key = match.group(1).decode("ascii", "replace")
        value = match.group(2).decode("utf-8", "replace").strip()
        values[key] = value
    return dict(sorted(values.items()))


def classify_path(path: str) -> tuple[bool, bool]:
    normalized = "/" + path.replace("\\", "/").lstrip("/").lower()
    basename = PurePosixPath(normalized).name
    is_ui = PurePosixPath(basename).suffix.lower() in UI_EXTS or any(word in normalized for word in UI_WORDS)
    is_vendor = any(word in normalized for word in VENDOR_WORDS) or basename.endswith((".so", ".ko"))
    return is_ui, is_vendor


def parse_7z_listing(text: str, image_path: Path) -> list[dict]:
    records = []
    for block in re.split(r"\r?\n\s*\r?\n", text):
        fields = {}
        for line in block.splitlines():
            if " = " in line:
                key, value = line.split(" = ", 1)
                fields[key.strip()] = value.strip()
        path = fields.get("Path")
        if not path:
            continue
        try:
            if Path(path).resolve() == image_path.resolve():
                continue
        except OSError:
            pass
        records.append({"path": path.replace("\\", "/"), "size": _int_or_none(fields.get("Size")), "folder": fields.get("Folder") == "+"})
    return records


def _int_or_none(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def run_7z_list(tool: str, image: Path) -> list[dict]:
    result = subprocess.run([tool, "l", "-slt", str(image)], capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        raise InventoryError(result.stderr.strip() or f"7z exited {result.returncode}")
    records = parse_7z_listing(result.stdout, image)
    if not records:
        raise InventoryError("7z returned no filesystem entries")
    return records


def read_7z_member(tool: str, image: Path, member: str, max_size: int = 64 * 1024 * 1024) -> bytes | None:
    result = subprocess.run([tool, "x", "-so", str(image), member], capture_output=True)
    if result.returncode != 0 or len(result.stdout) > max_size:
        return None
    return result.stdout


def read_debugfs_member(tool: str, image: Path, member: str, max_size: int = 64 * 1024 * 1024) -> bytes | None:
    if '"' in member:
        return None
    with tempfile.TemporaryDirectory(prefix="hzos-debugfs-") as temp_name:
        destination = Path(temp_name) / "member.bin"
        request = f'dump "{member}" "{destination.as_posix()}"'
        result = subprocess.run([tool, "-R", request, str(image)], capture_output=True, text=True, errors="replace")
        if result.returncode != 0 or not destination.is_file() or destination.stat().st_size > max_size:
            return None
        return destination.read_bytes()


def parse_debugfs_listing(text: str, parent: str) -> list[dict]:
    entries = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("/"):
            continue
        parts = line.split("/")
        # debugfs ls -p fields: inode/mode/uid/gid/size/name.
        if len(parts) < 7:
            continue
        inode, mode, size_text = parts[1], parts[2], parts[5]
        name = "/".join(parts[6:])
        if not name or name in (".", ".."):
            continue
        path = str(PurePosixPath(parent) / name)
        entries.append({"inode": inode, "mode": mode, "size": _int_or_none(size_text), "path": path, "directory": mode.startswith("04")})
    return entries


def debugfs_records(tool: str, image: Path, max_entries: int = 200000) -> list[dict]:
    records = []
    queue = ["/"]
    visited_dirs = set()
    while queue and len(records) < max_entries:
        directory = queue.pop(0)
        result = subprocess.run([tool, "-R", f"ls -p {directory}", str(image)], capture_output=True, text=True, errors="replace")
        if result.returncode != 0:
            continue
        for record in parse_debugfs_listing(result.stdout, directory):
            records.append(record)
            if record["directory"] and record["inode"] not in visited_dirs:
                visited_dirs.add(record["inode"])
                queue.append(record["path"])
    if not records:
        raise InventoryError("debugfs returned no directory entries")
    return records


def raw_scan_image(image: Path) -> dict:
    props: dict[str, str] = {}
    zip_hits = []
    offset = 0
    overlap = b""
    with image.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            data = overlap + chunk
            base = offset - len(overlap)
            for match in BUILD_PROP_RE.finditer(data):
                key = match.group(1).decode("ascii", "replace")
                value = match.group(2).decode("utf-8", "replace").strip()
                if value:
                    props[key] = value
            start = 0
            while len(zip_hits) < MAX_RAW_ZIP_ENTRIES:
                index = data.find(b"PK\x03\x04", start)
                if index < 0 or index + 30 > len(data):
                    break
                try:
                    flags, method = struct.unpack_from("<HH", data, index + 6)
                    compressed_size = struct.unpack_from("<I", data, index + 18)[0]
                    name_len, extra_len = struct.unpack_from("<HH", data, index + 26)
                    name_start = index + 30
                    name_end = name_start + name_len
                    if name_len and name_end <= len(data):
                        name = data[name_start:name_end].decode("utf-8", "replace")
                        if name.endswith(("AndroidManifest.xml", "resources.arsc")) or "/assets/" in name or name.startswith("assets/"):
                            zip_hits.append({"offset": base + index, "member": name, "compression_method": method, "compressed_size": compressed_size, "data_descriptor": bool(flags & 8)})
                    start = index + 4
                except struct.error:
                    start = index + 4
            offset += len(chunk)
            overlap = data[-65536:]
    return {"build_properties": dict(sorted(props.items())), "zip_entries": zip_hits}


def inventory_root(root: Path) -> dict:
    build_props = []
    apks = []
    ui_assets = []
    vendor = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        lower = rel.lower()
        is_ui, is_vendor = classify_path(rel)
        if PurePosixPath(lower).name == "build.prop":
            try:
                props = read_build_props(path.read_bytes())
            except OSError:
                props = {}
            build_props.append({"path": rel, "properties": props})
        if path.suffix.lower() == ".apk":
            package, method = None, None
            try:
                if path.stat().st_size <= 128 * 1024 * 1024:
                    package, method = parse_apk_bytes(path.read_bytes())
            except OSError:
                pass
            apks.append({"path": rel, "package": package, "package_parse": method})
        if is_ui:
            ui_assets.append(rel)
        if is_vendor:
            vendor.append(rel)
    return {"build_props": build_props, "apks": apks, "ui_assets": ui_assets, "vendor_candidates": vendor}


def inventory_image_directory(root: Path, tool_dir: Path | None, max_apk_size: int) -> dict | None:
    images = sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in (".img", ".raw", ".ext4")
    )
    if not images or any(path.is_file() and path.name.lower() == "build.prop" for path in root.rglob("*")):
        return None
    per_image = []
    aggregate = {"build_props": [], "apks": [], "ui_assets": [], "vendor_candidates": [], "warnings": []}
    raw_scans = {}
    for image in images:
        relative_image = image.relative_to(root).as_posix()
        result = inventory_image(image, tool_dir, max_apk_size)
        per_image.append({"image": relative_image, "filesystem_method": result["filesystem_method"]})
        for item in result["build_props"]:
            aggregate["build_props"].append({**item, "path": f"{relative_image}:{item['path']}"})
        for item in result["apks"]:
            aggregate["apks"].append({**item, "path": f"{relative_image}:{item['path']}"})
        aggregate["ui_assets"].extend(f"{relative_image}:{item}" for item in result["ui_assets"])
        aggregate["vendor_candidates"].extend(f"{relative_image}:{item}" for item in result["vendor_candidates"])
        aggregate["warnings"].extend(f"{relative_image}: {warning}" for warning in result["warnings"])
        raw_scans[relative_image] = result["raw_scan"]
    aggregate["ui_assets"] = sorted(set(aggregate["ui_assets"]))
    aggregate["vendor_candidates"] = sorted(set(aggregate["vendor_candidates"]))
    aggregate["partition_images"] = per_image
    aggregate["raw_scans"] = raw_scans
    aggregate["filesystem_method"] = "partition-images"
    return aggregate


def inventory_image(image: Path, tool_dir: Path | None, max_apk_size: int) -> dict:
    seven_zip = None
    debugfs = None
    if tool_dir:
        for candidate in ("7z.exe", "7z", "7zz.exe", "7zz"):
            path = tool_dir / candidate
            if path.is_file():
                seven_zip = str(path)
                break
        candidate = tool_dir / "debugfs.exe"
        if candidate.is_file():
            debugfs = str(candidate)
    seven_zip = seven_zip or shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")
    debugfs = debugfs or shutil.which("debugfs")
    records = []
    method = None
    warnings = []
    if seven_zip:
        try:
            records = run_7z_list(seven_zip, image)
            method = "7z"
        except InventoryError as exc:
            warnings.append(f"7z could not list image: {exc}")
    if not records and debugfs:
        try:
            records = debugfs_records(debugfs, image)
            method = "debugfs"
        except InventoryError as exc:
            warnings.append(f"debugfs could not list image: {exc}")
    path_records = []
    for record in records:
        rel = record["path"].lstrip("/")
        if rel:
            path_records.append({**record, "path": rel})
    build_props = []
    apks = []
    ui_assets = []
    vendor = []
    for record in path_records:
        rel = record["path"]
        base = PurePosixPath(rel).name
        is_ui, is_vendor = classify_path(rel)
        if base.lower() == "build.prop":
            data = (read_7z_member(seven_zip, image, record["path"], 2 * 1024 * 1024) if method == "7z" else read_debugfs_member(debugfs, image, record["path"], 2 * 1024 * 1024) if method == "debugfs" else None)
            properties = read_build_props(data) if data is not None else {}
            build_props.append({"path": rel, "properties": properties})
        if base.lower().endswith(".apk"):
            package, parse_method = None, None
            size = record.get("size")
            if size is None or size <= max_apk_size:
                data = (read_7z_member(seven_zip, image, record["path"], max_apk_size) if method == "7z" else read_debugfs_member(debugfs, image, record["path"], max_apk_size) if method == "debugfs" else None)
                if data is not None:
                    package, parse_method = parse_apk_bytes(data)
            apks.append({"path": rel, "package": package, "package_parse": parse_method})
        if is_ui:
            ui_assets.append(rel)
        if is_vendor:
            vendor.append(rel)
    raw = {"build_properties": {}, "zip_entries": []}
    if not records or not build_props:
        raw = raw_scan_image(image)
        if not build_props and raw["build_properties"]:
            build_props.append({"path": "<raw-string-scan>", "properties": raw["build_properties"]})
    if not records:
        method = "raw-scan"
        warnings.append("No filesystem lister was available; raw build.prop strings and ZIP local-file headers are heuristic only.")
    return {
        "filesystem_method": method,
        "build_props": build_props,
        "apks": apks,
        "ui_assets": sorted(set(ui_assets)),
        "vendor_candidates": sorted(set(vendor)),
        "raw_scan": raw,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="extracted root directory or partition image (.img/.raw)")
    parser.add_argument("-o", "--output", type=Path, help="write JSON here (default: stdout)")
    parser.add_argument("--tool-dir", type=Path, help="directory to search for 7z/debugfs")
    parser.add_argument("--max-apk-size", type=int, default=64 * 1024 * 1024, help="maximum APK size to parse (default: 64 MiB)")
    args = parser.parse_args(argv)
    try:
        input_path = args.input.expanduser().resolve()
        if not input_path.exists():
            raise InventoryError(f"input does not exist: {input_path}")
        if args.max_apk_size < 1024:
            raise InventoryError("--max-apk-size must be at least 1024 bytes")
        if input_path.is_dir():
            result = inventory_image_directory(input_path, args.tool_dir, args.max_apk_size)
            if result is None:
                result = inventory_root(input_path)
                result["filesystem_method"] = "directory-walk"
                result["warnings"] = []
            result["inputs"] = [str(input_path)]
        else:
            result = inventory_image(input_path, args.tool_dir, args.max_apk_size)
            result["inputs"] = [str(input_path)]
        serialized = json.dumps(result, indent=2, sort_keys=True) + "\n"
        if args.output:
            output = args.output.expanduser().resolve()
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(serialized, encoding="utf-8")
            print(f"Wrote inventory: {output}")
        else:
            sys.stdout.write(serialized)
        return 0
    except (InventoryError, OSError) as exc:
        print(f"blob_inventory: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())