#!/usr/bin/env python3
#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
"""Extract Quest 2 blobs from an already extracted stock OTA.

SOURCE is a local directory, for example the output of ota/extract_ota.py. For
each partition it may contain a raw ext4 image (vendor.img or vendor_a.img) or an
unpacked tree (vendor/). Images are read directly, so nothing has to be mounted
and this works on Windows too.

Nothing is written unless --apply is given. All output, including the generated
Android.bp and makefiles, goes to the git-ignored proprietary/ directory next to
this script. There is no adb mode: this script never talks to a device.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import sys

HERE = Path(__file__).resolve().parent
TREE_PATH = "vendor/meta/hollywood"
MANIFEST_NAME = "extraction-manifest.json"

# Partition: (makefile variable, Soong property), most specific last
FRAMEWORK_PARTITIONS = {
    "system": ("$(TARGET_COPY_OUT_SYSTEM)", None),
    "system_ext": ("$(TARGET_COPY_OUT_SYSTEM_EXT)", "system_ext_specific"),
    "product": ("$(TARGET_COPY_OUT_PRODUCT)", "product_specific"),
}
VENDOR_PARTITIONS = {
    "vendor": ("$(TARGET_COPY_OUT_VENDOR)", "soc_specific"),
    "odm": ("$(TARGET_COPY_OUT_ODM)", "device_specific"),
}
PARTITIONS = {**FRAMEWORK_PARTITIONS, **VENDOR_PARTITIONS}

# Images that are used whole with HZOS_VENDOR_MODE=prebuilt
STAGED_IMAGES = ("vendor", "odm")

# Properties that answer open questions in the device tree
FACT_FILES = ("vendor/build.prop", "odm/etc/build.prop", "product/etc/build.prop", "system/build.prop")
FACT_PROPS = (
    "ro.board.platform",
    "ro.build.ab_update",
    "ro.hardware.egl",
    "ro.hardware.vulkan",
    "ro.product.first_api_level",
    "ro.sf.lcd_density",
    "ro.vendor.build.security_patch",
    "ro.vendor.build.version.incremental",
    "ro.virtual_ab.enabled",
    "ro.vndk.version",
    "ro.zygote",
)

EM_ARM = 40
EM_AARCH64 = 183


class ExtractError(RuntimeError):
    pass


#
# Partition sources
#

class DirTree:
    """An unpacked partition."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.description = str(root)
        self._paths = None

    def paths(self) -> list[str]:
        if self._paths is None:
            self._paths = sorted(
                (Path(base) / name).relative_to(self.root).as_posix()
                for base, _, names in os.walk(self.root)
                for name in names
            )
        return self._paths

    def is_file(self, path: str) -> bool:
        return self._resolve(path) is not None

    def close(self):
        pass

    def size(self, path: str) -> int:
        return self._require(path).stat().st_size

    def chunks(self, path: str):
        with self._require(path).open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                yield chunk

    def _resolve(self, path: str) -> Path | None:
        # Do not let a symlink in the tree point at a file on the host
        target = (self.root / path).resolve()
        if target.is_relative_to(self.root) and target.is_file():
            return target
        return None

    def _require(self, path: str) -> Path:
        target = self._resolve(path)
        if target is None:
            raise ExtractError(f"not a file in {self.description}: {path}")
        return target


class Ext4Image:
    """Read-only access to a raw ext4 image, limited to what Android images use."""

    INCOMPAT_META_BG = 0x10
    INODE_EXTENTS = 0x80000
    INODE_INLINE_DATA = 0x10000000
    ROOT_INODE = 2

    def __init__(self, image: Path):
        self.description = str(image)
        self._stream = image.open("rb")
        try:
            self._read_superblock(image)
        except ExtractError:
            self.close()
            raise
        self._inodes = None

    def _read_superblock(self, image: Path):
        magic = self._read(0, 4)
        if magic == b"\x3a\xff\x26\xed":
            raise ExtractError(f"{image} is an Android sparse image, convert it with simg2img first")
        if self._read(1024, 4) == b"\xe2\xe1\xf5\xe0":
            raise ExtractError(f"{image} is EROFS, unpack it with fsck.erofs --extract first")
        sb = self._read(1024, 1024)
        if len(sb) < 1024 or struct.unpack_from("<H", sb, 0x38)[0] != 0xEF53:
            raise ExtractError(f"{image} is not an ext4 image")
        first_data_block, log_block_size = struct.unpack_from("<II", sb, 0x14)
        self._block_size = 1024 << log_block_size
        self._inodes_per_group = struct.unpack_from("<I", sb, 0x28)[0]
        self._inode_size = struct.unpack_from("<H", sb, 0x58)[0]
        incompat = struct.unpack_from("<I", sb, 0x60)[0]
        if incompat & self.INCOMPAT_META_BG:
            raise ExtractError(f"{image} uses meta_bg, which is not supported")
        self._desc_size = struct.unpack_from("<H", sb, 0xFE)[0] if incompat & 0x80 else 32
        self._desc_offset = (first_data_block + 1) * self._block_size

    def close(self):
        self._stream.close()

    def paths(self) -> list[str]:
        self._scan()
        return sorted(p for p, (_, mode) in self._inodes.items() if not stat.S_ISDIR(mode))

    def is_file(self, path: str) -> bool:
        return self._resolve(path) is not None

    def size(self, path: str) -> int:
        return self._inode(self._require(path))[1]

    def chunks(self, path: str):
        yield from self._data(self._require(path))

    def _read(self, offset: int, length: int) -> bytes:
        self._stream.seek(offset)
        return self._stream.read(length)

    def _inode(self, number: int) -> tuple[int, int, int, bytes]:
        group, index = divmod(number - 1, self._inodes_per_group)
        desc = self._read(self._desc_offset + group * self._desc_size, self._desc_size)
        table = struct.unpack_from("<I", desc, 0x8)[0]
        if self._desc_size >= 64:
            table |= struct.unpack_from("<I", desc, 0x28)[0] << 32
        raw = self._read(table * self._block_size + index * self._inode_size, 128)
        if len(raw) < 128:
            raise ExtractError(f"{self.description} is truncated")
        mode = struct.unpack_from("<H", raw, 0)[0]
        size = struct.unpack_from("<I", raw, 0x4)[0] | struct.unpack_from("<I", raw, 0x6C)[0] << 32
        flags = struct.unpack_from("<I", raw, 0x20)[0]
        return mode, size, flags, raw[0x28:0x64]

    def _extents(self, node: bytes):
        magic, entries, _, depth = struct.unpack_from("<HHHH", node, 0)
        if magic != 0xF30A:
            raise ExtractError(f"{self.description} has a corrupt extent tree")
        for i in range(entries):
            offset = 12 + i * 12
            if depth:
                low, high = struct.unpack_from("<IH", node, offset + 4)
                yield from self._extents(self._read((high << 32 | low) * self._block_size, self._block_size))
            else:
                logical, length, high, low = struct.unpack_from("<IHHI", node, offset)
                if length <= 32768: # Longer ones are uninitialized and read as zeros
                    yield logical, length, high << 32 | low

    def _data(self, number: int):
        mode, size, flags, block = self._inode(number)
        if flags & self.INODE_INLINE_DATA or (stat.S_ISLNK(mode) and not flags & self.INODE_EXTENTS):
            if size > len(block):
                raise ExtractError(f"{self.description}: inode {number} has unsupported inline data")
            yield block[:size]
            return
        if not flags & self.INODE_EXTENTS:
            raise ExtractError(f"{self.description}: inode {number} does not use extents")
        position = 0
        for logical, length, physical in self._extents(block):
            yield from self._zeros(min(logical * self._block_size, size) - position)
            position = max(position, min(logical * self._block_size, size))
            remaining = min(length * self._block_size, size - position)
            offset = physical * self._block_size
            while remaining > 0:
                chunk = self._read(offset, min(remaining, 1024 * 1024))
                if not chunk:
                    raise ExtractError(f"{self.description} is truncated")
                yield chunk
                offset += len(chunk)
                position += len(chunk)
                remaining -= len(chunk)
        yield from self._zeros(size - position)

    @staticmethod
    def _zeros(count: int):
        while count > 0:
            length = min(count, 1024 * 1024)
            yield bytes(length)
            count -= length

    def _entries(self, number: int):
        data = b"".join(self._data(number))
        for start in range(0, len(data), self._block_size):
            offset = start
            while offset < start + self._block_size:
                inode, length, name_length = struct.unpack_from("<IHB", data, offset)
                if length < 8:
                    raise ExtractError(f"{self.description} has a corrupt directory")
                name = data[offset + 8:offset + 8 + name_length]
                if inode and name not in (b".", b".."):
                    yield name.decode("utf-8", "surrogateescape"), inode
                offset += length

    def _scan(self):
        if self._inodes is not None:
            return
        self._inodes = {}
        pending = [("", self.ROOT_INODE)]
        while pending:
            parent, number = pending.pop()
            for name, inode in self._entries(number):
                path = f"{parent}{name}"
                mode = self._inode(inode)[0]
                self._inodes[path] = (inode, mode)
                if stat.S_ISDIR(mode) and name != "lost+found":
                    pending.append((path + "/", inode))

    def _resolve(self, path: str) -> int | None:
        self._scan()
        for _ in range(16):
            inode, mode = self._inodes.get(path, (None, 0))
            if stat.S_ISREG(mode):
                return inode
            if not stat.S_ISLNK(mode):
                return None
            target = b"".join(self._data(inode)).decode("utf-8", "surrogateescape")
            if target.startswith("/"):
                # Absolute targets include the mount point, e.g. /vendor/lib64/foo.so
                mount, _, path = target[1:].partition("/")
                if mount not in Path(self.description).name:
                    return None
            else:
                path = os.path.normpath(f"{PurePosixPath(path).parent}/{target}").replace("\\", "/")
        return None

    def _require(self, path: str) -> int:
        inode = self._resolve(path)
        if inode is None:
            raise ExtractError(f"not a file in {self.description}: {path}")
        return inode


class Source:
    """All partitions of a stock build, addressed by device path without the leading slash."""

    def __init__(self, root: Path):
        self.root = root
        self.trees = {}
        self._prefixes = {}
        for partition in PARTITIONS:
            image = self.image(partition)
            if (root / partition).is_dir():
                tree = DirTree(root / partition)
            elif image:
                tree = Ext4Image(image)
            else:
                continue
            self.trees[partition] = tree
            # system.img contains the whole root directory
            nested = partition == "system" and tree.is_file("system/build.prop")
            self._prefixes[partition] = "system/" if nested else ""
        if not self.trees:
            raise ExtractError(f"no {', '.join(PARTITIONS)} image or directory found in {root}")

    def close(self):
        for tree in self.trees.values():
            tree.close()

    def image(self, partition: str) -> Path | None:
        for name in (f"{partition}.img", f"{partition}_a.img"):
            if (self.root / name).is_file():
                return self.root / name
        return None

    def _split(self, path: str):
        partition, _, rest = path.partition("/")
        return self.trees.get(partition), self._prefixes.get(partition, "") + rest

    def paths(self, partition: str) -> list[str]:
        if partition not in self.trees:
            return []
        prefix = self._prefixes[partition]
        return [f"{partition}/{p[len(prefix):]}" for p in self.trees[partition].paths() if p.startswith(prefix)]

    def is_file(self, path: str) -> bool:
        tree, rest = self._split(path)
        return tree is not None and tree.is_file(rest)

    def size(self, path: str) -> int:
        tree, rest = self._split(path)
        return tree.size(rest)

    def chunks(self, path: str):
        tree, rest = self._split(path)
        yield from tree.chunks(rest)

    def read(self, path: str) -> bytes:
        return b"".join(self.chunks(path))


#
# proprietary-files.txt
#

class Entry:
    def __init__(self, path: str, verified: bool, line: int):
        self.path = path
        self.verified = verified
        self.line = line

    @property
    def is_pattern(self) -> bool:
        return any(c in self.path for c in "*?[")


def parse_list(path: Path) -> list[Entry]:
    entries = []
    verified = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if match := re.fullmatch(r"#\s*Status:\s*(\S+)", line):
            if match[1] not in ("VERIFIED", "UNVERIFIED"):
                raise ExtractError(f"{path.name}:{number}: unknown status {match[1]}")
            verified = match[1] == "VERIFIED"
            continue
        if not line or line.startswith("#"):
            # A new section has to state its status again
            verified = verified and bool(line)
            continue
        parts = PurePosixPath(line).parts
        if parts[0] not in PARTITIONS or len(parts) < 2 or ".." in parts:
            raise ExtractError(f"{path.name}:{number}: expected <partition>/<path>, got {line}")
        entries.append(Entry(line, verified, number))
    return entries


def resolve_entries(source: Source, entries: list[Entry]) -> tuple[list[str], list[Entry]]:
    found = {}
    missing = []
    for entry in entries:
        if entry.is_pattern:
            partition = entry.path.partition("/")[0]
            matches = [
                p for p in source.paths(partition)
                if fnmatch.fnmatchcase(p, entry.path) and source.is_file(p)
            ]
        else:
            matches = [entry.path] if source.is_file(entry.path) else []
        if not matches:
            missing.append(entry)
        found.update(dict.fromkeys(matches))
    return sorted(found), missing


#
# ELF
#

class Elf:
    def __init__(self, bits: int, machine: int, needed: list[str]):
        self.bits = bits
        self.machine = machine
        self.needed = needed

    @property
    def is_android(self) -> bool:
        # Hexagon and other firmware files are ELF as well
        return self.machine in (EM_ARM, EM_AARCH64)


def parse_elf(data: bytes) -> Elf | None:
    if data[:4] != b"\x7fELF" or data[5] != 1:
        return None
    is64 = data[4] == 2
    machine = struct.unpack_from("<H", data, 18)[0]
    if is64:
        phoff = struct.unpack_from("<Q", data, 32)[0]
        phentsize, phnum = struct.unpack_from("<HH", data, 54)
    else:
        phoff = struct.unpack_from("<I", data, 28)[0]
        phentsize, phnum = struct.unpack_from("<HH", data, 42)
    loads = []
    dynamic = None
    for i in range(phnum):
        offset = phoff + i * phentsize
        kind = struct.unpack_from("<I", data, offset)[0]
        if is64:
            file_offset, address = struct.unpack_from("<QQ", data, offset + 8)
            size = struct.unpack_from("<Q", data, offset + 32)[0]
        else:
            file_offset, address = struct.unpack_from("<II", data, offset + 4)
            size = struct.unpack_from("<I", data, offset + 16)[0]
        if kind == 1:
            loads.append((address, file_offset, size))
        elif kind == 2:
            dynamic = (file_offset, size)
    needed = []
    if dynamic:
        entry = struct.Struct("<qQ" if is64 else "<iI")
        names = []
        strtab = None
        for offset in range(dynamic[0], dynamic[0] + dynamic[1], entry.size):
            tag, value = entry.unpack_from(data, offset)
            if tag == 0:
                break
            if tag == 1:
                names.append(value)
            elif tag == 5:
                strtab = next((value - a + o for a, o, s in loads if a <= value < a + s), None)
        if strtab is not None:
            for name in names:
                needed.append(data[strtab + name:data.index(b"\0", strtab + name)].decode("ascii", "replace"))
    return Elf(64 if is64 else 32, machine, needed)


def find_dependencies(source: Source, paths: list[str]) -> tuple[list[str], list[str]]:
    """Return (libraries missing from the list, libraries not found in the source)."""
    pending = list(paths)
    seen = set(paths)
    unlisted = []
    unresolved = set()
    while pending:
        path = pending.pop()
        partition = path.partition("/")[0]
        elf = parse_elf(source.read(path)) if looks_like_elf(path) else None
        if not elf or not elf.is_android:
            continue
        libdir = "lib64" if elf.bits == 64 else "lib"
        if partition in VENDOR_PARTITIONS:
            search = ["odm", "vendor"]
        else:
            search = ["system_ext", "product", "system"]
        for name in elf.needed:
            candidates = [f"{p}/{libdir}/{name}" for p in search]
            candidates.append(f"{PurePosixPath(path).parent}/{name}")
            match = next((c for c in candidates if source.is_file(c)), None)
            if match is None:
                unresolved.add(name)
            elif match not in seen:
                seen.add(match)
                # Anything in /system is expected to come from the AOSP build
                if not match.startswith("system/"):
                    unlisted.append(match)
                    pending.append(match)
    return sorted(unlisted), sorted(unresolved)


def looks_like_elf(path: str) -> bool:
    return path.endswith(".so") or "/bin/" in path


#
# Build files
#

def bp_module(kind: str, properties: list[tuple[str, object]]) -> str:
    def value(item, indent):
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, str):
            return json.dumps(item)
        if isinstance(item, list):
            return "[" + ", ".join(json.dumps(i) for i in item) + "]"
        pad = "    " * indent
        lines = "".join(f"{pad}    {k}: {value(v, indent + 1)},\n" for k, v in item.items())
        return "{\n" + lines + pad + "}"

    body = "".join(f"    {k}: {value(v, 1)},\n" for k, v in properties if v not in (None, ""))
    return f"{kind} {{\n{body}}}\n"


class BuildFiles:
    def __init__(self):
        self.modules = {}
        self.packages = {"framework": [], "vendor": []}
        self.copies = {"framework": [], "vendor": []}

    def generate(self, files: dict[str, bytes]):
        """files maps each path to its contents if it may be an ELF file or a script, else b""."""
        libraries = {}
        for path, data in sorted(files.items()):
            partition, _, rest = path.partition("/")
            parent = str(PurePosixPath(rest).parent)
            name = PurePosixPath(rest).name
            top, _, relative = parent.partition("/")
            elf = parse_elf(data)
            if elf and elf.is_android and top in ("lib", "lib64") and name.endswith(".so"):
                libraries.setdefault((partition, relative, name), {})[elf.bits] = path
            elif elf and elf.is_android and top == "bin":
                self._add(partition, relative, name, "cc_prebuilt_binary", [
                    ("srcs", [path]),
                    ("compile_multilib", str(elf.bits)),
                    ("relative_install_path", relative),
                    ("strip", {"none": True}),
                    ("check_elf_files", False),
                    ("prefer", True),
                ])
            elif top == "bin" and data[:2] == b"#!":
                self._add(partition, relative, name, "sh_binary", [
                    ("src", path),
                    ("filename", name),
                    ("sub_dir", relative),
                ])
            elif name.endswith(".apk") and top in ("app", "priv-app"):
                # Kept with Meta's signature. preprocessed leaves the file untouched.
                self._add(partition, "", name[:-4], "android_app_import", [
                    ("apk", path),
                    ("preprocessed", True),
                    ("presigned", True),
                    ("privileged", True if top == "priv-app" else None),
                    ("dex_preopt", {"enabled": False}),
                ])
            elif name.endswith(".jar") and parent == "framework":
                self._add(partition, "", name[:-4], "dex_import", [("jars", [path])])
            elif rest.startswith("etc/vintf/"):
                # The build system rejects these in PRODUCT_COPY_FILES
                self._add(partition, "", name, "prebuilt_etc", [
                    ("src", path),
                    ("filename_from_src", True),
                    ("sub_dir", parent.partition("/")[2]),
                ])
            else:
                self.copies[self._group(partition)].append(
                    f"{TREE_PATH}/proprietary/{path}:{PARTITIONS[partition][0]}/{rest}")
        for (partition, relative, name), paths in sorted(libraries.items()):
            targets = {64: "android_arm64", 32: "android_arm"}
            self._add(partition, relative, name[:-3], "cc_prebuilt_library_shared", [
                ("target", {targets[bits]: {"srcs": [paths[bits]]} for bits in sorted(paths, reverse=True)}),
                ("compile_multilib", "both" if len(paths) == 2 else str(next(iter(paths)))),
                ("relative_install_path", relative),
                ("strip", {"none": True}),
                ("check_elf_files", False),
                ("prefer", True),
            ])

    @staticmethod
    def _group(partition: str) -> str:
        return "vendor" if partition in VENDOR_PARTITIONS else "framework"

    def _add(self, partition: str, relative: str, stem: str, kind: str, properties: list):
        name = stem
        if name in self.modules:
            name = ".".join([stem, partition, *filter(None, relative.split("/"))])
        if name in self.modules:
            raise ExtractError(f"duplicate module name {name}")
        head = [("name", name), ("owner", "meta")]
        if name != stem and kind.startswith("cc_"):
            head.append(("stem", stem))
        if name != stem and kind in ("android_app_import",):
            head.append(("filename", f"{stem}.apk"))
        soong_property = PARTITIONS[partition][1]
        tail = [(soong_property, True)] if soong_property else []
        self.modules[name] = bp_module(kind, head + properties + tail)
        self.packages[self._group(partition)].append(name)

    def android_bp(self) -> str:
        header = "// Automatically generated by extract-files.py. Do not edit, do not commit.\n\n"
        return header + "\n".join(self.modules[name] for name in sorted(self.modules))

    def makefile(self, group: str) -> str:
        text = "# Automatically generated by extract-files.py. Do not edit, do not commit.\n"
        for variable, items in (("PRODUCT_COPY_FILES", self.copies[group]), ("PRODUCT_PACKAGES", self.packages[group])):
            if items:
                text += f"\n{variable} += \\\n" + " \\\n".join(f"    {item}" for item in sorted(items)) + "\n"
        return text


def avb_partition_size(image: Path) -> int | None:
    """An AVB footer sits at the end of the partition, so it gives away the size."""
    size = image.stat().st_size
    if size < 64:
        return None
    with image.open("rb") as stream:
        stream.seek(size - 64)
        return size if stream.read(4) == b"AVBf" else None


def board_config(source_root: Path) -> str:
    text = "# Automatically generated by extract-files.py. Do not edit, do not commit.\n"
    for name in ("dtbo.img", "dtbo_a.img"):
        if (source_root / name).is_file():
            size = avb_partition_size(source_root / name)
            if size:
                text += f"\n# Measured from the AVB footer of the stock {name}\nBOARD_DTBOIMG_PARTITION_SIZE := {size}\n"
            break
    return text


def read_facts(source: Source) -> list[tuple[str, str, str]]:
    facts = []
    for path in FACT_FILES:
        if not source.is_file(path):
            continue
        for line in source.read(path).decode("utf-8", "replace").splitlines():
            key, separator, value = line.partition("=")
            if separator and key in FACT_PROPS:
                facts.append((key, value, path))
    return sorted(facts)


#
# Main
#

def check_output(output: Path):
    """Refuse to put proprietary files somewhere git could pick them up."""
    in_repository = any((parent / ".git").exists() for parent in (output, *output.parents))
    if in_repository and not {"proprietary", "artifacts"} & set(output.parts):
        raise ExtractError(f"refusing to write blobs to a directory that may be tracked by git: {output}")


def remove_previous(output: Path):
    """Delete what the previous run created, and only that."""
    manifest = output / MANIFEST_NAME
    if not manifest.is_file():
        return
    for path in json.loads(manifest.read_text(encoding="utf-8"))["files"]:
        target = (output / path).resolve()
        if target.is_relative_to(output) and target.is_file():
            target.unlink()


def write_text(path: Path, text: str):
    path.write_text(text, encoding="utf-8", newline="\n")


def extract(source: Source, paths: list[str], output: Path, stage_images: bool):
    output.mkdir(parents=True, exist_ok=True)
    remove_previous(output)
    contents = {}
    files = {}
    for path in paths:
        target = output / path
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with target.open("wb") as stream:
            for chunk in source.chunks(path):
                digest.update(chunk)
                stream.write(chunk)
        files[path] = {"sha256": digest.hexdigest(), "size": target.stat().st_size}
        contents[path] = target.read_bytes() if looks_like_elf(path) else b""

    build_files = BuildFiles()
    build_files.generate(contents)
    write_text(output / "Android.bp", build_files.android_bp())
    write_text(output / "framework-blobs.mk", build_files.makefile("framework"))
    write_text(output / "vendor-blobs.mk", build_files.makefile("vendor"))
    write_text(output / "BoardConfigStock.mk", board_config(source.root))
    write_text(output / MANIFEST_NAME, json.dumps({"source": str(source.root), "files": files}, indent=2) + "\n")

    if stage_images:
        (output / "images").mkdir(exist_ok=True)
        for partition in STAGED_IMAGES:
            image = source.image(partition)
            print(f"Staging {image.name} ({image.stat().st_size / 2**20:.0f} MiB)")
            shutil.copyfile(image, output / "images" / f"{partition}.img")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path, help="directory with the extracted stock partitions")
    parser.add_argument("--apply", action="store_true", help="write the files (default: only report)")
    parser.add_argument("--stage-images", action="store_true",
                        help="also copy the whole vendor.img and odm.img, for HZOS_VENDOR_MODE=prebuilt")
    parser.add_argument("--allow-missing", action="store_true",
                        help="continue even if entries marked VERIFIED are missing")
    parser.add_argument("--dependencies", action="store_true",
                        help="report libraries that the blobs need but proprietary-files.txt does not list")
    parser.add_argument("--list", type=Path, default=HERE / "proprietary-files.txt", help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, default=HERE / "proprietary",
                        help="output directory (default: proprietary/ next to this script)")
    args = parser.parse_args(argv)

    source = None
    try:
        if not args.source.is_dir():
            raise ExtractError(f"source directory does not exist: {args.source}")
        output = args.output.resolve()
        check_output(output)
        source = Source(args.source.resolve())
        if args.stage_images:
            for partition in STAGED_IMAGES:
                if not source.image(partition):
                    raise ExtractError(f"--stage-images needs {partition}.img in {source.root}")

        for partition, tree in source.trees.items():
            print(f"{partition}: {tree.description}")
        paths, missing = resolve_entries(source, parse_list(args.list))

        print(f"\nFound {len(paths)} files:")
        for path in paths:
            print(f"  {source.size(path):>10}  {path}")
        for title, group in (
            ("VERIFIED entries that are missing", [e for e in missing if e.verified]),
            ("UNVERIFIED entries that do not exist in this build", [e for e in missing if not e.verified]),
        ):
            if group:
                print(f"\n{title}:")
                for entry in group:
                    print(f"  {args.list.name}:{entry.line}: {entry.path}")

        if facts := read_facts(source):
            print("\nStock properties (use these to settle UNVERIFIED values in the device tree):")
            for key, value, path in facts:
                print(f"  {key}={value}  ({path})")

        if args.dependencies:
            unlisted, unresolved = find_dependencies(source, paths)
            print(f"\n{len(unlisted)} libraries should be added to {args.list.name}:")
            for path in unlisted:
                print(f"  {path}")
            print(f"\n{len(unresolved)} libraries have to come from the platform (LLNDK, VNDK or APEX):")
            print("  " + " ".join(unresolved))

        if any(e.verified for e in missing) and not args.allow_missing:
            print("\nNothing was written: VERIFIED entries are missing. Is this the right build, and were all "
                  "partitions extracted? Use --allow-missing to continue anyway.", file=sys.stderr)
            return 1
        if not args.apply:
            print(f"\nDry run, nothing was written. Use --apply to extract to {output}")
            return 0
        extract(source, paths, output, args.stage_images)
        print(f"\nExtracted {len(paths)} files to {output}")
        return 0
    except (ExtractError, OSError, struct.error) as exc:
        print(f"extract-files: error: {exc}", file=sys.stderr)
        return 2
    finally:
        if source:
            source.close()


if __name__ == "__main__":
    raise SystemExit(main())
