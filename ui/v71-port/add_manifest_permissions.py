#!/usr/bin/env python3
"""Declare normal-protection permissions in an APK's binary AndroidManifest.xml.

The Oculus v71 framework defines several permissions (for example
``com.oculus.permission.READ_FOCUS_STATE``) that do not exist on the Android 14
HZOS GSI. VrShell already *requests* them with <uses-permission>, but with no
declaring package the platform never grants them and PreferencesManager /
focus checks throw SecurityException.

This tool inserts, just before <application> in <manifest>:

    <permission android:name="NAME" android:protectionLevel="normal" />

for each requested permission name. ``normal`` mirrors how the Oculus
permission would behave for a system-privileged shell; this is a compatibility
declaration for the local GSI, not a security bypass.

Usage:
    add_manifest_permissions.py INPUT.apk OUTPUT.apk PERMISSION [PERMISSION...]
    add_manifest_permissions.py INPUT.apk OUTPUT.apk --all-from  # list only

The output APK is unsigned; run zipalign -p -f 4 and apksigner sign afterwards.
"""
from __future__ import annotations

import argparse
import pathlib
import struct
import sys
import zipfile

ANDROID_NS = "http://schemas.android.com/apk/res/android"
ATTR_NAME_ID = 0x01010003
ATTR_PROTECTION_LEVEL_ID = 0x01010009
TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10
NORMAL_PROTECTION = 0


def parse_string_pool(data: bytes, offset: int):
    chunk_type, header_size, size = struct.unpack_from("<HHI", data, offset)
    if chunk_type != 0x0001:
        raise SystemExit("manifest has no string pool")
    count, style_count, flags, strings_start, _styles_start = struct.unpack_from("<IIIII", data, offset + 8)
    if style_count != 0 or flags & 0x100:
        raise SystemExit("unsupported string pool layout (expected UTF-16, no styles)")
    offsets = struct.unpack_from(f"<{count}I", data, offset + header_size)
    strings = []
    for string_off in offsets:
        pos = offset + strings_start + string_off
        length = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        strings.append(data[pos:pos + 2 * length].decode("utf-16le"))
    return strings, size


def build_string_pool(strings: list[str]) -> bytes:
    blob = bytearray()
    offsets = []
    for text in strings:
        offsets.append(len(blob))
        encoded = text.encode("utf-16le")
        if len(encoded) // 2 >= 0x8000:
            raise SystemExit("string too long for a UTF-16 string pool")
        blob += struct.pack("<H", len(encoded) // 2) + encoded + b"\x00\x00"
    while len(blob) % 4:
        blob += b"\x00"
    strings_start = 28 + len(strings) * 4
    pool = bytearray()
    pool += struct.pack("<HHI", 0x0001, 28, strings_start + len(blob))
    pool += struct.pack("<IIIII", len(strings), 0, 0, strings_start, 0)
    pool += struct.pack(f"<{len(strings)}I", *offsets)
    pool += blob
    return bytes(pool)


def make_attr(ns_idx: int, name_idx: int, raw_idx: int, dtype: int, data_val: int) -> bytes:
    return struct.pack("<IIIHBBI", ns_idx, name_idx, raw_idx, 8, 0, dtype, data_val)


def patch_manifest(data: bytes, permissions: list[str]) -> bytes:
    if permissions and len(set(permissions)) != len(permissions):
        raise SystemExit("duplicate permission names in request")
    if struct.unpack_from("<HHI", data, 0) != (0x0003, 8, len(data)):
        raise SystemExit("unexpected binary XML header")

    strings, pool_size = parse_string_pool(data, 8)
    resmap_off = 8 + pool_size
    map_type, map_header, map_size = struct.unpack_from("<HHI", data, resmap_off)
    if map_type != 0x0180 or map_header != 8:
        raise SystemExit("manifest has no resource map")
    resource_ids = struct.unpack_from(f"<{(map_size - map_header) // 4}I", data, resmap_off + map_header)
    name_idx = strings.index("name")
    protection_idx = strings.index("protectionLevel")
    ns_idx = strings.index(ANDROID_NS)
    if resource_ids[name_idx] != ATTR_NAME_ID or resource_ids[protection_idx] != ATTR_PROTECTION_LEVEL_ID:
        raise SystemExit("unexpected resource ids for name/protectionLevel")

    def intern(text: str) -> int:
        if text in strings:
            return strings.index(text)
        strings.append(text)
        return len(strings) - 1

    permission_elem_idx = intern("permission")
    chunks = bytearray()
    for permission in permissions:
        value_idx = intern(permission)
        body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, permission_elem_idx, 20, 20, 2, 0, 0, 0)
        body += make_attr(ns_idx, name_idx, value_idx, TYPE_STRING, value_idx)
        body += make_attr(ns_idx, protection_idx, 0xFFFFFFFF, TYPE_INT_DEC, NORMAL_PROTECTION)
        chunks += struct.pack("<HHIII", 0x0102, 16, 16 + len(body), 1, 0xFFFFFFFF) + body
        chunks += struct.pack("<HHIIIII", 0x0103, 16, 24, 1, 0xFFFFFFFF, 0xFFFFFFFF, permission_elem_idx)

    pool = build_string_pool(strings)
    nodes = bytearray(data[resmap_off + map_size:])
    insert_at = None
    pos = 0
    while pos < len(nodes):
        chunk_type, _hs, chunk_size = struct.unpack_from("<HHI", nodes, pos)
        if chunk_type == 0x0102:
            node_name = strings[struct.unpack_from("<I", nodes, pos + 20)[0]]
            if node_name == "application":
                insert_at = pos
                break
        pos += chunk_size
    if insert_at is None:
        raise SystemExit("no <application> element in manifest")
    new_nodes = bytes(nodes[:insert_at]) + bytes(chunks) + bytes(nodes[insert_at:])
    total_size = 8 + len(pool) + map_size + len(new_nodes)
    return struct.pack("<HHI", 0x0003, 8, total_size) + pool + data[resmap_off:resmap_off + map_size] + new_nodes


def rewrite_apk(src_path: pathlib.Path, dst_path: pathlib.Path, manifest: bytes) -> int:
    def is_signature(name: str) -> bool:
        upper = name.upper()
        return upper == "META-INF/MANIFEST.MF" or (
            upper.startswith("META-INF/") and upper.endswith((".SF", ".RSA", ".DSA", ".EC"))
        )

    count = 0
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src_path) as src, zipfile.ZipFile(dst_path, "w", allowZip64=True) as dst:
        for info in src.infolist():
            if is_signature(info.filename):
                continue
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.external_attr = info.external_attr
            new_info.create_system = info.create_system
            new_info.compress_type = (
                zipfile.ZIP_DEFLATED if info.filename == "AndroidManifest.xml" else info.compress_type
            )
            if info.filename == "AndroidManifest.xml":
                dst.writestr(new_info, manifest)
            else:
                with src.open(info) as fi, dst.open(new_info, "w") as fo:
                    while True:
                        chunk = fi.read(1024 * 1024)
                        if not chunk:
                            break
                        fo.write(chunk)
            count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument("permissions", nargs="+", help="permission names to declare with protectionLevel=normal")
    args = parser.parse_args(argv)
    with zipfile.ZipFile(args.input) as archive:
        manifest = patch_manifest(archive.read("AndroidManifest.xml"), args.permissions)
    count = rewrite_apk(args.input, args.output, manifest)
    print(f"declared {len(args.permissions)} normal permissions; wrote {args.output} "
          f"({args.output.stat().st_size} bytes, {count} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
