#!/usr/bin/env python3
"""Compare permissions and shared-library declarations in staged APK manifests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
import sys
import zipfile

NO_INDEX = 0xFFFFFFFF
RES_STRING_POOL_TYPE = 0x0001
RES_XML_TYPE = 0x0003
RES_XML_START_ELEMENT_TYPE = 0x0102
TYPE_STRING = 0x03
TYPE_INT_BOOLEAN = 0x12


class AxmlError(ValueError):
    pass


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _length8(data: bytes, offset: int) -> tuple[int, int]:
    first = data[offset]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[offset + 1], offset + 2
    return first, offset + 1


def _length16(data: bytes, offset: int) -> tuple[int, int]:
    first = _u16(data, offset)
    if first & 0x8000:
        return ((first & 0x7FFF) << 16) | _u16(data, offset + 2), offset + 4
    return first, offset + 2


def _string_pool(data: bytes, offset: int, chunk_size: int) -> list[str]:
    string_count = _u32(data, offset + 8)
    flags = _u32(data, offset + 16)
    strings_start = _u32(data, offset + 20)
    utf8 = bool(flags & 0x100)
    offsets_start = offset + 28
    strings: list[str] = []
    for index in range(string_count):
        string_offset = _u32(data, offsets_start + index * 4)
        cursor = offset + strings_start + string_offset
        if utf8:
            _, cursor = _length8(data, cursor)  # UTF-16 code-unit length
            byte_count, cursor = _length8(data, cursor)
            strings.append(data[cursor:cursor + byte_count].decode("utf-8", errors="replace"))
        else:
            char_count, cursor = _length16(data, cursor)
            strings.append(data[cursor:cursor + char_count * 2].decode("utf-16le", errors="replace"))
    if offset + chunk_size > len(data):
        raise AxmlError("truncated Android string pool")
    return strings


def _resolve_string(strings: list[str], index: int) -> str | None:
    return None if index == NO_INDEX else strings[index] if index < len(strings) else None


def parse_binary_manifest(data: bytes) -> dict:
    if len(data) < 8:
        raise AxmlError("manifest is too short")
    root_type, root_header, root_size = struct.unpack_from("<HHI", data, 0)
    if root_type != RES_XML_TYPE or root_header < 8 or root_size > len(data):
        raise AxmlError("not a valid binary Android XML document")

    strings: list[str] = []
    elements: list[tuple[str, dict[str, object]]] = []
    offset = root_header
    while offset + 8 <= min(root_size, len(data)):
        chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, offset)
        if header_size < 8 or chunk_size < header_size or offset + chunk_size > len(data):
            raise AxmlError(f"invalid chunk at offset {offset}")
        if chunk_type == RES_STRING_POOL_TYPE:
            strings = _string_pool(data, offset, chunk_size)
        elif chunk_type == RES_XML_START_ELEMENT_TYPE:
            if not strings or header_size < 16 or chunk_size < header_size + 20:
                raise AxmlError("start-element appeared before a usable string pool")
            ext = offset + header_size
            name = _resolve_string(strings, _u32(data, ext + 4))
            attr_start = _u16(data, ext + 8)
            attr_size = _u16(data, ext + 10)
            attr_count = _u16(data, ext + 12)
            if not name or attr_size < 20:
                raise AxmlError("invalid element or attribute header")
            attrs: dict[str, object] = {}
            first_attr = ext + attr_start
            for index in range(attr_count):
                attr = first_attr + index * attr_size
                attr_name = _resolve_string(strings, _u32(data, attr + 4))
                raw_index = _u32(data, attr + 8)
                value_type = data[attr + 15]
                value_data = _u32(data, attr + 16)
                raw = _resolve_string(strings, raw_index)
                if raw is not None:
                    value: object = raw
                elif value_type == TYPE_STRING:
                    value = _resolve_string(strings, value_data)
                elif value_type == TYPE_INT_BOOLEAN:
                    value = bool(value_data)
                else:
                    value = value_data
                if attr_name:
                    attrs[attr_name] = value
            elements.append((name, attrs))
        offset += chunk_size

    if not elements or elements[0][0] != "manifest":
        raise AxmlError("AndroidManifest.xml has no manifest root element")

    result = {
        "package": elements[0][1].get("package"),
        "permissions": set(),
        "uses_libraries": set(),
        "uses_native_libraries": set(),
    }
    for tag, attrs in elements:
        if tag.startswith("uses-permission"):
            value = attrs.get("name")
            if isinstance(value, str):
                result["permissions"].add(value)
        elif tag == "uses-library":
            name = attrs.get("name")
            if isinstance(name, str):
                required = attrs.get("required", True)
                result["uses_libraries"].add((name, bool(required)))
        elif tag == "uses-native-library":
            name = attrs.get("name")
            if isinstance(name, str):
                required = attrs.get("required", True)
                result["uses_native_libraries"].add((name, bool(required)))
    return result


def inspect_manifest(path: Path) -> tuple[dict[str, dict], list[str]]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    packages: dict[str, dict] = {}
    errors: list[str] = []
    for record in manifest.get("files", []):
        if record.get("category") not in {"apk", "overlay_apk"} or not record.get("package"):
            continue
        staged_apk = path.parent / record["staged_path"]
        try:
            with zipfile.ZipFile(staged_apk) as archive:
                parsed = parse_binary_manifest(archive.read("AndroidManifest.xml"))
            package = record["package"]
            prior = packages.get(package)
            if prior:
                prior["permissions"].update(parsed["permissions"])
                prior["uses_libraries"].update(parsed["uses_libraries"])
                prior["uses_native_libraries"].update(parsed["uses_native_libraries"])
                prior["paths"].append(record["source_path"])
            else:
                parsed["paths"] = [record["source_path"]]
                packages[package] = parsed
        except (OSError, KeyError, zipfile.BadZipFile, AxmlError) as exc:
            errors.append(f"{record.get('source_path', staged_apk)}: {exc}")
    return packages, errors


def _format_libraries(values: set[tuple[str, bool]]) -> str:
    return ", ".join(f"{name}{'' if required else ' (optional)'}" for name, required in sorted(values)) or "(none)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="for example the v71 manifest")
    parser.add_argument("comparison", type=Path, help="for example the current-stock manifest")
    parser.add_argument("--details", action="store_true", help="print each changed permission name")
    args = parser.parse_args(argv)
    try:
        baseline, baseline_errors = inspect_manifest(args.baseline.resolve())
        comparison, comparison_errors = inspect_manifest(args.comparison.resolve())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"inspect_apk_dependencies: error: {exc}", file=sys.stderr)
        return 2

    print(f"Decoded APK manifests: {len(baseline)} baseline, {len(comparison)} comparison")
    print(f"Decode errors: {len(baseline_errors)} baseline, {len(comparison_errors)} comparison")
    common = sorted(baseline.keys() & comparison.keys())
    permission_changes = 0
    java_library_changes = 0
    native_library_changes = 0
    for package in common:
        old, new = baseline[package], comparison[package]
        added_permissions = new["permissions"] - old["permissions"]
        removed_permissions = old["permissions"] - new["permissions"]
        added_libraries = new["uses_libraries"] - old["uses_libraries"]
        removed_libraries = old["uses_libraries"] - new["uses_libraries"]
        added_native = new["uses_native_libraries"] - old["uses_native_libraries"]
        removed_native = old["uses_native_libraries"] - new["uses_native_libraries"]
        if added_permissions or removed_permissions:
            permission_changes += 1
            print(f"PERMISSIONS {package}: +{len(added_permissions)} -{len(removed_permissions)}")
            if args.details:
                print(f"  added: {sorted(added_permissions)}")
                print(f"  removed: {sorted(removed_permissions)}")
        if added_libraries or removed_libraries:
            java_library_changes += 1
            print(f"USES-LIBRARY {package}: +{_format_libraries(added_libraries)} -{_format_libraries(removed_libraries)}")
        if added_native or removed_native:
            native_library_changes += 1
            print(f"USES-NATIVE-LIBRARY {package}: +{_format_libraries(added_native)} -{_format_libraries(removed_native)}")
    print(f"Common packages with permission changes: {permission_changes}")
    print(f"Common packages with uses-library changes: {java_library_changes}")
    print(f"Common packages with uses-native-library changes: {native_library_changes}")

    for package in sorted(comparison.keys() - baseline.keys()):
        item = comparison[package]
        print(f"NEW {package}: paths={item['paths']}, permissions={len(item['permissions'])}, "
              f"uses-library={_format_libraries(item['uses_libraries'])}, "
              f"uses-native-library={_format_libraries(item['uses_native_libraries'])}")
    if baseline_errors or comparison_errors:
        for error in baseline_errors + comparison_errors:
            print(f"UNPARSED {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
