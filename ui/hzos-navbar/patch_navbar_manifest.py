#!/usr/bin/env python3
"""Patch the genuine v71 Navigator APK manifest for the Android 14 HZOS GSI.

The patch keeps all app code and resources intact. It makes Oculus native
libraries optional, requests the staged optional Oculus platform jar, and marks
SystemBarActivity resizable so Android freeform windows can use its existing
1794x82 layout defaults.
"""
from __future__ import annotations

import argparse
import pathlib
import struct
import sys
import zipfile

ANDROID_NS_URI = "http://schemas.android.com/apk/res/android"
ATTR_NAME = 0x01010003
ATTR_REQUIRED = 0x0101028E
ATTR_RESIZEABLE_ACTIVITY = 0x010104F6
NO_INDEX = 0xFFFFFFFF
TYPE_STRING = 0x03
TYPE_REFERENCE = 0x01
TYPE_INT_BOOLEAN = 0x12
ACTIVITY_NAME = "com.oculus.navigator.app.SystemBarActivity"
PLATFORM_LIBRARY = "com.oculus.os.platform"


def parse_string_pool(data: bytes, offset: int) -> tuple[list[str], int]:
    chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, offset)
    if chunk_type != 0x0001 or header_size < 28:
        raise ValueError("manifest has no supported string pool")
    string_count, style_count, flags, strings_start, _styles_start = struct.unpack_from(
        "<IIIII", data, offset + 8
    )
    if style_count != 0 or flags & 0x100:
        raise ValueError("expected a UTF-16 string pool without styles")
    offsets = struct.unpack_from(f"<{string_count}I", data, offset + header_size)
    strings: list[str] = []
    for string_offset in offsets:
        pos = offset + strings_start + string_offset
        length = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        strings.append(data[pos : pos + length * 2].decode("utf-16le"))
    return strings, chunk_size


def build_string_pool(strings: list[str]) -> bytes:
    blob = bytearray()
    offsets: list[int] = []
    for value in strings:
        offsets.append(len(blob))
        encoded = value.encode("utf-16le")
        blob += struct.pack("<H", len(encoded) // 2) + encoded + b"\x00\x00"
    while len(blob) % 4:
        blob += b"\x00"
    strings_start = 28 + len(strings) * 4
    chunk_size = strings_start + len(blob)
    return (
        struct.pack("<HHI", 0x0001, 28, chunk_size)
        + struct.pack("<IIIII", len(strings), 0, 0, strings_start, 0)
        + struct.pack(f"<{len(strings)}I", *offsets)
        + blob
    )


def ensure_string(strings: list[str], value: str) -> int:
    if value in strings:
        return strings.index(value)
    strings.append(value)
    return len(strings) - 1


def read_resource_map(data: bytes, pool_size: int) -> tuple[int, list[int], bytes]:
    offset = 8 + pool_size
    chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, offset)
    if chunk_type != 0x0180 or header_size != 8 or (chunk_size - header_size) % 4:
        raise ValueError("manifest has no supported resource map")
    ids = list(struct.unpack_from(f"<{(chunk_size - 8) // 4}I", data, offset + 8))
    return offset, ids, data[offset + chunk_size :]


def build_resource_map(ids: list[int]) -> bytes:
    size = 8 + 4 * len(ids)
    return struct.pack("<HHI", 0x0180, 8, size) + struct.pack(f"<{len(ids)}I", *ids)


def make_attr(namespace_index: int, name_index: int, raw_index: int, value_type: int, value: int) -> bytes:
    return struct.pack("<IIIHBBI", namespace_index, name_index, raw_index, 8, 0, value_type, value)


def replace_xml_chunks(strings: list[str], ids: list[int], nodes: bytes) -> bytes:
    pool = build_string_pool(strings)
    resource_map = build_resource_map(ids)
    total_size = 8 + len(pool) + len(resource_map) + len(nodes)
    return struct.pack("<HHI", 0x0003, 8, total_size) + pool + resource_map + nodes


def patch_native_libraries(data: bytes) -> tuple[bytes, int]:
    strings, pool_size = parse_string_pool(data, 8)
    resmap_offset, _ids, nodes = read_resource_map(data, pool_size)
    required_idx = strings.index("required")
    patched_nodes = bytearray(nodes)
    pos = 0
    changed = 0
    while pos < len(patched_nodes):
        chunk_type, _header_size, chunk_size = struct.unpack_from("<HHI", patched_nodes, pos)
        if chunk_size < 8 or pos + chunk_size > len(patched_nodes):
            raise ValueError("invalid XML node size")
        if chunk_type == 0x0102 and strings[struct.unpack_from("<I", patched_nodes, pos + 20)[0]] == "uses-native-library":
            attr_start, attr_size, attr_count = struct.unpack_from("<HHH", patched_nodes, pos + 24)
            if attr_size != 20:
                raise ValueError(f"unsupported attribute record size: {attr_size}")
            attr_base = pos + 16 + attr_start
            for index in range(attr_count):
                attr_offset = attr_base + index * attr_size
                attr_name_idx = struct.unpack_from("<I", patched_nodes, attr_offset + 4)[0]
                if attr_name_idx != required_idx:
                    continue
                value_type = patched_nodes[attr_offset + 15]
                if value_type != TYPE_INT_BOOLEAN:
                    raise ValueError("uses-native-library required attribute is not boolean")
                value = struct.unpack_from("<I", patched_nodes, attr_offset + 16)[0]
                if value != 0:
                    struct.pack_into("<I", patched_nodes, attr_offset + 16, 0)
                    changed += 1
        pos += chunk_size
    return data[: len(data) - len(nodes)] + bytes(patched_nodes), changed


def patch_optional_platform_library(data: bytes) -> bytes:
    strings, pool_size = parse_string_pool(data, 8)
    resmap_offset, ids, nodes = read_resource_map(data, pool_size)
    name_idx = strings.index("name")
    required_idx = strings.index("required")
    if len(ids) <= max(name_idx, required_idx) or ids[name_idx] != ATTR_NAME or ids[required_idx] != ATTR_REQUIRED:
        raise ValueError("unexpected resource ids for Android name/required attributes")
    namespace_idx = ensure_string(strings, ANDROID_NS_URI)
    uses_idx = ensure_string(strings, "uses-library")
    platform_idx = ensure_string(strings, PLATFORM_LIBRARY)
    false_idx = ensure_string(strings, "false")
    if len(ids) < len(strings):
        ids.extend([0] * (len(strings) - len(ids)))

    pos = 0
    insert_at: int | None = None
    app_line = 0
    while pos < len(nodes):
        chunk_type, _header_size, chunk_size = struct.unpack_from("<HHI", nodes, pos)
        if chunk_size < 8 or pos + chunk_size > len(nodes):
            raise ValueError("invalid XML node size")
        if chunk_type == 0x0102:
            element_idx = struct.unpack_from("<I", nodes, pos + 20)[0]
            if strings[element_idx] == "application":
                insert_at = pos + chunk_size
                app_line = struct.unpack_from("<I", nodes, pos + 8)[0]
                break
        pos += chunk_size
    if insert_at is None:
        raise ValueError("no <application> element")

    body = struct.pack("<IIHHHHHH", NO_INDEX, uses_idx, 20, 20, 2, 0, 0, 0)
    body += make_attr(namespace_idx, name_idx, platform_idx, TYPE_STRING, platform_idx)
    body += make_attr(namespace_idx, required_idx, false_idx, TYPE_INT_BOOLEAN, 0)
    start = struct.pack("<HHIII", 0x0102, 16, 16 + len(body), app_line, NO_INDEX) + body
    end = struct.pack("<HHIIIII", 0x0103, 16, 24, app_line, NO_INDEX, NO_INDEX, uses_idx)
    new_nodes = nodes[:insert_at] + start + end + nodes[insert_at:]
    return replace_xml_chunks(strings, ids, new_nodes)


def patch_resizable_activity(data: bytes) -> bytes:
    if len(data) < 8 or struct.unpack_from("<HHI", data, 0) != (0x0003, 8, len(data)):
        raise ValueError("unexpected binary XML header")
    strings, pool_size = parse_string_pool(data, 8)
    resmap_offset, ids, nodes = read_resource_map(data, pool_size)
    namespace_idx = ensure_string(strings, ANDROID_NS_URI)
    attr_name_idx = ensure_string(strings, "resizeableActivity")
    if len(ids) < len(strings):
        ids.extend([0] * (len(strings) - len(ids)))
    old_resource = ids[attr_name_idx]
    if old_resource not in (0, ATTR_RESIZEABLE_ACTIVITY):
        raise ValueError(f"unexpected resource id for resizeableActivity: {old_resource:#x}")
    ids[attr_name_idx] = ATTR_RESIZEABLE_ACTIVITY

    result = bytearray()
    pos = 0
    patched = False
    while pos < len(nodes):
        chunk_type, _header_size, chunk_size = struct.unpack_from("<HHI", nodes, pos)
        if chunk_size < 8 or pos + chunk_size > len(nodes):
            raise ValueError("invalid XML node size")
        chunk = bytearray(nodes[pos : pos + chunk_size])
        if chunk_type == 0x0102 and strings[struct.unpack_from("<I", chunk, 20)[0]] == "activity":
            attr_start, attr_size, attr_count = struct.unpack_from("<HHH", chunk, 24)
            if attr_size != 20:
                raise ValueError(f"unsupported attribute record size: {attr_size}")
            attr_base = 16 + attr_start
            activity_name: str | None = None
            resizeable_offset: int | None = None
            for index in range(attr_count):
                attr_offset = attr_base + index * attr_size
                attr_ns, attr_name, raw_value = struct.unpack_from("<III", chunk, attr_offset)
                value_type = chunk[attr_offset + 15]
                value_data = struct.unpack_from("<I", chunk, attr_offset + 16)[0]
                if attr_ns == namespace_idx and strings[attr_name] == "name":
                    string_index = raw_value if raw_value != NO_INDEX else value_data
                    if value_type == TYPE_STRING and string_index != NO_INDEX:
                        activity_name = strings[string_index]
                if attr_ns == namespace_idx and strings[attr_name] == "resizeableActivity":
                    resizeable_offset = attr_offset
            if activity_name == ACTIVITY_NAME:
                if patched:
                    raise ValueError("duplicate SystemBarActivity declaration")
                if resizeable_offset is None:
                    resizeable_offset = attr_base + attr_count * attr_size
                    chunk[resizeable_offset:resizeable_offset] = make_attr(
                        namespace_idx, attr_name_idx, NO_INDEX, TYPE_INT_BOOLEAN, 1
                    )
                    struct.pack_into("<H", chunk, 28, attr_count + 1)
                    struct.pack_into("<I", chunk, 4, len(chunk))
                else:
                    struct.pack_into("<I", chunk, resizeable_offset + 8, NO_INDEX)
                    struct.pack_into("<HBBI", chunk, resizeable_offset + 12, 8, 0, TYPE_INT_BOOLEAN, 1)
                patched = True
        result += chunk
        pos += chunk_size
    if not patched:
        raise ValueError("SystemBarActivity was not found in manifest")
    return replace_xml_chunks(strings, ids, bytes(result))


def patch_manifest(data: bytes) -> bytes:
    data, changed = patch_native_libraries(data)
    if changed != 4:
        raise ValueError(f"expected 4 v71 optional native-library changes, found {changed}")
    data = patch_optional_platform_library(data)
    return patch_resizable_activity(data)


def patch_apk(source: pathlib.Path, output: pathlib.Path) -> int:
    with zipfile.ZipFile(source) as archive:
        manifest = patch_manifest(archive.read("AndroidManifest.xml"))
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(output, "w", allowZip64=True) as dst:
        for info in src.infolist():
            upper = info.filename.upper()
            if upper == "META-INF/MANIFEST.MF" or (
                upper.startswith("META-INF/") and upper.endswith((".SF", ".RSA", ".DSA", ".EC"))
            ):
                continue
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.external_attr = info.external_attr
            new_info.create_system = info.create_system
            new_info.compress_type = zipfile.ZIP_DEFLATED if info.filename == "AndroidManifest.xml" else info.compress_type
            if info.filename == "AndroidManifest.xml":
                dst.writestr(new_info, manifest)
            else:
                with src.open(info) as inp, dst.open(new_info, "w") as out:
                    while True:
                        block = inp.read(1024 * 1024)
                        if not block:
                            break
                        out.write(block)
            count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    args = parser.parse_args(argv)
    count = patch_apk(args.input, args.output)
    print(f"patched manifest; wrote {args.output} ({count} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())