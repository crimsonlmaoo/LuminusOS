#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
"""Offline tests for extract-files.py. All inputs are synthetic."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import struct
import tempfile
import unittest

VENDOR_DIR = Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("extract_files", VENDOR_DIR / "extract-files.py")
extract_files = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extract_files)

BLOCK = 4096


def make_elf(needed=(), bits=64, machine=None) -> bytes:
    """A shared object with just enough structure for DT_NEEDED."""
    machine = machine or (extract_files.EM_AARCH64 if bits == 64 else extract_files.EM_ARM)
    strings = b"\0" + b"".join(n.encode() + b"\0" for n in needed)
    names = [1 + sum(len(n) + 1 for n in needed[:i]) for i in range(len(needed))]
    header, entry = (64, 56) if bits == 64 else (52, 32)
    dynamic_offset = header + 2 * entry
    pack = "<qQ" if bits == 64 else "<iI"
    tags = len(needed) + 2
    strings_offset = dynamic_offset + tags * struct.calcsize(pack)
    dynamic = b"".join(struct.pack(pack, 1, n) for n in names)
    dynamic += struct.pack(pack, 5, 0x1000 + strings_offset) + struct.pack(pack, 0, 0)
    total = strings_offset + len(strings)
    ident = b"\x7fELF" + bytes([2 if bits == 64 else 1, 1, 1]) + bytes(9)
    if bits == 64:
        data = ident + struct.pack("<HHIQQQIHHHHHH", 3, machine, 1, 0, header, 0, 0, header, entry, 2, 0, 0, 0)
        data += struct.pack("<IIQQQQQQ", 1, 5, 0, 0x1000, 0x1000, total, total, 0x1000)
        data += struct.pack("<IIQQQQQQ", 2, 6, dynamic_offset, 0x1000 + dynamic_offset, 0, len(dynamic), len(dynamic), 8)
    else:
        data = ident + struct.pack("<HHIIIIIHHHHHH", 3, machine, 1, 0, header, 0, 0, header, entry, 2, 0, 0, 0)
        data += struct.pack("<IIIIIIII", 1, 0, 0x1000, 0x1000, total, total, 5, 0x1000)
        data += struct.pack("<IIIIIIII", 2, dynamic_offset, 0x1000 + dynamic_offset, 0, len(dynamic), len(dynamic), 6, 4)
    return data + dynamic + strings


def make_ext4(files: dict[str, bytes], symlinks: dict[str, str]) -> bytes:
    """A single group ext4 image. Files are stored as one extent."""
    inode_size, inodes = 256, 64
    first_free = 3 + inodes * inode_size // BLOCK # After superblock, descriptors, table
    blocks = {}
    table = bytearray(inodes * inode_size)
    directories = {"": (2, [(b".", 2, 2), (b"..", 2, 2)])}
    next_inode, next_block = 11, first_free

    def put(number, mode, data, inline=False):
        nonlocal next_block
        inode = bytearray(inode_size)
        struct.pack_into("<H", inode, 0, mode)
        struct.pack_into("<I", inode, 4, len(data))
        if inline:
            inode[0x28:0x28 + len(data)] = data
        else:
            count = -(-len(data) // BLOCK)
            struct.pack_into("<I", inode, 0x20, extract_files.Ext4Image.INODE_EXTENTS)
            struct.pack_into("<HHHHI", inode, 0x28, 0xF30A, 1 if count else 0, 4, 0, 0)
            if count:
                struct.pack_into("<IHHI", inode, 0x34, 0, count, 0, next_block)
                blocks[next_block] = data.ljust(count * BLOCK, b"\0")
                next_block += count
        table[(number - 1) * inode_size:number * inode_size] = inode

    def directory(path):
        nonlocal next_inode
        if path not in directories:
            parent, _, name = path.rpartition("/")
            parent_number, entries = directory(parent)
            number, next_inode = next_inode, next_inode + 1
            entries.append((name.encode(), number, 2))
            directories[path] = (number, [(b".", number, 2), (b"..", parent_number, 2)])
        return directories[path]

    for path, content in [*files.items(), *symlinks.items()]:
        parent, _, name = path.rpartition("/")
        entries = directory(parent)[1]
        number, next_inode = next_inode, next_inode + 1
        if path in symlinks:
            entries.append((name.encode(), number, 7))
            put(number, stat.S_IFLNK | 0o777, content.encode(), inline=True)
        else:
            entries.append((name.encode(), number, 1))
            put(number, stat.S_IFREG | 0o644, content)
    for number, entries in directories.values():
        data = bytearray()
        for i, (name, inode, kind) in enumerate(entries):
            length = (8 + len(name) + 3) & ~3
            if i == len(entries) - 1:
                length = BLOCK - len(data)
            data += (struct.pack("<IHBB", inode, length, len(name), kind) + name).ljust(length, b"\0")
        put(number, stat.S_IFDIR | 0o755, bytes(data))

    image = bytearray(next_block * BLOCK)
    struct.pack_into("<II", image, 1024, inodes, next_block)
    struct.pack_into("<II", image, 1024 + 0x14, 0, 2)
    struct.pack_into("<I", image, 1024 + 0x20, 32768)
    struct.pack_into("<I", image, 1024 + 0x28, inodes)
    struct.pack_into("<H", image, 1024 + 0x38, 0xEF53)
    struct.pack_into("<H", image, 1024 + 0x58, inode_size)
    struct.pack_into("<I", image, 1024 + 0x60, 0x40 | 0x2)
    struct.pack_into("<I", image, BLOCK + 0x8, 2)
    image[2 * BLOCK:2 * BLOCK + len(table)] = table
    for block, data in blocks.items():
        image[block * BLOCK:block * BLOCK + len(data)] = data
    return bytes(image)


class ExtractFilesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "ota"
        self.output = self.root / "proprietary"
        self.list = self.root / "proprietary-files.txt"
        self.source.mkdir()

    def write(self, path: str, data: bytes):
        target = self.source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def run_script(self, *args) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = extract_files.main([
                str(self.source), "--list", str(self.list), "--output", str(self.output), *args])
        return code, output.getvalue()

    def test_tracked_list_is_valid(self):
        entries = extract_files.parse_list(VENDOR_DIR / "proprietary-files.txt")
        verified = {e.path for e in entries if e.verified}
        self.assertIn("odm/bin/trackingservice", verified)
        self.assertIn("system_ext/bin/mrsystemservice", verified)
        self.assertNotIn("odm/bin/calibration_svr", verified)
        self.assertFalse([e.path for e in entries if e.verified and e.is_pattern])
        self.assertEqual(len(entries), len({e.path for e in entries}))

    def test_status_does_not_leak_into_the_next_section(self):
        self.list.write_text("# Status: VERIFIED\nodm/a\n\nodm/b\n", encoding="utf-8")
        self.assertEqual([e.verified for e in extract_files.parse_list(self.list)], [True, False])

    def test_list_rejects_paths_outside_of_a_partition(self):
        for path in ("odm/../../etc/passwd", "/odm/bin/x", "data/x", "odm"):
            self.list.write_text(path, encoding="utf-8")
            with self.assertRaises(extract_files.ExtractError):
                extract_files.parse_list(self.list)

    def test_dry_run_writes_nothing(self):
        self.write("odm/bin/tool", make_elf())
        self.list.write_text("odm/bin/tool\n", encoding="utf-8")
        code, output = self.run_script()
        self.assertEqual(code, 0)
        self.assertIn("Dry run", output)
        self.assertFalse(self.output.exists())

    def test_missing_verified_entry_blocks_extraction(self):
        self.write("odm/bin/tool", make_elf())
        self.list.write_text("# Status: VERIFIED\nodm/bin/tool\nodm/bin/gone\n", encoding="utf-8")
        code, output = self.run_script("--apply")
        self.assertEqual(code, 1)
        self.assertIn("odm/bin/gone", output)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.run_script("--apply", "--allow-missing")[0], 0)
        self.assertTrue((self.output / "odm/bin/tool").is_file())

    def test_build_files(self):
        self.write("odm/bin/hw/sensors@1.0-service", make_elf())
        self.write("odm/bin/setup.sh", b"#!/vendor/bin/sh\n")
        self.write("odm/etc/init/sensors.rc", b"service x /odm/bin/x\n")
        self.write("odm/etc/vintf/manifest/sensors.xml", b"<manifest/>")
        self.write("vendor/lib/libdual.so", make_elf(bits=32))
        self.write("vendor/lib64/libdual.so", make_elf())
        self.write("odm/lib64/libdual.so", make_elf())
        self.write("vendor/lib/rfsa/adsp/libskel.so", make_elf(bits=32, machine=164))
        self.write("system_ext/bin/daemon", make_elf())
        self.write("system_ext/priv-app/App/App.apk", b"PK")
        self.list.write_text("odm/*\nvendor/*\nsystem_ext/*\n", encoding="utf-8")
        self.assertEqual(self.run_script("--apply")[0], 0)

        blueprint = (self.output / "Android.bp").read_text(encoding="utf-8")
        framework = (self.output / "framework-blobs.mk").read_text(encoding="utf-8")
        vendor = (self.output / "vendor-blobs.mk").read_text(encoding="utf-8")
        self.assertEqual(blueprint.count("{"), blueprint.count("}"))
        self.assertIn('relative_install_path: "hw"', blueprint)
        self.assertIn('srcs: ["vendor/lib64/libdual.so"]', blueprint)
        self.assertIn('compile_multilib: "both"', blueprint)
        self.assertIn('stem: "libdual"', blueprint)
        self.assertIn("sh_binary {", blueprint)
        self.assertIn('sub_dir: "vintf/manifest"', blueprint)
        self.assertIn("privileged: true", blueprint)
        self.assertIn("proprietary/odm/etc/init/sensors.rc:$(TARGET_COPY_OUT_ODM)/etc/init/sensors.rc", vendor)
        self.assertIn("proprietary/vendor/lib/rfsa/adsp/libskel.so:$(TARGET_COPY_OUT_VENDOR)/", vendor)
        self.assertNotIn("sensors.xml:", vendor)
        self.assertIn("    daemon", framework)
        self.assertNotIn("daemon", vendor)
        self.assertNotIn("libdual", framework)

    def test_rerun_removes_only_stale_files(self):
        self.write("odm/etc/a", b"a")
        self.write("odm/etc/b", b"b")
        self.list.write_text("odm/etc/a\nodm/etc/b\n", encoding="utf-8")
        self.run_script("--apply")
        (self.output / "odm/etc/mine").write_bytes(b"keep")
        self.list.write_text("odm/etc/a\n", encoding="utf-8")
        self.run_script("--apply")
        self.assertEqual(sorted(p.name for p in (self.output / "odm/etc").iterdir()), ["a", "mine"])
        manifest = json.loads((self.output / extract_files.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(list(manifest["files"]), ["odm/etc/a"])

    def test_dependencies(self):
        self.write("odm/bin/tool", make_elf(["libvendorthing.so", "liblog.so"]))
        self.write("vendor/lib64/libvendorthing.so", make_elf(["libdeep.so"]))
        self.write("odm/lib64/libdeep.so", make_elf())
        self.list.write_text("odm/bin/tool\n", encoding="utf-8")
        source = extract_files.Source(self.source)
        unlisted, unresolved = extract_files.find_dependencies(source, ["odm/bin/tool"])
        self.assertEqual(unlisted, ["odm/lib64/libdeep.so", "vendor/lib64/libvendorthing.so"])
        self.assertEqual(unresolved, ["liblog.so"])

    def test_refuses_output_that_git_could_track(self):
        self.write("odm/etc/a", b"a")
        self.list.write_text("odm/etc/a\n", encoding="utf-8")
        (self.root / ".git").mkdir()
        self.output = self.root / "blobs"
        code, output = self.run_script("--apply")
        self.assertEqual(code, 2)
        self.assertIn("tracked by git", output)
        self.assertFalse(self.output.exists())

    def test_ext4_image(self):
        content = bytes(range(256)) * 40 # Spans several blocks and ends inside one
        image = make_ext4(
            {"lib64/libreal.so": content, "etc/empty": b"", "build.prop": b"ro.vndk.version=34\n"},
            {"lib64/libalias.so": "libreal.so", "lib64/libabsolute.so": "/vendor/lib64/libreal.so",
             "lib64/libescape.so": "/data/libreal.so", "lib64/libloop.so": "libloop.so"},
        )
        (self.source / "vendor_a.img").write_bytes(image)
        source = extract_files.Source(self.source)
        self.addCleanup(source.trees["vendor"].close)
        self.assertIn("vendor/lib64/libreal.so", source.paths("vendor"))
        for name in ("libreal", "libalias", "libabsolute"):
            self.assertEqual(source.read(f"vendor/lib64/{name}.so"), content)
        self.assertEqual(source.read("vendor/etc/empty"), b"")
        self.assertFalse(source.is_file("vendor/lib64/libescape.so"))
        self.assertFalse(source.is_file("vendor/lib64/libloop.so"))
        self.assertFalse(source.is_file("vendor/lib64"))
        self.assertEqual(extract_files.read_facts(source), [("ro.vndk.version", "34", "vendor/build.prop")])

    def test_unsupported_images_are_explained(self):
        for header, hint in ((b"\x3a\xff\x26\xed", "simg2img"), (bytes(1024) + b"\xe2\xe1\xf5\xe0", "EROFS")):
            path = self.source / "vendor.img"
            path.write_bytes(header.ljust(8192, b"\0"))
            code, output = self.run_script()
            self.assertEqual(code, 2)
            self.assertIn(hint, output)

    def test_stage_images_and_partition_size(self):
        image = make_ext4({"etc/a": b"a"}, {})
        for name in ("vendor.img", "odm.img"):
            (self.source / name).write_bytes(image)
        (self.source / "dtbo.img").write_bytes(b"AVBf".rjust(8192 - 60, b"\0").ljust(8192, b"\0"))
        self.list.write_text("odm/etc/a\n", encoding="utf-8")
        self.assertEqual(self.run_script("--apply", "--stage-images")[0], 0)
        self.assertEqual((self.output / "images/vendor.img").read_bytes(), image)
        self.assertIn("BOARD_DTBOIMG_PARTITION_SIZE := 8192",
                      (self.output / "BoardConfigStock.mk").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
