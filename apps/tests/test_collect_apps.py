import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collect_apps  # noqa: E402


def make_apk(path: Path, with_manifest: bool = True, abi: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        if with_manifest:
            zf.writestr("AndroidManifest.xml", b"not-a-real-axml")
        zf.writestr("classes.dex", b"dex\n035\0")
        if abi:
            zf.writestr(f"lib/{abi}/libfoo.so", b"\x7fELF")


class CollectAppsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name) / "root"
        make_apk(self.root / "product" / "priv-app" / "OculusShell" / "OculusShell.apk", abi="arm64-v8a")
        make_apk(self.root / "system" / "app" / "Calculator" / "Calculator.apk")
        make_apk(self.root / "system" / "app" / "Broken" / "Broken.apk", with_manifest=False)
        (self.root / "system" / "app" / "NotAnApp").mkdir(parents=True)
        (self.root / "system" / "app" / "NotAnApp" / "readme.txt").write_text("x", encoding="utf-8")

    def tearDown(self):
        self.td.cleanup()

    def test_scan_classifies_and_finds_abis(self):
        apps = collect_apps.scan_root(self.root, None, None)
        self.assertEqual(len(apps), 3)
        oculus = next(a for a in apps if a["file_name"] == "OculusShell.apk")
        self.assertTrue(oculus["horizon"])
        self.assertTrue(oculus["privileged"])
        self.assertEqual(oculus["partition"], "product")
        self.assertEqual(oculus["abis"], ["arm64-v8a"])
        self.assertIsNone(oculus["package"])  # fake manifest is unparseable and stem is not a package

    def test_include_exclude(self):
        apps = collect_apps.scan_root(self.root, None, __import__("re").compile("Oculus"))
        self.assertEqual([a["file_name"] for a in apps], ["Broken.apk", "Calculator.apk"])

    def test_stage_and_manifest_via_main(self):
        dest = Path(self.td.name) / "staged"
        manifest = Path(self.td.name) / "manifest.json"
        rc = collect_apps.main([
            "--root", str(self.root), "--stage", "--dest", str(dest),
            "--manifest-out", str(manifest), "--exclude", "Oculus",
        ])
        self.assertEqual(rc, 0)
        self.assertTrue((dest / "system" / "app" / "Calculator" / "Calculator.apk").is_file())
        self.assertFalse((dest / "product" / "priv-app" / "OculusShell" / "OculusShell.apk").exists())
        data = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "hzos.apps.collection.v1")
        self.assertEqual(data["counts"]["total"], 2)
        self.assertEqual(data["counts"]["staged"], 2)

    def test_merge_inventory(self):
        apps = collect_apps.scan_root(self.root, None, None)
        inv = Path(self.td.name) / "inv.json"
        inv.write_text(json.dumps({"apks": [
            {"path": "system/app/Calculator/Calculator.apk", "package": "com.example.calc"},
            {"path": "system/app/Broken/Broken.apk", "package": "com.example.broken"},
        ]}), encoding="utf-8")
        filled = collect_apps.merge_inventory(apps, inv)
        self.assertEqual(filled, 2)
        calc = next(a for a in apps if a["file_name"] == "Calculator.apk")
        self.assertEqual(calc["package"], "com.example.calc")


if __name__ == "__main__":
    unittest.main()
