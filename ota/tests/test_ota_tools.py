from __future__ import annotations

import contextlib
import hashlib
import http.server
import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

OTA_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OTA_DIR))

import blob_inventory
import extract_ota
import fetch_ota


class RangeHandler(http.server.BaseHTTPRequestHandler):
    content = b"synthetic ota data\x00" * 8192

    def log_message(self, _format, *args):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.content)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self):
        range_header = self.headers.get("Range")
        if range_header:
            start_text, end_text = range_header.removeprefix("bytes=").split("-", 1)
            start = int(start_text)
            end = int(end_text) if end_text else len(self.content) - 1
            end = min(end, len(self.content) - 1)
            body = self.content[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.content)}")
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.content)))
        self.end_headers()
        self.wfile.write(self.content)


class LocalServer:
    def __enter__(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.url = f"http://{host}:{port}/synthetic.zip"
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def encode_varint(value: int) -> bytes:
    encoded = bytearray()
    while value > 0x7F:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def length_field(number: int, data: bytes) -> bytes:
    return encode_varint((number << 3) | 2) + encode_varint(len(data)) + data


def synthetic_payload(incremental: bool, partition: str = "vendor") -> bytes:
    update = length_field(1, partition.encode("ascii"))
    if incremental:
        update += length_field(2, b"old partition info")
    manifest = length_field(13, update)
    return b"CrAU" + struct.pack(">QQI", 2, len(manifest), 0) + manifest + b"payload-bytes"


def binary_axml(package: str) -> bytes:
    strings = ["manifest", "package", package]
    pool = bytearray()
    offsets = []
    for value in strings:
        raw = value.encode("utf-8")
        offsets.append(len(pool))
        pool += bytes((len(value), len(raw))) + raw + b"\x00"
    string_count = len(strings)
    strings_start = 28 + string_count * 4
    pool_size = strings_start + len(pool)
    string_pool = struct.pack("<HHI", 1, 28, pool_size)
    string_pool += struct.pack("<IIIII", string_count, 0, 0x100, strings_start, 0)
    string_pool += struct.pack("<III", *offsets) + pool

    node = struct.pack("<HHIII", 0x0102, 16, 56, 1, 0xFFFFFFFF)
    node += struct.pack("<IIHHHHHH", 0xFFFFFFFF, 0, 20, 20, 1, 0, 0, 0)
    node += struct.pack("<IIIHBBI", 0xFFFFFFFF, 1, 2, 8, 0, 3, 2)
    document_size = 8 + len(string_pool) + len(node)
    header = struct.pack("<HHI", 3, 8, document_size)
    return header + string_pool + node


class FetchTests(unittest.TestCase):
    def test_preflight_and_resumable_download(self):
        with LocalServer() as server, tempfile.TemporaryDirectory() as temp_name:
            target_dir = Path(temp_name)
            entry = {
                "url": server.url,
                "file_name": "synthetic.zip",
                "sha256": hashlib.sha256(RangeHandler.content).hexdigest(),
                "size_bytes": len(RangeHandler.content),
            }
            metadata = fetch_ota.preflight(server.url)
            self.assertEqual(metadata["size_bytes"], len(RangeHandler.content))
            self.assertTrue(metadata["range_supported"])

            partial = target_dir / "synthetic.zip.part"
            partial.write_bytes(RangeHandler.content[:37])
            final = fetch_ota.download(entry, target_dir, 5.0, 1024)
            self.assertEqual(final.read_bytes(), RangeHandler.content)
            self.assertFalse(partial.exists())

    def test_download_rejects_path_traversal_filename(self):
        with LocalServer() as server, tempfile.TemporaryDirectory() as temp_name:
            entry = {
                "url": server.url,
                "file_name": "..\\escape.zip",
                "sha256": hashlib.sha256(RangeHandler.content).hexdigest(),
                "size_bytes": len(RangeHandler.content),
            }
            with self.assertRaises(fetch_ota.FetchError):
                fetch_ota.download(entry, Path(temp_name), 5.0, 1024)

    def test_safe_output_rejects_tracked_location(self):
        with tempfile.TemporaryDirectory() as temp_name:
            repo = Path(temp_name)
            with self.assertRaises(fetch_ota.FetchError):
                fetch_ota.safe_output_dir(repo / "ota" / "downloads", repo)
            self.assertEqual(fetch_ota.safe_output_dir(repo / "artifacts" / "ota", repo), repo / "artifacts" / "ota")


class ExtractTests(unittest.TestCase):
    def test_payload_full_vs_incremental(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            full = root / "full.payload"
            delta = root / "delta.payload"
            full.write_bytes(synthetic_payload(False))
            delta.write_bytes(synthetic_payload(True))
            self.assertFalse(extract_ota.inspect_payload(full)["incremental"])
            self.assertEqual(extract_ota.inspect_payload(full)["partitions"], ["vendor"])
            self.assertTrue(extract_ota.inspect_payload(delta)["incremental"])

    def test_incremental_accepts_matching_old_images(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            ota = root / "delta.zip"
            dumper = root / "dumper.exe"
            dumper.write_bytes(b"synthetic placeholder")
            old_images = root / "old"
            old_images.mkdir()
            (old_images / "vendor.img").write_bytes(b"synthetic base vendor")
            with zipfile.ZipFile(ota, "w") as archive:
                archive.writestr("payload.bin", synthetic_payload(True))
            with mock.patch.object(extract_ota, "run_payload_dumper") as runner:
                result = extract_ota.main([
                    str(ota), "--out-dir", str(root / "out"),
                    "--payload-dumper", str(dumper), "--old-images", str(old_images),
                ])
            self.assertEqual(result, 0)
            self.assertEqual(runner.call_args.args[-1], old_images.resolve())

    def test_standalone_image_python_fallback(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            ota = root / "tiny.zip"
            out = root / "out"
            with zipfile.ZipFile(ota, "w") as archive:
                archive.writestr("images/system.img", b"system-image")
                archive.writestr("images/vendor.img", b"vendor-image")
            result = extract_ota.main([str(ota), "--out-dir", str(out), "--partitions", "vendor"])
            self.assertEqual(result, 0)
            self.assertFalse((out / "system.img").exists())
            self.assertEqual((out / "vendor.img").read_bytes(), b"vendor-image")

    def test_missing_payload_dumper_has_clear_pure_python_error(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            ota = root / "full.zip"
            with zipfile.ZipFile(ota, "w") as archive:
                archive.writestr("payload.bin", synthetic_payload(False))
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                result = extract_ota.main([
                    str(ota), "--out-dir", str(root / "out"),
                    "--payload-dumper", str(root / "missing.exe"),
                ])
            self.assertEqual(result, 2)
            self.assertIn("Pure Python can only copy standalone .img entries", stderr.getvalue())

    def test_incremental_payload_is_reported_before_tool_run(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            ota = root / "delta.zip"
            dumper = root / "dumper.exe"
            dumper.write_bytes(b"synthetic placeholder")
            with zipfile.ZipFile(ota, "w") as archive:
                archive.writestr("payload.bin", synthetic_payload(True))
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                result = extract_ota.main([str(ota), "--out-dir", str(root / "out"), "--payload-dumper", str(dumper)])
            self.assertEqual(result, 2)
            self.assertIn("incremental OTA detected", stderr.getvalue())


class InventoryTests(unittest.TestCase):
    def test_root_inventory_paths_properties_and_package(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name) / "root"
            (root / "system").mkdir(parents=True)
            (root / "system/app/Demo").mkdir(parents=True)
            (root / "vendor/lib64").mkdir(parents=True)
            (root / "product/media").mkdir(parents=True)
            (root / "system/build.prop").write_text(
                "ro.build.fingerprint=oculus/hollywood/test\nro.build.version.release=14\n",
                encoding="utf-8",
            )
            apk = root / "system/app/Demo/Demo.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("AndroidManifest.xml", b'<manifest package="com.example.demo"/>')
            (root / "vendor/lib64/libtrackingservice.so").write_bytes(b"synthetic")
            (root / "product/media/bootanimation.zip").write_bytes(b"synthetic")
            result = blob_inventory.inventory_root(root)
            self.assertEqual(result["build_props"][0]["properties"]["ro.build.version.release"], "14")
            self.assertEqual(result["apks"][0]["package"], "com.example.demo")
            self.assertIn("vendor/lib64/libtrackingservice.so", result["vendor_candidates"])
            self.assertIn("product/media/bootanimation.zip", result["ui_assets"])

    def test_inventory_directory_of_partition_images(self):
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name) / "images"
            root.mkdir()
            image = root / "vendor.img"
            image.write_bytes(b"raw\nro.build.fingerprint=oculus/hollywood/synthetic\n")
            result = blob_inventory.inventory_image_directory(root, Path(temp_name) / "no-tools", 1024 * 1024)
            self.assertEqual(result["filesystem_method"], "partition-images")
            self.assertEqual(result["partition_images"][0]["image"], "vendor.img")
            self.assertEqual(result["build_props"][0]["properties"]["ro.build.fingerprint"], "oculus/hollywood/synthetic")

    def test_binary_android_manifest_package(self):
        package, method = blob_inventory.decode_manifest_package(binary_axml("com.example.axml"))
        self.assertEqual(package, "com.example.axml")
        self.assertEqual(method, "binary-axml")

    def test_raw_image_finds_build_props_and_zip_members(self):
        with tempfile.TemporaryDirectory() as temp_name:
            image = Path(temp_name) / "synthetic.img"
            with zipfile.ZipFile(image, "w") as archive:
                archive.writestr("AndroidManifest.xml", b"manifest")
                archive.writestr("assets/home/logo.png", b"pixels")
            image.write_bytes(image.read_bytes() + b"\x00\nro.build.fingerprint=oculus/hollywood/synthetic\n")
            result = blob_inventory.raw_scan_image(image)
            self.assertEqual(result["build_properties"]["ro.build.fingerprint"], "oculus/hollywood/synthetic")
            self.assertTrue(any(item["member"] == "AndroidManifest.xml" for item in result["zip_entries"]))


if __name__ == "__main__":
    unittest.main()
