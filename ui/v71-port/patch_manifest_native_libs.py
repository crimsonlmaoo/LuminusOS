#!/usr/bin/env python3
"""Set android:required="false" on every <uses-native-library> in a binary manifest.

Oculus panel/environment APKs declare `uses-native-library` entries for Oculus
native libraries (libossdk.oculus.so, libripcclient.oculus.so, ...) with
required="true". On the HZOS GSI those libraries are not public
(public.libraries.txt), so PackageManager refuses to install the APK. Flipping
the boolean typed value in place keeps the manifest byte-for-byte identical in
layout (no string-pool or chunk-size changes); only the `required` data word of
each <uses-native-library> attribute changes from true (0xFFFFFFFF) to false.

Usage:
    patch_manifest_native_libs.py INPUT.apk OUTPUT.apk

Output is unsigned; run zipalign and apksigner afterwards.
"""
from __future__ import annotations

import argparse
import pathlib
import struct
import sys
import zipfile


def parse_string_pool(data: bytes, offset: int) -> tuple[list[str], int]:
    chunk_type, header_size, size = struct.unpack_from("<HHI", data, offset)
    if chunk_type != 0x0001:
        raise SystemExit("manifest has no string pool")
    count, style_count, flags, strings_start, _styles_start = struct.unpack_from("<IIIII", data, offset + 8)
    if style_count != 0 or flags & 0x100:
        raise SystemExit("unsupported string pool layout")
    offsets = struct.unpack_from(f"<{count}I", data, offset + header_size)
    strings = []
    for string_off in offsets:
        pos = offset + strings_start + string_off
        length = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        strings.append(data[pos:pos + 2 * length].decode("utf-16le"))
    return strings, size


def patch_manifest(data: bytes) -> tuple[bytes, int]:
    if struct.unpack_from("<HH", data, 0) != (0x0003, 8):
        raise SystemExit("unexpected binary XML header")
    strings, _pool_size = parse_string_pool(data, 8)
    try:
        required_idx = strings.index("required")
        uses_native_idx = strings.index("uses-native-library")
    except ValueError as error:
        raise SystemExit(f"manifest string pool lacks a needed string: {error}")

    patched = bytearray(data)
    changed = 0
    pos = 8
    total = len(patched)
    while pos + 8 <= total:
        chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", patched, pos)
        if chunk_size < 8:
            raise SystemExit(f"invalid chunk size at {pos:#x}")
        if chunk_type == 0x0102:  # RES_XML_START_ELEMENT_TYPE
            name_idx = struct.unpack_from("<I", patched, pos + 20)[0]
            if strings[name_idx] == "uses-native-library":
                attr_start, attr_size, attr_count = struct.unpack_from("<HHH", patched, pos + 24)
                base = pos + 16 + attr_start
                for i in range(attr_count):
                    attr = base + i * attr_size
                    attr_name_idx = struct.unpack_from("<I", patched, attr + 4)[0]
                    if strings[attr_name_idx] != "required":
                        continue
                    data_type = patched[attr + 15]
                    data_value = struct.unpack_from("<I", patched, attr + 16)[0]
                    if data_type != 0x12:
                        raise SystemExit(f"required attribute has non-boolean type {data_type:#x}")
                    if data_value != 0:
                        struct.pack_into("<I", patched, attr + 16, 0)
                        changed += 1
        pos += chunk_size
    return bytes(patched), changed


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
            new_info.compress_type = info.compress_type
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
    args = parser.parse_args(argv)
    with zipfile.ZipFile(args.input) as archive:
        manifest, changed = patch_manifest(archive.read("AndroidManifest.xml"))
    count = rewrite_apk(args.input, args.output, manifest)
    print(f"set required=false on {changed} uses-native-library attributes; wrote {args.output} "
          f"({args.output.stat().st_size} bytes, {count} entries)")
    if changed == 0:
        print("warning: no required=true uses-native-library attributes were changed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
