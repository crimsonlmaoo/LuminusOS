"""Synthetic checks for the local UI staging helpers (no OTA or device required)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).with_name("extract_v71_ui.py")
SPEC = importlib.util.spec_from_file_location("extract_v71_ui_tested", SCRIPT)
assert SPEC and SPEC.loader
extractor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(extractor)


class UiStagingTests(unittest.TestCase):
    def test_component_routes_cover_named_stock_packages(self):
        cases = {
            "system/priv-app/OculusShell/OculusShell.apk": "vrshell",
            "product/app/VrGuardianService/VrGuardianService.apk": "guardian",
            "system_ext/priv-app/VrLockscreen/VrLockscreen.apk": "vrlockscreen",
            "vendor/app/VrRuntimeService/VrRuntimeService.apk": "vr-runtime",
            "system_ext/priv-app/SystemUI/SystemUI.apk": "systemui",
            "system/overlay/QuestSettingsOverlay.apk": "settings",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(extractor.component_for(path), expected)

    def test_apk_candidates_include_overlays_priv_apps_and_quest_names(self):
        self.assertTrue(extractor.is_ui_apk("system/overlay/QuestOverlay.apk"))
        self.assertTrue(extractor.is_ui_apk("system_ext/priv-app/SomeService/app.apk"))
        self.assertTrue(extractor.is_ui_apk("product/app/com.oculus.horizon/base.apk"))
        self.assertTrue(extractor.is_ui_apk("system/framework/framework-res.apk"))
        self.assertFalse(extractor.is_ui_apk("product/app/Calculator/Calculator.apk"))

    def test_external_asset_categories_include_all_sound_extensions(self):
        self.assertEqual(extractor.is_external_ui_asset("product/media/audio/ui/tick.ogg"), "audio")
        self.assertEqual(extractor.is_external_ui_asset("vendor/etc/audio/boot.caf"), "audio")
        self.assertEqual(extractor.is_external_ui_asset("system/fonts/Quest.ttf"), "font")
        self.assertEqual(extractor.is_external_ui_asset("product/media/bootanimation.zip"), "bootanimation")
        self.assertEqual(extractor.is_external_ui_asset("product/etc/environment/home.glb"), "environment_asset")

    def test_apk_assets_extract_icons_audio_and_models_but_skip_zip_traversal(self):
        with tempfile.TemporaryDirectory(prefix="hzos-v71-test-") as temp:
            root = Path(temp)
            apk = root / "test.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("res/drawable-xhdpi/icon.png", b"icon-bytes")
                archive.writestr("assets/audio/ui/click.ogg", b"audio-bytes")
                archive.writestr("assets/environment/home.glb", b"model-bytes")
                archive.writestr("assets/../escape.wav", b"unsafe")
            records = extractor.apk_assets(
                apk, "system/priv-app/OculusShell/OculusShell.apk", root / "out",
                "vrshell", "com.oculus.vrshell",
            )
            self.assertEqual({record["category"] for record in records},
                             {"icon_drawable", "audio_apk", "environment_asset"})
            self.assertTrue(all((root / "out" / record["staged_path"]).is_file() for record in records))
            self.assertFalse((root / "out" / "files" / "escape.wav").exists())

    def test_output_is_restricted_to_ignored_artifacts_root(self):
        allowed = extractor.REPO / "artifacts" / "v71-ui" / "synthetic"
        self.assertEqual(extractor.safe_output(allowed), allowed.resolve())
        with self.assertRaises(extractor.StageError):
            extractor.safe_output(extractor.REPO / "ui" / "v71-port")


if __name__ == "__main__":
    unittest.main(verbosity=2)
