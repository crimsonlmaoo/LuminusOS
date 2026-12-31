"""Offline tests for bootimg.py, dtbo.py and assemble.py on synthetic images.

Set HZOS_STOCK_BOOT (and HZOS_STOCK_DTBO) to local dumps to also check that they are reproduced
bit for bit. The dumps are only read.
"""
import contextlib
import hashlib
import io
import os
import pathlib
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import assemble  # noqa: E402
import bootimg  # noqa: E402
import dtbo  # noqa: E402
from bootimg import BootImage, BootImageError, Entry  # noqa: E402


def fdt(model, msm=(356, 0x20001), board=(0, 0), symbols=True, compatible="qcom,kona"):
    strings, body = b"", struct.pack(">I", 1) + b"\0" * 4
    values = [("model", model.encode() + b"\0"), ("compatible", compatible.encode() + b"\0"),
              ("qcom,msm-id", struct.pack(f">{len(msm)}I", *msm)), ("qcom,board-id", struct.pack(">2I", *board))]
    for name, value in values:
        body += struct.pack(">III", 3, len(value), len(strings)) + value + b"\0" * (-len(value) % 4)
        strings += name.encode() + b"\0"
    if symbols:
        body += struct.pack(">I", 1) + b"__symbols__\0" + struct.pack(">I", 2)
    body += struct.pack(">II", 2, 9)
    size = 56 + len(body) + len(strings)
    return struct.pack(">10I", bootimg.FDT_MAGIC, size, 56, 56 + len(body), 40, 17, 16, 0, len(strings), len(body)) \
        + b"\0" * 16 + body + strings


def kernel(fill=b"k", size=5000):
    image = bytearray(fill * size)
    image[56:60] = b"ARM\x64"
    return bytes(image)


def vbmeta(partition=b"boot", salt=b"s" * 32):
    key, value = b"com.android.build.boot.os_version", b"14"
    prop = struct.pack(">QQ", len(key), len(value)) + key + b"\0" + value + b"\0"
    prop += b"\0" * (-len(prop) % 8)
    digest = bootimg.HASH_DESCRIPTOR.pack(0, b"sha256", len(partition), len(salt), 32, 0) + partition + salt + b"\0" * 32
    digest += b"\0" * (-len(digest) % 8)
    descriptors = struct.pack(">QQ", 2, len(digest)) + digest + struct.pack(">QQ", 0, len(prop)) + prop
    aux = descriptors + b"\0" * (-len(descriptors) % 64)
    n = len(descriptors)
    return bootimg.VBMETA_HEADER.pack(b"AVB0", 1, 0, 0, len(aux), 0, 0, 0, 0, 0, n, 0, n, 0, 0, n, 0, 0, 0,
                                      b"avbtool 1.2.0") + aux


def boot_image():
    meta = vbmeta()
    # Only the vbmeta blob matters here; pack() fills in sizes and hashes.
    stub = b"\0" * 4096 + meta
    stub += b"\0" * (8192 - 64 - len(stub)) + bootimg.FOOTER.pack(b"AVBf", 1, 0, 0, 0, len(meta))
    at = 4096
    fixed = bytearray(stub)
    struct.pack_into(">QQ", fixed, len(fixed) - 64 + 12, at, at)
    struct.pack_into(">Q", fixed, at + 256 + 16, at)
    ramdisk = bootimg.zip_ramdisk([
        Entry("init", 0o100750, b"stock init", ino=300000), Entry("system", 0o040755, ino=300001),
        Entry("system/x", 0o100640, b"abc", uid=1, gid=2, mtime=3, ino=300002)])
    dtbs = fdt("kona v2", (356, 0x20000)) + fdt("kona v2.1")
    return BootImage(kernel(), ramdisk, b"", b"", dtbs, 0x8000, 0x1000000, 0, 0x100, 0x1F00000, 469762474,
                     b"", "a=1 androidboot.hardware=hollywood", avb=bootimg.Avb.parse(bytes(fixed)))


class BootImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = boot_image().pack()

    def test_layout(self):
        """Check the raw bytes independently of the parser."""
        d = self.data
        self.assertEqual(len(d), 83886080)
        ksize, _, rsize = struct.unpack_from("<III", d, 8)
        dsize = struct.unpack_from("<I", d, 1648)[0]
        ramdisk = 4096 + (ksize + 4095) // 4096 * 4096
        tree = ramdisk + (rsize + 4095) // 4096 * 4096
        end = tree + (dsize + 4095) // 4096 * 4096
        sha = hashlib.sha1()
        for start, size in ((4096, ksize), (ramdisk, rsize), (0, 0), (0, 0), (tree, dsize)):
            sha.update(d[start:start + size] + struct.pack("<I", size))
        self.assertEqual(d[576:608], sha.digest() + b"\0" * 12)
        self.assertEqual(struct.unpack_from(">4sIIQQQ", d, len(d) - 64)[:5], (b"AVBf", 1, 0, end, end))
        self.assertEqual(d[end:end + 4], b"AVB0")
        self.assertIn(hashlib.sha256(b"s" * 32 + d[:end]).digest(), d[end:end + 1024])

    def test_roundtrip(self):
        self.assertEqual(bootimg.verify(self.data), [])
        self.assertEqual(BootImage.parse(self.data).pack(), self.data)
        self.assertEqual(bootimg.repack(self.data), self.data)

    def test_verify_finds_damage(self):
        for offset, expected in ((4096 + 100, ["boot id does not match the sections", "avb hash does not match"]),
                                 (580, ["boot id does not match the sections", "avb hash does not match"]),
                                 (64, ["avb hash does not match"])):
            bad = bytearray(self.data)
            bad[offset] ^= 1
            self.assertEqual(bootimg.verify(bytes(bad)), expected)
        self.assertTrue(bootimg.verify(self.data[:-4096]))
        self.assertTrue(bootimg.verify(b"ANDROID!"))

    def test_repack_changes_only_what_was_asked(self):
        out = bootimg.repack(self.data, kernel=kernel(b"n", 9001),
                             edit_ramdisk=bootimg.ramdisk_editor([], [], ["system/x:system/y"]),
                             cmdline_add=["enforcing=0", "a=2"])
        self.assertEqual(bootimg.verify(self.data), [])
        old, new = BootImage.parse(self.data), BootImage.parse(out)
        self.assertEqual(len(out), len(self.data))
        self.assertEqual(new.cmdline, "a=2 androidboot.hardware=hollywood enforcing=0")
        self.assertEqual(new.kernel, kernel(b"n", 9001))
        self.assertEqual((new.dtb, new.avb.salt, new.avb.properties, new.kernel_addr, new.os_version),
                         (old.dtb, old.avb.salt, old.avb.properties, old.kernel_addr, old.os_version))
        self.assertNotEqual(new.id, old.id)
        self.assertNotEqual(new.avb.digest, old.avb.digest)

    def test_cmdline_guard(self):
        ok = "androidboot.hardware=hollywood"
        self.assertEqual(bootimg.check_cmdline(ok), [])
        for bad in ("quiet", ok + " x=1 x=2", ok + " androidboot.verifiedbootstate=green",
                    ok + " androidboot.vbmeta.device_state=locked", ok + " " + "y" * 481, ok + " é"):
            self.assertTrue(bootimg.check_cmdline(bad), bad)
        self.assertEqual(bootimg.check_cmdline(ok + " " + "y" * 480), [])  # 511 bytes
        with self.assertRaises(BootImageError):
            bootimg.repack(self.data, cmdline_add=["androidboot.veritymode=enforcing"])

    def test_rejected_inputs(self):
        with self.assertRaisesRegex(BootImageError, "raw arm64"):
            bootimg.repack(self.data, kernel=b"\x1f\x8b" * 100)
        with self.assertRaisesRegex(BootImageError, "gzip"):
            bootimg.repack(self.data, ramdisk=b"\x02\x21\x4c\x18" * 10)
        with self.assertRaisesRegex(BootImageError, "__symbols__"):
            bootimg.repack(self.data, dtbs=fdt("a", (356, 0x20000), symbols=False) + fdt("b"))
        with self.assertRaisesRegex(BootImageError, "no replacement"):
            bootimg.repack(self.data, dtbs=fdt("only one"))
        with self.assertRaisesRegex(BootImageError, "does not fit"):
            bootimg.repack(self.data, kernel=kernel(size=83886080))
        signed = bytearray(self.data)
        struct.pack_into(">I", signed, BootImage.parse(self.data).size + 28, 1)
        self.assertIn("signed", bootimg.verify(bytes(signed))[0])

    def test_cpio(self):
        entries = bootimg.read_cpio(bootimg.unzip_ramdisk(BootImage.parse(self.data).ramdisk))
        self.assertEqual((entries[2].uid, entries[2].gid, entries[2].mtime, entries[2].ino), (1, 2, 3, 300002))
        self.assertEqual(bootimg.read_cpio(bootimg.write_cpio(entries)), entries)
        with self.assertRaisesRegex(BootImageError, "no directory entry"):
            bootimg.write_cpio([Entry("a/b", 0o100644)])
        with self.assertRaisesRegex(BootImageError, "duplicate"):
            bootimg.write_cpio([Entry("a", 0o100644), Entry("a", 0o100644)])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            tmp = pathlib.Path(tmp)
            (tmp / "in.img").write_bytes(self.data)
            self.assertEqual(bootimg.main(["unpack", str(tmp / "in.img"), str(tmp / "d")]), 0)
            self.assertEqual((tmp / "d" / "kernel").read_bytes(), kernel())
            args = ["repack", str(tmp / "in.img"), str(tmp / "out.img")]
            for part in ("--dtb", str(tmp / "d" / "dtb-0.dtb")), ("--dtb", str(tmp / "d" / "dtb-1.dtb")), \
                    ("--ramdisk", str(tmp / "d" / "ramdisk.cpio.gz")), ("--kernel", str(tmp / "d" / "kernel")):
                args += part
            self.assertEqual(bootimg.main(args), 0)
            self.assertEqual((tmp / "out.img").read_bytes(), self.data)
            self.assertEqual(bootimg.main(["repack", str(tmp / "in.img"), str(tmp / "in.img")]), 1)
            self.assertEqual((tmp / "in.img").read_bytes(), self.data)

    @unittest.skipUnless(os.environ.get("HZOS_STOCK_BOOT"), "HZOS_STOCK_BOOT is not set")
    def test_stock_image(self):
        data = pathlib.Path(os.environ["HZOS_STOCK_BOOT"]).read_bytes()
        self.assertEqual(bootimg.verify(data), [])
        self.assertEqual(BootImage.parse(data).pack(), data)


class DtboTest(unittest.TestCase):
    def test_roundtrip(self):
        overlays = [fdt("P", board=(64, 14)), fdt("DVT", board=(64, 17))]
        data = dtbo.build(overlays)
        self.assertEqual(struct.unpack_from(">8I", data), (0xD7B7AB1E, len(data), 32, 32, 2, 32, 4096, 0))
        self.assertEqual(dtbo.parse(data), overlays)
        with self.assertRaisesRegex(BootImageError, "duplicate"):
            dtbo.build([overlays[0]] * 2)
        with self.assertRaises(BootImageError):
            dtbo.parse(data[:-1])
        with self.assertRaises(BootImageError):
            dtbo.build([b"junk"])

    @unittest.skipUnless(os.environ.get("HZOS_STOCK_DTBO"), "HZOS_STOCK_DTBO is not set")
    def test_stock_image(self):
        data = pathlib.Path(os.environ["HZOS_STOCK_DTBO"]).read_bytes()
        rebuilt = dtbo.build(dtbo.parse(data))
        self.assertEqual(rebuilt, data[:len(rebuilt)])


class AssembleTest(unittest.TestCase):
    def shim_stub(self, directory):
        # ELF64, machine 183, no program headers: enough for check_elf().
        elf = bytearray(64)
        elf[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<H", elf, 18, 183)
        path = pathlib.Path(directory) / "shim"
        path.write_bytes(elf)
        return path

    def test_hzos_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            stock = boot_image()
            (tmp / "stock.img").write_bytes(stock.pack())
            donor_ramdisk = bootimg.zip_ramdisk([Entry("init", 0o100750, b"i")] + [
                Entry(n, 0o100644, n.encode()) for n in (
                    "claude-vendor-plat-pub.cil", "claude-vendor-sepolicy.cil", "claude-libfmq-stock.so",
                    "claude-trackingservice-patched")])
            (tmp / "donor.img").write_bytes(bootimg.replace(stock, ramdisk=donor_ramdisk).pack())
            kernel_dir = tmp / "kernel"
            (kernel_dir / "dtbs").mkdir(parents=True)
            (kernel_dir / "Image").write_bytes(kernel(b"z"))
            (kernel_dir / "dtbs" / "a.dtb").write_bytes(fdt("new v2", (356, 0x20000)))
            (kernel_dir / "dtbs" / "b.dtb").write_bytes(fdt("new v2.1"))
            image, manifest = assemble.assemble(
                "hzos", tmp / "stock.img", tmp / "donor.img", init=self.shim_stub(tmp), kernel_dir=kernel_dir,
                overrides={"sensors": "shim", "deadman_sec": "300"})
            self.assertEqual(bootimg.verify(image), [])
            files = {e.name: e for e in bootimg.read_cpio(bootimg.unzip_ramdisk(BootImage.parse(image).ramdisk))}
            self.assertEqual(files["init.real"].data, b"stock init")
            self.assertEqual(files["init"].mode, 0o100750)
            self.assertIn(b"\nsensors=shim\n", files["etc/hzos/boot.cfg"].data)
            self.assertIn(b"deadman_sec=300\n", files["etc/hzos/boot.cfg"].data)
            self.assertEqual(files["etc/hzos/payload/vendor_sepolicy.cil"].data, b"claude-vendor-sepolicy.cil")
            self.assertNotIn("etc/hzos/payload/apex-setup", files)
            for name in ("etc/hzos/boot.cfg", "etc/hzos/overlay.cfg", "etc/hzos/payload/empty-vintf.xml"):
                self.assertNotIn(b"\r", files[name].data)
            self.assertEqual(manifest["config"]["apex_helper"], "0")
            self.assertIn("androidboot.selinux=permissive", manifest["cmdline"])
            with self.assertRaisesRegex(BootImageError, "stock image"):
                (tmp / "again.img").write_bytes(image)
                assemble.assemble("hzos", tmp / "again.img", tmp / "donor.img", init=self.shim_stub(tmp))
            with self.assertRaisesRegex(BootImageError, "--donor"):
                assemble.assemble("hzos", tmp / "stock.img", init=self.shim_stub(tmp))

    def test_profiles_are_consistent(self):
        settings = assemble.known_settings()
        for path in assemble.PROFILES.glob("*/profile.json"):
            spec = assemble.json.loads(path.read_text(encoding="utf-8"))
            text = "\n[]\n".join((assemble.PROFILES / p).read_text(encoding="utf-8") for p in spec["overlay"])
            assemble.check_overlay(text, set(spec["payload"]), settings)
            assemble.make_config((path.parent / "boot.cfg").read_text(encoding="utf-8"), {}, settings)

    def test_bad_settings(self):
        settings = assemble.known_settings()
        for overrides in ({"sensors": "none"}, {"nope": "1"}, {"deadman_sec": "-1"}, {"target_dm": ""}):
            with self.assertRaises(BootImageError):
                assemble.make_config("sensors=stub\n", overrides, settings)
        for text in ("explode /x y", "bind gone /x", "[sensors=maybe]", "[sensors=stub", "drop-service /x"):
            with self.assertRaises(BootImageError):
                assemble.check_overlay(text, set(), settings)


if __name__ == "__main__":
    unittest.main()
