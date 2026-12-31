#!/usr/bin/env python3
"""Offline synthetic fixture tests for ui_inventory.py."""
from __future__ import annotations

import pathlib
import json
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import ui_inventory
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "port"))
import extract_ui_assets


def make_apk(path: pathlib.Path, manifest: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", manifest.encode("utf-8"))
        archive.writestr("classes.dex", b"synthetic fixture")


class UiInventoryTests(unittest.TestCase):
    def test_inventory_finds_apks_overlays_and_ui_assets(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hzos-ui-test-") as temp_name:
            root = pathlib.Path(temp_name)
            make_apk(root / "system_ext/priv-app/VrShell/VrShell.apk", """
                <manifest xmlns:android="http://schemas.android.com/apk/res/android"
                    package="com.oculus.vrshell">
                    <uses-sdk android:minSdkVersion="29" android:targetSdkVersion="34" />
                    <uses-permission android:name="android.permission.INTERNET" />
                    <application><activity android:name=".Home" /></application>
                </manifest>
            """)
            make_apk(root / "product/overlay/QuestTheme.apk", """
                <manifest xmlns:android="http://schemas.android.com/apk/res/android"
                    package="org.hzos.overlay.quest">
                    <overlay android:targetPackage="android" android:isStatic="true" android:priority="1" />
                </manifest>
            """)
            media = root / "product/media"
            media.mkdir(parents=True)
            (media / "bootanimation.zip").write_bytes(b"fake zip marker")
            fonts = root / "system/fonts"
            fonts.mkdir(parents=True)
            (fonts / "HeadsetUI.ttf").write_bytes(b"font fixture")
            audio = root / "product/media/audio/ui"
            audio.mkdir(parents=True)
            (audio / "focus.ogg").write_bytes(b"audio fixture")

            inventory = ui_inventory.build_inventory([root])
            by_path = {item["path"]: item for item in inventory["items"]}
            self.assertIn("system_ext/priv-app/VrShell/VrShell.apk", by_path)
            shell = by_path["system_ext/priv-app/VrShell/VrShell.apk"]
            self.assertEqual("com.oculus.vrshell", shell["package"])
            self.assertIn("android.permission.INTERNET", shell["permissions"])
            self.assertEqual("29", shell["min_sdk"])
            self.assertEqual("34", shell["target_sdk"])
            self.assertEqual(["com.oculus.vrshell.Home"], shell["activities"])
            self.assertEqual("overlay", by_path["product/overlay/QuestTheme.apk"]["kind"])
            self.assertEqual("android", by_path["product/overlay/QuestTheme.apk"]["target_package"])
            self.assertEqual("bootanimation", by_path["product/media/bootanimation.zip"]["kind"])
            self.assertEqual("font", by_path["system/fonts/HeadsetUI.ttf"]["kind"])
            self.assertEqual("audio", by_path["product/media/audio/ui/focus.ogg"]["kind"])

            map_path = pathlib.Path(__file__).resolve().parents[2] / "port" / "component-map.json"
            component_map = json.loads(map_path.read_text(encoding="utf-8"))
            plan = extract_ui_assets.build_plan(inventory, component_map, "quest2-v71",
                                                root / "staged-no-audio", include_audio=False)
            self.assertEqual({"bootanimation", "font"}, {entry["kind"] for entry in plan["staged_assets"]})
            audio_plan = extract_ui_assets.build_plan(inventory, component_map, "quest2-v71",
                                                      root / "staged-with-audio", include_audio=True)
            self.assertEqual({"bootanimation", "font", "audio"},
                             {entry["kind"] for entry in audio_plan["staged_assets"]})

    def test_component_routes_are_reported_for_known_packages(self) -> None:
        map_path = pathlib.Path(__file__).resolve().parents[2] / "port" / "component-map.json"
        component_map = json.loads(map_path.read_text(encoding="utf-8"))
        decisions = extract_ui_assets.summarize_routes([
            {"kind": "apk", "path": "system_ext/priv-app/VrShell/VrShell.apk",
             "package": "com.oculus.vrshell"},
            {"kind": "apk", "path": "system_ext/priv-app/SystemDriver/SystemDriver.apk",
             "package": "com.oculus.systemdriver"},
            {"kind": "overlay", "path": "product/overlay/Theme.apk",
             "package": "org.hzos.overlay.theme", "target_package": "android"},
        ], component_map)
        self.assertEqual(["reimplement_in_hzos_shell", "horizon_compat", "overlay"],
                         [decision["route"] for decision in decisions])

    def test_non_ui_apk_is_filtered(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hzos-ui-test-") as temp_name:
            root = pathlib.Path(temp_name)
            make_apk(root / "system/app/Calculator/Calculator.apk", """
                <manifest xmlns:android="http://schemas.android.com/apk/res/android"
                    package="com.example.calculator"><application /></manifest>
            """)
            self.assertEqual([], ui_inventory.scan_root(root))


if __name__ == "__main__":
    unittest.main()
