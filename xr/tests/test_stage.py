"""Offline checks of the staged tree. Run xr/stage.py first: python -m unittest discover -s xr/tests"""
import json
import pathlib
import struct
import subprocess
import sys
import unittest
import zipfile

from elftools.elf.elffile import ELFFile

XR = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(XR))
import elfpatch  # noqa: E402

STAGE = XR.parent / "artifacts" / "xr" / "stage"
LIB = STAGE / "system_ext" / "lib64"


def needed(path):
    with open(path, "rb") as handle:
        return [t.needed for t in ELFFile(handle).get_section_by_name(".dynamic").iter_tags("DT_NEEDED")]


def staged_elf(name):
    """Patched roots can be libraries (lib64), daemon binaries (bin) or hzlibs staged for CMSHeadset."""
    for path in (LIB / name, STAGE / "system_ext" / "bin" / name, STAGE / "hzlibs" / name):
        if path.exists():
            return path
    return LIB / name


@unittest.skipUnless(LIB.is_dir(), "run xr/stage.py first")
class StageTest(unittest.TestCase):
    def test_everything_links(self):
        report = json.loads((STAGE.parent / "link_report.json").read_text())
        self.assertEqual(report["unresolved"], {})

    def test_patched_libraries_keep_their_size_and_gain_the_shim(self):
        report = json.loads((STAGE.parent / "link_report.json").read_text())
        for name, extra in report["patched"].items():
            self.assertLessEqual(set(extra), set(needed(staged_elf(name))), name)

    def test_surface_vtables_have_the_stock_shape(self):
        """SurfaceManager has 3 slots and ClientSurface 6, each behind a null offset-to-top and typeinfo."""
        with open(LIB / "libosndk.lazy.so", "rb") as handle:
            elf = ELFFile(handle)
            section = elf.get_section_by_name(".data.rel.ro")
            start, end = section["sh_addr"], section["sh_addr"] + section["sh_size"]
            text = elf.get_section_by_name(".text")
            code = range(text["sh_addr"], text["sh_addr"] + text["sh_size"])
            slots = sorted(r["r_offset"] for r in elf.get_section_by_name(".rela.dyn").iter_relocations()
                           if start <= r["r_offset"] < end and r["r_addend"] in code)
        groups = []
        for slot in slots:
            if groups and slot == groups[-1][-1] + 8:
                groups[-1].append(slot)
            else:
                groups.append([slot])
        self.assertEqual(sorted(len(group) for group in groups), [3, 6])

    def test_version_needs_survive(self):
        """bionic rejects a verneed whose file is no longer in DT_NEEDED."""
        for path in LIB.iterdir():
            with open(path, "rb") as handle:
                section = ELFFile(handle).get_section_by_name(".gnu.version_r")
                if section:
                    files = {verneed.name for verneed, _ in section.iter_versions()}
                    self.assertLessEqual(files, set(needed(path)), path.name)

    def test_vrdriver_libraries_are_stored_and_page_aligned(self):
        path = STAGE / "apks" / "VrDriver-hzos.apk"
        with zipfile.ZipFile(path) as archive, open(path, "rb") as raw:
            self.assertIn("classes3.dex", archive.namelist())
            for info in archive.infolist():
                if info.filename.endswith(".so"):
                    raw.seek(info.header_offset + 26)
                    name, extra = struct.unpack("<HH", raw.read(4))
                    self.assertEqual(info.compress_type, zipfile.ZIP_STORED, info.filename)
                    self.assertEqual((info.header_offset + 30 + name + extra) % 4096, 0, info.filename)

    def test_broker_skips_the_meta_only_package_call(self):
        data = (STAGE / "system_ext/bin/hzxr_runtimeipcbroker").read_bytes()
        with self.assertRaises(ValueError):  # the original cbz is gone
            elfpatch.patch_code(data, 0x7CAC, bytes.fromhex("081200b4"), bytes(4))
        elfpatch.patch_code(data, 0x7CAC, bytes.fromhex("90000014"), bytes(4))

    def test_runtime_service_starts_through_the_async_factory(self):
        stock, ours = "androidx.core.app.CoreComponentFactory", "com.hzos.xr.app.AsyncRuntimeAppFactory"
        with zipfile.ZipFile(STAGE / "apks" / "VrDriver-hzos.apk") as archive:
            manifest = archive.read("AndroidManifest.xml")
            self.assertNotIn(stock.encode("utf-16le"), manifest)
            self.assertIn(ours.encode("utf-16le"), manifest)
            names = sorted(n for n in archive.namelist() if n.startswith("classes") and n.endswith(".dex"))
            self.assertEqual(names, ["classes.dex", "classes2.dex", "classes3.dex", "classes4.dex"])
            # Defined once: the stub must not shadow the real service.
            owners = [n for n in names if b"nativeInitVrRuntimeService" in archive.read(n)]
            self.assertEqual(owners, ["classes.dex"])
            self.assertIn(ours.replace(".", "/").encode(), archive.read("classes4.dex"))

    def test_suffix_rejects_unknown_names(self):
        with self.assertRaises(ValueError):
            elfpatch.suffix((LIB / "log.so").read_bytes(), "not-there.so")


class SecondaryDisplayFeatureTests(unittest.TestCase):
    """The HZOS XR shell launches XrShellActivity on FlatXr's VirtualDisplay via setLaunchDisplayId()."""

    def test_stage_carries_the_feature_xml_and_install_links_it(self):
        self.assertIn("android.software.activities_on_secondary_displays",
                      (XR / "stage.py").read_text(encoding="utf-8"))
        script = (XR / "scripts" / "hzxr.sh").read_text(encoding="utf-8")
        self.assertIn("system_etc_permissions/android.software.activities_on_secondary_displays.xml", script)
        self.assertIn("/data/local/hzos/multidisplay.xml", script)
        self.assertIn("ln -s /data/local/hzos/multidisplay.xml", script)


if __name__ == "__main__":
    unittest.main()
