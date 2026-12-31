#!/usr/bin/env python3
"""Inspect, verify and repack Quest 2 boot images (stdlib only, offline).

The supported format is the one every hollywood boot image uses: Android boot header v2 with
4096-byte pages, a raw arm64 Image, a gzip newc ramdisk and concatenated DTBs, followed by an
unsigned AVB vbmeta struct and footer. Anything else is refused rather than guessed at.
docs/KERNEL_BOOT.md describes the layout.

  info    IMAGE              header, sections, AVB and DTB summary
  verify  IMAGE              recompute the boot id and the AVB hash, check the layout
  ls      IMAGE              ramdisk entries
  cat     IMAGE NAME         write one ramdisk file to stdout
  unpack  IMAGE DIR          kernel, ramdisk, DTBs, vbmeta and header.json
  repack  TEMPLATE OUT ...   replace parts and recompute everything that depends on them
"""
import argparse
import gzip
import hashlib
import json
import os
import pathlib
import struct
import sys
import zlib
from dataclasses import dataclass, field, replace

MAGIC = b"ANDROID!"
PAGE = 4096
PARTITION_SIZE = 80 * 1024 * 1024
HEADER = struct.Struct("<8s10I16s512s32s1024sIQIIQ")
CMDLINE_FIELD = 512
FOOTER = struct.Struct(">4sIIQQQ28x")
VBMETA_HEADER = struct.Struct(">4sIIQQIQQQQQQQQQQQII48s80x")
HASH_DESCRIPTOR = struct.Struct(">Q32sIIII60x")
DESCRIPTOR_PROPERTY, DESCRIPTOR_HASH = 0, 2
FDT_MAGIC = 0xD00DFEED

# The bootloader appends these. Supplying them in the image would misreport the device's
# verified-boot state or identity to Android, so the tool refuses to write them.
BOOTLOADER_OWNED = (
    "androidboot.verifiedbootstate", "androidboot.vbmeta.", "androidboot.veritymode",
    "androidboot.flash.locked", "androidboot.keymaster", "androidboot.secure", "androidboot.serialno",
    "androidboot.slot_suffix", "androidboot.bootdevice",
)
REQUIRED_CMDLINE = ("androidboot.hardware=hollywood",)


class BootImageError(Exception):
    pass


def align(n, unit=PAGE):
    return (n + unit - 1) // unit * unit


# --- command line --------------------------------------------------------------------------

def edit_cmdline(cmdline, add=(), remove=()):
    """Remove tokens by key, then add tokens, replacing one with the same key in place."""
    tokens = [t for t in cmdline.split() if t.split("=", 1)[0] not in remove]
    for token in add:
        key = token.split("=", 1)[0]
        same = [i for i, t in enumerate(tokens) if t.split("=", 1)[0] == key]
        if same:
            tokens[same[0]] = token
        else:
            tokens.append(token)
    return " ".join(tokens)


def check_cmdline(cmdline):
    problems = []
    try:
        size = len(cmdline.encode("ascii"))
    except UnicodeEncodeError:
        return ["command line is not ASCII"]
    if size >= CMDLINE_FIELD:
        problems.append(f"command line is {size} bytes; the header field holds {CMDLINE_FIELD - 1}")
    tokens = cmdline.split()
    keys = [t.split("=", 1)[0] for t in tokens]
    for key in sorted({k for k in keys if keys.count(k) > 1}):
        problems.append(f"{key} is given more than once")
    for key in keys:
        if any(key == p or (p.endswith(".") and key.startswith(p)) for p in BOOTLOADER_OWNED):
            problems.append(f"{key} belongs to the bootloader")
    for token in REQUIRED_CMDLINE:
        if token not in tokens:
            problems.append(f"{token} is missing")
    return problems


# --- ramdisk -------------------------------------------------------------------------------

@dataclass
class Entry:
    name: str
    mode: int
    data: bytes = b""
    uid: int = 0
    gid: int = 0
    ino: int = 0
    nlink: int = 1
    mtime: int = 0
    dev: tuple = (0, 0)
    rdev: tuple = (0, 0)


def read_cpio(raw):
    entries, p = [], 0
    while True:
        if raw[p:p + 6] != b"070701":
            raise BootImageError(f"ramdisk: no newc header at offset {p}")
        try:
            f = [int(raw[p + 6 + 8 * i:p + 14 + 8 * i], 16) for i in range(13)]
        except ValueError:
            raise BootImageError(f"ramdisk: damaged header at offset {p}") from None
        name_end = p + 110 + f[11]
        data = align(name_end, 4)
        if data + f[6] > len(raw):
            raise BootImageError(f"ramdisk: truncated entry at offset {p}")
        name = raw[p + 110:name_end - 1].decode("utf-8")
        p = align(data + f[6], 4)
        if name == "TRAILER!!!":
            break
        entries.append(Entry(name, f[1], raw[data:data + f[6]], f[2], f[3], f[0], f[4], f[5],
                             (f[7], f[8]), (f[9], f[10])))
    if any(raw[p:]):
        raise BootImageError("ramdisk: data after the trailer (concatenated archives are not supported)")
    return entries


def write_cpio(entries):
    names = [e.name for e in entries]
    if len(set(names)) != len(names):
        raise BootImageError("ramdisk: duplicate entry names")
    known = {e.name for e in entries if e.mode & 0o170000 == 0o040000}
    for e in entries:
        parent = e.name.rpartition("/")[0]
        if parent and parent not in known:
            raise BootImageError(f"ramdisk: {e.name} has no directory entry for {parent}")
    out = bytearray()
    used = {e.ino for e in entries}
    fresh = max(used, default=0) + 1
    for e in [*entries, Entry("TRAILER!!!", 0)]:
        ino = e.ino
        if not ino and e.name != "TRAILER!!!":
            ino, fresh = fresh, fresh + 1
        name = e.name.encode("utf-8") + b"\0"
        fields = (ino, e.mode, e.uid, e.gid, e.nlink, e.mtime, len(e.data), *e.dev, *e.rdev, len(name), 0)
        out += b"070701" + b"".join(b"%08x" % x for x in fields) + name
        out += b"\0" * (-len(out) % 4) + e.data
        out += b"\0" * (-len(out) % 4)
    out += b"\0" * (-len(out) % 256)
    return bytes(out)


def unzip_ramdisk(data):
    # The kernel config has no other decompressor (CONFIG_RD_GZIP only).
    if data[:2] != b"\x1f\x8b":
        raise BootImageError("ramdisk: not gzip, which is all this kernel can unpack")
    try:
        return gzip.decompress(data)
    except (OSError, EOFError, zlib.error) as e:
        raise BootImageError(f"ramdisk: {e}") from None


def zip_ramdisk(entries):
    return gzip.compress(write_cpio(entries), compresslevel=9, mtime=0)


# --- device trees --------------------------------------------------------------------------

def split_dtbs(blob):
    out, p = [], 0
    while p < len(blob):
        if len(blob) - p < 40:
            raise BootImageError(f"dtb: {len(blob) - p} stray bytes at offset {p}")
        magic, size = struct.unpack_from(">II", blob, p)
        if magic != FDT_MAGIC or size < 40 or p + size > len(blob):
            raise BootImageError(f"dtb: no valid FDT at offset {p}")
        out.append(blob[p:p + size])
        p += size
    return out


def fdt_root(fdt):
    """Return (properties of the root node, names of its children)."""
    struct_off, strings_off = struct.unpack_from(">II", fdt, 8)
    props, children, p, depth = {}, [], struct_off, 0
    try:
        while True:
            token = struct.unpack_from(">I", fdt, p)[0]
            p += 4
            if token == 1:
                end = fdt.index(b"\0", p)
                if depth == 1:
                    children.append(fdt[p:end].decode("ascii"))
                p, depth = align(end + 1, 4), depth + 1
            elif token == 2:
                depth -= 1
            elif token == 3:
                size, name = struct.unpack_from(">II", fdt, p)
                if depth == 1:
                    start = strings_off + name
                    props[fdt[start:fdt.index(b"\0", start)].decode("ascii")] = fdt[p + 8:p + 8 + size]
                p = align(p + 8 + size, 4)
            elif token == 9:
                return props, children
            elif token != 4:
                raise BootImageError(f"dtb: unknown token {token}")
    except (struct.error, ValueError):
        raise BootImageError("dtb: damaged structure block") from None


def describe_dtb(fdt):
    props, children = fdt_root(fdt)
    cells = lambda name: list(struct.unpack(f">{len(props.get(name, b'')) // 4}I", props.get(name, b"")))
    return {
        "size": len(fdt),
        "model": props.get("model", b"").rstrip(b"\0").decode("ascii", "replace"),
        "compatible": [c.decode("ascii", "replace") for c in props.get("compatible", b"").split(b"\0") if c],
        "msm_id": cells("qcom,msm-id"),
        "board_id": cells("qcom,board-id"),
        "symbols": "__symbols__" in children,
    }


# --- AVB -----------------------------------------------------------------------------------

@dataclass
class Avb:
    vbmeta: bytes
    footer_version: tuple
    descriptor: int  # offset of the hash descriptor body in vbmeta
    image_size: int
    salt: bytes
    digest: bytes
    partition: str
    properties: dict

    @classmethod
    def parse(cls, image):
        magic, major, minor, original, offset, size = FOOTER.unpack(image[-FOOTER.size:])
        if magic != b"AVBf":
            raise BootImageError("avb: no footer at the end of the image")
        if offset + size > len(image) - FOOTER.size:
            raise BootImageError("avb: footer points outside the image")
        vbmeta = image[offset:offset + size]
        if len(vbmeta) < VBMETA_HEADER.size:
            raise BootImageError("avb: vbmeta is too small")
        h = VBMETA_HEADER.unpack_from(vbmeta)
        auth, aux, algorithm, desc_off, desc_size = h[3], h[4], h[5], h[14], h[15]
        if h[0] != b"AVB0" or VBMETA_HEADER.size + auth + aux != size:
            raise BootImageError("avb: damaged vbmeta header")
        if algorithm or auth:
            raise BootImageError("avb: vbmeta is signed; changing it would invalidate the signature")
        p = VBMETA_HEADER.size + auth + desc_off
        end = p + desc_size
        found, properties = None, {}
        while p < end:
            tag, length = struct.unpack_from(">QQ", vbmeta, p)
            body = p + 16
            p = body + length
            if p > end:
                raise BootImageError("avb: descriptor runs past its block")
            if tag == DESCRIPTOR_PROPERTY:
                key, value = struct.unpack_from(">QQ", vbmeta, body)
                name = vbmeta[body + 16:body + 16 + key].decode()
                properties[name] = vbmeta[body + 17 + key:body + 17 + key + value].decode()
            elif tag == DESCRIPTOR_HASH and found is None:
                found = body
            else:
                raise BootImageError(f"avb: unexpected descriptor tag {tag}")
        if found is None:
            raise BootImageError("avb: no hash descriptor")
        image_size, algo, name_len, salt_len, digest_len, _flags = HASH_DESCRIPTOR.unpack_from(vbmeta, found)
        if algo.rstrip(b"\0") != b"sha256" or digest_len != 32:
            raise BootImageError("avb: the hash descriptor is not SHA-256")
        at = found + HASH_DESCRIPTOR.size
        name, at = vbmeta[at:at + name_len], at + name_len
        salt, at = vbmeta[at:at + salt_len], at + salt_len
        avb = cls(vbmeta, (major, minor), found, image_size, salt, vbmeta[at:at + 32], name.decode(), properties)
        if original != image_size or offset != align(original):
            raise BootImageError(f"avb: sizes disagree (footer {original}/{offset}, descriptor {image_size})")
        return avb

    def matches(self, image):
        return hashlib.sha256(self.salt + image[:self.image_size]).digest() == self.digest

    def seal(self, payload, partition_size):
        """Append vbmeta, padding and footer for a new payload. Salt and properties stay."""
        vbmeta = bytearray(self.vbmeta)
        struct.pack_into(">Q", vbmeta, self.descriptor, len(payload))
        at = self.descriptor + HASH_DESCRIPTOR.size + len(self.partition.encode()) + len(self.salt)
        vbmeta[at:at + 32] = hashlib.sha256(self.salt + payload).digest()
        room = partition_size - FOOTER.size - len(payload) - align(len(vbmeta))
        if len(payload) % PAGE or room < 0:
            raise BootImageError(f"image does not fit: {len(payload)} bytes of payload in {partition_size}")
        footer = FOOTER.pack(b"AVBf", *self.footer_version, len(payload), len(payload), len(vbmeta))
        return bytes(payload) + bytes(vbmeta) + b"\0" * (partition_size - FOOTER.size - len(payload) - len(vbmeta)) + footer


# --- boot image ----------------------------------------------------------------------------

@dataclass
class BootImage:
    kernel: bytes
    ramdisk: bytes
    second: bytes
    recovery_dtbo: bytes
    dtb: bytes
    kernel_addr: int
    ramdisk_addr: int
    second_addr: int
    tags_addr: int
    dtb_addr: int
    os_version: int
    name: bytes
    cmdline: str
    id: bytes = b""
    size: int = 0
    avb: Avb = field(default=None, repr=False)

    @classmethod
    def parse(cls, data):
        if len(data) < PAGE or data[:8] != MAGIC:
            raise BootImageError("not an Android boot image")
        (_, ksize, kaddr, rsize, raddr, ssize, saddr, tags, page, version, osver, name, cmdline, ident, extra,
         rdsize, rdoff, hsize, dsize, daddr) = HEADER.unpack_from(data)
        if version != 2 or page != PAGE or hsize != HEADER.size:
            raise BootImageError(f"unsupported header: version {version}, page size {page}, header size {hsize}")
        if any(extra):
            raise BootImageError("extra_cmdline is in use; no known hollywood image does that")
        if any(data[HEADER.size:PAGE]):
            raise BootImageError("unknown data after the header")
        parts, p = [], PAGE
        for size in (ksize, rsize, ssize, rdsize, dsize):
            if p + size > len(data):
                raise BootImageError("a section runs past the end of the image")
            if size and parts and size == rdsize and len(parts) == 3 and rdoff != p:
                raise BootImageError("recovery_dtbo offset does not match the layout")
            parts.append(bytes(data[p:p + size]))
            if any(data[p + size:align(p + size)]):
                raise BootImageError("section padding is not zero")
            p = align(p + size)
        return cls(*parts, kaddr, raddr, saddr, tags, daddr, osver, name,
                   cmdline.split(b"\0", 1)[0].decode("ascii"), ident, p, Avb.parse(data))

    def compute_id(self):
        sha = hashlib.sha1()
        for part in (self.kernel, self.ramdisk, self.second, self.recovery_dtbo, self.dtb):
            sha.update(part)
            sha.update(struct.pack("<I", len(part)))
        return sha.digest().ljust(32, b"\0")

    def payload(self):
        out = bytearray(PAGE)
        offsets = []
        for part in (self.kernel, self.ramdisk, self.second, self.recovery_dtbo, self.dtb):
            offsets.append(len(out))
            out += part
            out += b"\0" * (-len(out) % PAGE)
        HEADER.pack_into(out, 0, MAGIC, len(self.kernel), self.kernel_addr, len(self.ramdisk), self.ramdisk_addr,
                         len(self.second), self.second_addr, self.tags_addr, PAGE, 2, self.os_version, self.name,
                         self.cmdline.encode("ascii"), self.compute_id(), b"", len(self.recovery_dtbo),
                         offsets[3] if self.recovery_dtbo else 0, HEADER.size, len(self.dtb), self.dtb_addr)
        return bytes(out)

    def pack(self, partition_size=PARTITION_SIZE):
        return self.avb.seal(self.payload(), partition_size)


def verify(data):
    """Return a list of problems; empty means the image is consistent."""
    try:
        image = BootImage.parse(data)
        problems = []
        if image.id != image.compute_id():
            problems.append("boot id does not match the sections")
        if image.avb.image_size != image.size:
            problems.append(f"avb covers {image.avb.image_size} bytes, the image has {image.size}")
        if not image.avb.matches(data):
            problems.append("avb hash does not match")
        if image.avb.partition != "boot":
            problems.append(f"avb descriptor is for partition {image.avb.partition!r}")
        if len(data) != PARTITION_SIZE:
            problems.append(f"file is {len(data)} bytes, the partition has {PARTITION_SIZE}")
        problems += check_kernel(image.kernel)
        problems += check_cmdline(image.cmdline)
        split_dtbs(image.dtb)
        if "init" not in {e.name for e in read_cpio(unzip_ramdisk(image.ramdisk))}:
            problems.append("ramdisk has no /init")
        return problems
    except (BootImageError, UnicodeDecodeError, struct.error) as e:
        return [str(e)]


def check_kernel(kernel):
    if kernel[56:60] != b"ARM\x64":
        return ["kernel is not a raw arm64 Image (compressed kernels are not used on hollywood)"]
    return []


def check_new_dtbs(old, new):
    """The stock dtbo partition is applied on top, so the base DTBs have to stay compatible."""
    problems = []
    before = [describe_dtb(d) for d in split_dtbs(old)]
    after = [describe_dtb(d) for d in split_dtbs(new)]
    for d in after:
        if "qcom,kona" not in d["compatible"]:
            problems.append(f"{d['model']!r} is not a kona device tree")
        if not d["symbols"]:
            problems.append(f"{d['model']!r} has no __symbols__; the stock overlays cannot be applied")
    have = {(*d["msm_id"], *d["board_id"]) for d in after}
    for d in before:
        if (*d["msm_id"], *d["board_id"]) not in have:
            problems.append(f"no replacement for {d['model']!r} (msm-id {d['msm_id']})")
    return problems


def write_new(path, data, inputs=()):
    """Write atomically, and never over one of the inputs."""
    path = pathlib.Path(path).resolve()
    if any(path == pathlib.Path(i).resolve() for i in inputs):
        raise BootImageError(f"{path} is an input; choose another output")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return path


# --- commands ------------------------------------------------------------------------------

def summary(data):
    image = BootImage.parse(data)
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "file_size": len(data),
        "payload_size": image.size,
        "header": {"version": 2, "page_size": PAGE, "os_version": image.os_version,
                   "kernel_addr": image.kernel_addr, "ramdisk_addr": image.ramdisk_addr,
                   "second_addr": image.second_addr, "tags_addr": image.tags_addr, "dtb_addr": image.dtb_addr},
        "sections": {n: len(getattr(image, n)) for n in ("kernel", "ramdisk", "second", "recovery_dtbo", "dtb")},
        "boot_id": image.id[:20].hex(),
        "cmdline": image.cmdline,
        "avb": {"partition": image.avb.partition, "image_size": image.avb.image_size, "salt": image.avb.salt.hex(),
                "digest": image.avb.digest.hex(), "properties": image.avb.properties},
        "dtbs": [describe_dtb(d) for d in split_dtbs(image.dtb)],
    }


def cmd_unpack(a):
    data = a.image.read_bytes()
    image = BootImage.parse(data)
    a.dir.mkdir(parents=True, exist_ok=True)
    files = {"kernel": image.kernel, "ramdisk.cpio.gz": image.ramdisk, "ramdisk.cpio": unzip_ramdisk(image.ramdisk),
             "vbmeta.img": image.avb.vbmeta, "header.json": json.dumps(summary(data), indent=2).encode() + b"\n"}
    for name in ("second", "recovery_dtbo"):
        if getattr(image, name):
            files[name] = getattr(image, name)
    for i, dtb in enumerate(split_dtbs(image.dtb)):
        files[f"dtb-{i}.dtb"] = dtb
    for name, content in files.items():
        write_new(a.dir / name, content, [a.image])
        print(f"{a.dir / name} ({len(content)} bytes)")
    return 0


def repack(template, kernel=None, dtbs=None, ramdisk=None, edit_ramdisk=None, cmdline_add=(), cmdline_remove=()):
    """Return a new image built from `template` (bytes) with some parts replaced."""
    problems = verify(template)
    if problems:
        raise BootImageError("template is not usable: " + "; ".join(problems))
    image = BootImage.parse(template)
    changes = {}
    if kernel is not None:
        problems += check_kernel(kernel)
        changes["kernel"] = kernel
    if dtbs is not None:
        problems += check_new_dtbs(image.dtb, dtbs)
        changes["dtb"] = dtbs
    if ramdisk is not None:
        changes["ramdisk"] = ramdisk
    if edit_ramdisk is not None:
        entries = read_cpio(unzip_ramdisk(changes.get("ramdisk", image.ramdisk)))
        changes["ramdisk"] = zip_ramdisk(edit_ramdisk(entries))
    changes["cmdline"] = edit_cmdline(image.cmdline, cmdline_add, cmdline_remove)
    problems += check_cmdline(changes["cmdline"])
    if problems:
        raise BootImageError("; ".join(problems))
    out = replace(image, **changes).pack(len(template))
    problems = verify(out)
    if problems:
        raise BootImageError("internal error, output does not verify: " + "; ".join(problems))
    return out


def ramdisk_editor(add, remove, rename):
    def edit(entries):
        entries = list(entries)
        for name in remove:
            if not any(e.name == name for e in entries):
                raise BootImageError(f"ramdisk: {name} not found")
            entries = [e for e in entries if e.name != name]
        for spec in rename:
            old, _, new = spec.partition(":")
            match = [e for e in entries if e.name == old]
            if not match or not new:
                raise BootImageError(f"ramdisk: cannot rename {spec}")
            match[0].name = new
        for spec in add:
            source, name, mode = spec.rsplit(":", 2)
            entry = Entry(name, 0o100000 | int(mode, 8), pathlib.Path(source).read_bytes())
            entries = [e for e in entries if e.name != name] + [entry]
        return entries
    return edit if add or remove or rename else None


def cmd_repack(a):
    template = a.template.read_bytes()
    out = repack(
        template,
        kernel=a.kernel.read_bytes() if a.kernel else None,
        dtbs=b"".join(p.read_bytes() for p in a.dtb) if a.dtb else None,
        ramdisk=a.ramdisk.read_bytes() if a.ramdisk else None,
        edit_ramdisk=ramdisk_editor(a.add, a.remove, a.rename),
        cmdline_add=a.cmdline_add, cmdline_remove=a.cmdline_remove)
    path = write_new(a.out, out, [a.template, *filter(None, [a.kernel, a.ramdisk]), *a.dtb])
    print(f"{path} ({len(out)} bytes) sha256={hashlib.sha256(out).hexdigest()}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("info", "verify", "ls", "cat", "unpack"):
        p = sub.add_parser(name)
        p.add_argument("image", type=pathlib.Path)
        if name == "cat":
            p.add_argument("name")
        if name == "unpack":
            p.add_argument("dir", type=pathlib.Path)
    p = sub.add_parser("repack")
    p.add_argument("template", type=pathlib.Path)
    p.add_argument("out", type=pathlib.Path)
    p.add_argument("--kernel", type=pathlib.Path, help="raw arm64 Image")
    p.add_argument("--dtb", type=pathlib.Path, action="append", default=[], help="repeat for each DTB")
    p.add_argument("--ramdisk", type=pathlib.Path, help="gzip newc archive")
    p.add_argument("--add", action="append", default=[], metavar="FILE:NAME:MODE")
    p.add_argument("--remove", action="append", default=[], metavar="NAME")
    p.add_argument("--rename", action="append", default=[], metavar="OLD:NEW")
    p.add_argument("--cmdline-add", action="append", default=[], metavar="TOKEN")
    p.add_argument("--cmdline-remove", action="append", default=[], metavar="KEY")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "info":
            print(json.dumps(summary(a.image.read_bytes()), indent=2))
        elif a.cmd == "verify":
            problems = verify(a.image.read_bytes())
            print("\n".join(problems) or f"{a.image}: ok")
            return 1 if problems else 0
        elif a.cmd in ("ls", "cat"):
            entries = read_cpio(unzip_ramdisk(BootImage.parse(a.image.read_bytes()).ramdisk))
            if a.cmd == "ls":
                for e in entries:
                    print(f"{e.mode:06o} {e.uid:5d} {e.gid:5d} {len(e.data):10d} {e.name}")
                return 0
            match = [e for e in entries if e.name == a.name]
            if not match:
                raise BootImageError(f"{a.name} is not in the ramdisk")
            sys.stdout.buffer.write(match[0].data)
        elif a.cmd == "unpack":
            return cmd_unpack(a)
        else:
            return cmd_repack(a)
    except (BootImageError, OSError, ValueError) as e:
        print(f"bootimg: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
