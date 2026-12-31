#!/usr/bin/env python3
"""Patch VrShell's binary AndroidManifest.xml to declare the Oculus platform library.

The stock v71 VrShell.apk manifest has no <uses-library> entries, so the
`com.oculus.os.platform.jar` shared library registered by
/system/system_ext/etc/permissions/hzos-oculus-framework-libraries.xml is never
added to VrShell's class loader (it fails with NoClassDefFoundError:
com/oculus/os/PreferencesManager).

This offline tool inserts, as the first child of <application>:

    <uses-library android:name="com.oculus.os.platform" android:required="false" />

into the binary AXML and rewrites the APK without the old META-INF signatures.
It does not re-sign: run zipalign -f 4 and apksigner sign afterwards (see
docs/IMAGE_SURGERY.md / docs/V71_UI_EXTRACTION.md). No device access, no
network, no proprietary content is written into the repository.

Defaults (relative to the repository root):
  input  artifacts/v71-quick/apks/VrShell.apk
  output artifacts/v71-quick/work/VrShell-useslib-unsigned.apk
"""
from __future__ import annotations

import argparse
import pathlib
import struct
import sys
import zipfile

REPO = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_INPUT = REPO / "artifacts" / "v71-quick" / "apks" / "VrShell.apk"
DEFAULT_OUTPUT = REPO / "artifacts" / "v71-quick" / "work" / "VrShell-useslib-unsigned.apk"

ANDROID_NS_URI = "http://schemas.android.com/apk/res/android"
ATTR_NAME_ID = 0x01010003
ATTR_REQUIRED_ID = 0x0101028E


def parse_string_pool(data: bytes, o: int):
    t, hs, sz = struct.unpack_from("<HHI", data, o)
    if t != 0x0001:
        raise SystemExit("manifest has no string pool")
    cnt, scnt, flags, sstart, ststart = struct.unpack_from("<IIIII", data, o + 8)
    if scnt != 0 or flags & 0x100:
        raise SystemExit("unsupported string pool layout (expected UTF-16, no styles)")
    offsets = struct.unpack_from(f"<{cnt}I", data, o + 28)
    strings = []
    for off in offsets:
        p = o + sstart + off
        n = struct.unpack_from("<H", data, p)[0]
        p += 2
        strings.append(data[p:p + 2 * n].decode("utf-16le"))
    return strings, sz


def build_pool(strings: list[str]) -> bytes:
    blob = bytearray()
    offsets = []
    for s in strings:
        offsets.append(len(blob))
        b = s.encode("utf-16le")
        blob += struct.pack("<H", len(b) // 2) + b + b"\x00\x00"
    while len(blob) % 4:
        blob += b"\x00"
    start = 28 + len(strings) * 4
    out = bytearray()
    out += struct.pack("<HHI", 0x0001, 28, start + len(blob))
    out += struct.pack("<IIIII", len(strings), 0, 0, start, 0)
    out += struct.pack(f"<{len(strings)}I", *offsets)
    out += blob
    return bytes(out)


def make_attr(ns_idx: int, name_idx: int, raw_idx: int, dtype: int, dval: int) -> bytes:
    return struct.pack("<IIIHBBI", ns_idx, name_idx, raw_idx, 8, 0, dtype, dval)


def patch_manifest(data: bytes) -> bytes:
    if struct.unpack_from("<HH", data, 0) != (0x0003, 8) or struct.unpack_from("<I", data, 4)[0] != len(data):
        raise SystemExit("unexpected XML header")
    o = 8
    strings, pool_size = parse_string_pool(data, o)
    resmap_off = o + pool_size
    rt, rhs, rsz = struct.unpack_from("<HHI", data, resmap_off)
    if rt != 0x0180 or rhs != 8:
        raise SystemExit("manifest has no resource map")
    ids = struct.unpack_from(f"<{(rsz - rhs) // 4}I", data, resmap_off + rhs)
    if strings.index("name") >= len(ids) or strings.index("required") >= len(ids):
        raise SystemExit("name/required strings not in resource map")
    name_idx = strings.index("name")
    required_idx = strings.index("required")
    if ids[name_idx] != ATTR_NAME_ID or ids[required_idx] != ATTR_REQUIRED_ID:
        raise SystemExit("unexpected resource ids for name/required")
    ns_idx = strings.index(ANDROID_NS_URI)

    def add(s: str) -> int:
        if s in strings:
            return strings.index(s)
        strings.append(s)
        return len(strings) - 1

    uses_idx = add("uses-library")
    platform_idx = add("com.oculus.os.platform")
    false_idx = add("false")
    pool = build_pool(strings)

    nodes = bytearray(data[resmap_off + rsz:])
    p = 0
    app_rel = None
    while p < len(nodes):
        ct, chs, csz = struct.unpack_from("<HHI", nodes, p)
        if ct == 0x0102 and strings[struct.unpack_from("<I", nodes, p + 20)[0]] == "application":
            app_rel = p
            break
        p += csz
    if app_rel is None:
        raise SystemExit("no <application> element")
    app_size = struct.unpack_from("<I", nodes, app_rel + 4)[0]
    app_line = struct.unpack_from("<I", nodes, app_rel + 8)[0]

    body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, uses_idx, 20, 20, 2, 0, 0, 0)
    body += make_attr(ns_idx, name_idx, platform_idx, 0x03, platform_idx)
    body += make_attr(ns_idx, required_idx, false_idx, 0x12, 0)
    start = struct.pack("<HHIII", 0x0102, 16, 16 + len(body), app_line, 0xFFFFFFFF) + body
    end = struct.pack("<HHIIIII", 0x0103, 16, 24, app_line, 0xFFFFFFFF, 0xFFFFFFFF, uses_idx)
    at = app_rel + app_size
    new_nodes = bytes(nodes[:at]) + start + end + bytes(nodes[at:])

    out = struct.pack("<HHI", 0x0003, 8, 8 + len(pool) + rsz + len(new_nodes))
    return out + pool + data[resmap_off:resmap_off + rsz] + new_nodes


def rewrite_apk(src_path: pathlib.Path, dst_path: pathlib.Path, manifest: bytes) -> int:
    def is_sig(name: str) -> bool:
        up = name.upper()
        return up == "META-INF/MANIFEST.MF" or (
            up.startswith("META-INF/") and up.endswith((".SF", ".RSA", ".DSA", ".EC"))
        )

    count = 0
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src_path) as src, zipfile.ZipFile(dst_path, "w", allowZip64=True) as dst:
        for info in src.infolist():
            if is_sig(info.filename):
                continue
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.external_attr = info.external_attr
            new_info.create_system = info.create_system
            new_info.compress_type = zipfile.ZIP_DEFLATED if info.filename == "AndroidManifest.xml" else info.compress_type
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT)
    ap.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    args = ap.parse_args(argv)
    if not args.input.is_file():
        print(f"error: input APK not found: {args.input}", file=sys.stderr)
        return 2
    with zipfile.ZipFile(args.input) as z:
        manifest = patch_manifest(z.read("AndroidManifest.xml"))
    count = rewrite_apk(args.input, args.output, manifest)
    print(f"patched manifest ({len(manifest)} bytes); wrote {args.output} ({args.output.stat().st_size} bytes, {count} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
