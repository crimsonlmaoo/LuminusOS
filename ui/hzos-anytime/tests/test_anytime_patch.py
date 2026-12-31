"""Offline regression check for the optional SpatialMediaManager guard."""
from __future__ import annotations

import hashlib
import pathlib
import sys
import unittest
import zipfile

MODULE = pathlib.Path(__file__).resolve().parents[1]
REPO = MODULE.parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(REPO / "ui" / "v71-port"))
import dex_patch  # noqa: E402
import patch_anytime_host as hostpatch  # noqa: E402

SOURCE = REPO / "artifacts" / "v71-ui" / "51203760112800150" / "files" / "system_ext" / "priv-app" / "SystemUX" / "SystemUX.apk"
SOURCE_SHA256 = "0ace71fd132366b140f006fd5a6d6839d8432be58283da5d945da93770ded7bf"


class AnytimePatchTests(unittest.TestCase):
    def test_gsi_compatibility_guards_cover_optional_and_privileged_calls(self):
        if not SOURCE.is_file():
            self.skipTest("pinned v71 extraction not present")
        self.assertEqual(hashlib.sha256(SOURCE.read_bytes()).hexdigest(), SOURCE_SHA256)
        with zipfile.ZipFile(SOURCE) as archive:
            dex = bytearray(archive.read("classes2.dex"))

        note = hostpatch.guard_optional_spatial_media_manager(dex)
        self.assertIn("SpatialMediaManager is absent", note)
        media_note = hostpatch.disable_privileged_media_session_listener(dex)
        self.assertIn("paired cleanup", media_note)
        parsed = dex_patch.Dex(bytes(dex))
        method = parsed.find_methods(
            hostpatch.NUX_TOAST, "<init>", hostpatch.NUX_TOAST_CTOR_PROTO
        )[0]
        insns = method[3] + 16
        words = lambda pc, count: tuple(
            int.from_bytes(dex[insns + pc * 2 + 2 * i:insns + pc * 2 + 2 * i + 2], "little")
            for i in range(count)
        )
        self.assertEqual(words(0x3D, 3), (0x0139, 0x0014, 0x0000))
        self.assertEqual(0x3D + words(0x3D, 2)[1], 0x51)
        self.assertEqual(words(0x51, 1), (0x000E,))

        manager = parsed.find_methods(hostpatch.MEDIA_NOTIF_MANAGER, "<init>", "")[0]
        manager_insns = manager[3] + 16
        manager_call = manager_insns + 0x3A * 2
        self.assertEqual(tuple(int.from_bytes(dex[manager_call + i:manager_call + i + 2], "little")
                                for i in (0, 2, 4)), (0, 0, 0))

        destroy = parsed.find_methods(hostpatch.ANYTIME_APP, "destroy", "()V")[0]
        destroy_call = destroy[3] + 16 + 0x272 * 2
        self.assertEqual(tuple(int.from_bytes(dex[destroy_call + i:destroy_call + i + 2], "little")
                                for i in (0, 2, 4)), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
