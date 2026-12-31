#!/usr/bin/env python3
"""Minimal DEX reader and APK rewrite helpers for HZOS v71 VrShell patches.

Only what the VrShell compatibility patcher needs: locate a method's encoded
code item in a classes*.dex, flip a few instructions, fix the DEX header
checksum/signature, and rewrite an APK while preserving each ZIP entry's
compression method and metadata.

No third-party dependencies, no device access, no network.
"""
from __future__ import annotations

import hashlib
import pathlib
import struct
import zlib
import zipfile
from typing import Iterable


def read_uleb128(data: bytes | bytearray, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7


class Dex:
    """Read-only view of the parts of a DEX file used by the patchers."""

    def __init__(self, data: bytes):
        self.data = data
        self.string_ids_size, self.string_ids_off = struct.unpack_from("<II", data, 56)
        self.type_ids_size, self.type_ids_off = struct.unpack_from("<II", data, 64)
        self.proto_ids_size, self.proto_ids_off = struct.unpack_from("<II", data, 72)
        self.method_ids_size, self.method_ids_off = struct.unpack_from("<II", data, 88)
        self.class_defs_size, self.class_defs_off = struct.unpack_from("<II", data, 96)
        self.strings: list[str] = []
        for index in range(self.string_ids_size):
            offset = struct.unpack_from("<I", data, self.string_ids_off + 4 * index)[0]
            pos = offset
            while data[pos] & 0x80:
                pos += 1
            pos += 1  # skip the trailing uleb128 utf16_size
            end = data.index(b"\x00", pos)
            self.strings.append(data[pos:end].decode("utf-8", "replace"))

    def string(self, index: int) -> str:
        return self.strings[index]

    def type_name(self, index: int) -> str:
        string_idx = struct.unpack_from("<I", self.data, self.type_ids_off + 4 * index)[0]
        return self.strings[string_idx]

    def proto_descriptor(self, index: int) -> tuple[str, list[str]]:
        _shorty, return_type, params_off = struct.unpack_from(
            "<III", self.data, self.proto_ids_off + 12 * index
        )
        params: list[str] = []
        if params_off:
            count = struct.unpack_from("<I", self.data, params_off)[0]
            params = [
                self.type_name(struct.unpack_from("<H", self.data, params_off + 4 + 2 * k)[0])
                for k in range(count)
            ]
        return self.type_name(return_type), params

    def method(self, index: int) -> tuple[str, str, str, list[str]]:
        class_idx, proto_idx, name_idx = struct.unpack_from(
            "<HHI", self.data, self.method_ids_off + 8 * index
        )
        return_type, params = self.proto_descriptor(proto_idx)
        return self.type_name(class_idx), self.strings[name_idx], return_type, params

    def _class_entries(self):
        for i in range(self.class_defs_size):
            off = self.class_defs_off + 32 * i
            fields = struct.unpack_from("<IIIIIIII", self.data, off)
            class_idx, data_off = fields[0], fields[6]
            yield class_idx, data_off

    def class_names(self) -> list[str]:
        return [self.type_name(class_idx) for class_idx, _ in self._class_entries()]

    def _class_data(self, off: int):
        data = self.data
        pos = off
        static_fields, pos = read_uleb128(data, pos)
        instance_fields, pos = read_uleb128(data, pos)
        direct_methods, pos = read_uleb128(data, pos)
        virtual_methods, pos = read_uleb128(data, pos)
        for _ in range(static_fields + instance_fields):
            _, pos = read_uleb128(data, pos)
            _, pos = read_uleb128(data, pos)
        methods: list[tuple[int, int]] = []
        for _ in range(direct_methods + virtual_methods):
            idx_diff, pos = read_uleb128(data, pos)
            _, pos = read_uleb128(data, pos)  # access_flags
            code_off, pos = read_uleb128(data, pos)
            methods.append((idx_diff, code_off))
        return direct_methods, virtual_methods, methods

    def find_methods(self, target_cls: str, method_name: str, proto_filter: str):
        """Return [(kind, name, real_proto, code_off)] for matching methods."""
        results = []
        for class_idx, data_off in self._class_entries():
            if not data_off or self.type_name(class_idx) != target_cls:
                continue
            direct_count, virtual_count, methods = self._class_data(data_off)
            direct = methods[:direct_count]
            virtual = methods[direct_count:direct_count + virtual_count]
            for kind, entries in (("direct", direct), ("virtual", virtual)):
                method_idx = 0
                for k, (diff, code_off) in enumerate(entries):
                    method_idx = diff if k == 0 else method_idx + diff
                    _cls, name, ret, params = self.method(method_idx)
                    proto = "(" + "".join(params) + ")" + ret
                    if name == method_name and proto_filter in proto:
                        results.append((kind, name, proto, code_off))
        return results


def fix_dex_header(dex: bytearray) -> None:
    """Recompute the SHA-1 signature (bytes 12..32) and Adler32 checksum (bytes 8..12)."""
    dex[12:32] = hashlib.sha1(bytes(dex[32:])).digest()
    struct.pack_into("<I", dex, 8, zlib.adler32(bytes(dex[12:])) & 0xFFFFFFFF)


def _is_signature_entry(name: str) -> bool:
    upper = name.upper()
    return upper == "META-INF/MANIFEST.MF" or (
        upper.startswith("META-INF/") and upper.endswith((".SF", ".RSA", ".DSA", ".EC"))
    )


def rewrite_apk(
    src_path: pathlib.Path,
    dst_path: pathlib.Path,
    overrides: dict[str, bytes],
    additions: dict[str, bytes] | None = None,
    *,
    strip_signatures: bool = True,
    force_deflate: Iterable[str] = (),
) -> int:
    """Copy an APK, replacing/adding the named entries and preserving ZIP metadata.

    Returns the number of entries written.
    """
    additions = additions or {}
    force_deflate = set(force_deflate)
    seen: set[str] = set()
    count = 0
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src_path) as src, zipfile.ZipFile(dst_path, "w", allowZip64=True) as dst:
        template = src.infolist()[0] if src.infolist() else None
        for info in src.infolist():
            if strip_signatures and _is_signature_entry(info.filename):
                continue
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.external_attr = info.external_attr
            new_info.create_system = info.create_system
            new_info.compress_type = (
                zipfile.ZIP_DEFLATED if info.filename in force_deflate else info.compress_type
            )
            if info.filename in overrides:
                dst.writestr(new_info, overrides[info.filename])
                seen.add(info.filename)
            else:
                with src.open(info) as fi, dst.open(new_info, "w") as fo:
                    while True:
                        chunk = fi.read(1024 * 1024)
                        if not chunk:
                            break
                        fo.write(chunk)
            count += 1
        for name, payload in additions.items():
            if name in seen or name in src.namelist():
                continue
            stamp = src.getinfo("classes.dex").date_time if "classes.dex" in src.namelist() else (
                template.date_time if template else (2024, 1, 1, 0, 0, 0)
            )
            new_info = zipfile.ZipInfo(name, stamp)
            new_info.external_attr = 0
            new_info.create_system = 0
            new_info.compress_type = zipfile.ZIP_STORED
            dst.writestr(new_info, payload)
            count += 1
    return count


def write_zip_entries(
    dst_path: pathlib.Path,
    entries: Iterable[tuple[str, bytes]],
    *,
    compression: int = zipfile.ZIP_DEFLATED,
    date_time: tuple[int, int, int, int, int, int] = (2024, 1, 1, 0, 0, 0),
) -> None:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst_path, "w", allowZip64=True) as dst:
        for name, payload in entries:
            info = zipfile.ZipInfo(name, date_time)
            info.compress_type = compression
            info.external_attr = 0
            info.create_system = 0
            dst.writestr(info, payload)
