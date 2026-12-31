"""Offline checks for the v71 panel host.

PanelWire.java is compiled with the local JDK and its output is fed to the parser inside v71's own
libpanelappsdk.so, emulated with unicorn. That proves the message framing against the real code without
a headset. Tests skip when the ignored v71 extraction, a JDK, unicorn or pyelftools is missing.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

HOST = pathlib.Path(__file__).resolve().parents[1]
REPO = HOST.parents[1]
sys.path.insert(0, str(HOST))
import build  # noqa: E402
import patch_panel_host as host  # noqa: E402

WIRE = REPO / "ui" / "hzos-shell" / "src" / "org" / "hzos" / "shell" / "PanelWire.java"
COOKIE = "com.oculus.panelapp.library.LibraryStandalonePanelApp"
HARNESS = """
package org.hzos.shell;
import java.util.*;
class WireHarness {
    public static void main(String[] args) {
        byte[] batch = PanelWire.encode(Arrays.asList("foreground",
            PanelWire.layeredInput("#main", 0.25f, 0.75f, PanelWire.BUTTON_TOUCH | PanelWire.BUTTON_JOYSTICK_MOVE,
                PanelWire.FLAGS_INSIDE, 0f, -4f),
            PanelWire.deepLink("org.hzos.shell", "/storage"),
            PanelWire.keyboardText("COOKIE", "two words"),
            PanelWire.keyboardCompose("COOKIE", "tw"),
            PanelWire.keyboardCommand("COOKIE", "BACKSPACE"),
            "background"));
        StringBuilder hex = new StringBuilder();
        for (byte b : batch) hex.append(String.format("%02x", b));
        System.out.println(hex);
        PanelWire.Reader reader = new PanelWire.Reader();
        List<String> seen = new ArrayList<>();
        byte[] reply = "configure 3 1 2 3 4 5\\0layerResize #main 1427 892 1 0\\0nop\\0".getBytes();
        for (int i = 0; i < reply.length; i += 7) {
            byte[] part = Arrays.copyOfRange(reply, i, Math.min(reply.length, i + 7));
            seen.addAll(reader.feed(part, part.length));
        }
        System.out.println(String.join("|", seen));
        System.out.println(PanelWire.endsReply("nop") + " " + PanelWire.endsReply("quitAndHide") + " "
            + PanelWire.endsReply("layerVisibility #main 1") + " "
            + PanelWire.argument("keyboard open C InputType password", 2));
    }
}
""".replace("COOKIE", COOKIE)


def source_apk(name: str) -> pathlib.Path:
    path = build.UI_ROOT / "files" / build.TARGETS[name]["source"]
    if not path.is_file():
        raise unittest.SkipTest("v71 extraction not present")
    return path


class PanelAppSdk:
    """Runs functions of v71's libpanelappsdk.so. Addresses belong to the hash checked below."""

    SHA256 = "9c45f802677cd2fc9b26d7ae59040581b500376dc340be23bd07ccfc40251f52"
    CONTEXT_INIT, CONTEXT_NEXT = 0x123E4, 0x123F0
    # MessageChannelImpl vtable entries
    LAYERED_INPUT, TEXT, COMPOSE, COMMAND, DEEP_LINK = 0xE1A4, 0xE644, 0xF32C, 0xF744, 0xFB5C
    CHANNEL, STACK, HEAP, TLS, RETURN = 0x200000, 0x300000, 0x400000, 0x500000, 0x600000

    def __init__(self, blob: bytes):
        import io
        import unicorn
        from elftools.elf.elffile import ELFFile
        from unicorn import arm64_const as arm
        self.arm = arm
        self.uc = uc = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        elf = ELFFile(io.BytesIO(blob))
        uc.mem_map(0, 0x30000)
        for segment in elf.iter_segments():
            if segment["p_type"] == "PT_LOAD":
                uc.mem_write(segment["p_vaddr"], segment.data())
        for base in (self.CHANNEL, self.STACK, self.HEAP, self.TLS, self.RETURN):
            uc.mem_map(base, 0x40000)
        uc.reg_write(arm.UC_ARM64_REG_TPIDR_EL0, self.TLS)
        uc.reg_write(arm.UC_ARM64_REG_CPACR_EL1, 3 << 20)
        # Point every PLT slot at its own address in the import page.
        symbols = elf.get_section_by_name(".dynsym")
        self.imports = {}
        uc.mem_map(0x700000, 0x10000)
        for index, rel in enumerate(elf.get_section_by_name(".rela.plt").iter_relocations()):
            address = 0x700000 + 16 * index
            uc.mem_write(rel["r_offset"], struct.pack("<Q", address))
            uc.mem_write(address, struct.pack("<I", 0xD65F03C0))  # ret
            self.imports[address] = symbols.get_symbol(rel["r_info_sym"]).name
        uc.hook_add(unicorn.UC_HOOK_CODE, self._import, begin=0x700000, end=0x710000)
        self.heap = self.HEAP

    def reg(self, index: int) -> int:
        return self.uc.reg_read(self.arm.UC_ARM64_REG_X0 + index)

    def text(self, address: int) -> str:
        data = bytes(self.uc.mem_read(address, 0x400))
        return data[:data.index(0)].decode()

    def _import(self, _uc, address, _size, _user):
        name = self.imports[address]
        a, b, c = self.reg(0), self.reg(1), self.reg(2)
        read, write = self.uc.mem_read, self.uc.mem_write
        result = a
        if name in ("strlen", "__strlen_chk"):
            result = len(self.text(a))
        elif name in ("memmove", "memcpy"):
            write(a, bytes(read(b, c)))
        elif name == "memset":
            write(a, bytes([b & 0xFF]) * c)
        elif name == "memchr":
            at = bytes(read(a, c)).find(b & 0xFF)
            result = a + at if at >= 0 else 0
        elif name == "memcmp":
            result = 0 if read(a, c) == read(b, c) else 1
        elif name == "strcpy":
            write(a, self.text(b).encode() + b"\0")
        elif name == "strncpy":
            write(a, self.text(b).encode()[:c].ljust(c, b"\0"))
        elif name == "malloc":
            result, self.heap = self.heap, self.heap + (a + 31 & ~15)
        elif name == "free":
            pass
        elif name == "sscanf":
            result = self._sscanf(self.text(a), self.text(b))
        else:
            raise AssertionError(f"unexpected call to {name}")
        self.uc.reg_write(self.arm.UC_ARM64_REG_X0, result & 0xFFFFFFFFFFFFFFFF)

    def _sscanf(self, value: str, template: str) -> int:
        if template != "layeredInput %128s %f %f %lli %lli %f %f %f %zn":
            raise AssertionError(template)
        words = value.split()
        if words[0] != "layeredInput" or len(words) != 9:
            return 0
        stack = self.uc.reg_read(self.arm.UC_ARM64_REG_SP)
        targets = [self.reg(i) for i in range(2, 8)]
        targets += struct.unpack("<3Q", self.uc.mem_read(stack, 24))
        for target, word, kind in zip(targets, words[1:], "sffqqfff"):
            data = word.encode() + b"\0" if kind == "s" else struct.pack(
                "<" + kind, int(word) if kind == "q" else float(word))
            self.uc.mem_write(target, data)
        self.uc.mem_write(targets[8], struct.pack("<Q", len(value)))
        return 8

    def call(self, function: int, *args: int, stack: tuple[int, ...] = ()) -> int:
        arm = self.arm
        sp = self.STACK + 0x30000
        self.uc.mem_write(sp, b"".join(struct.pack("<Q", value) for value in stack))
        self.uc.reg_write(arm.UC_ARM64_REG_SP, sp)
        for index, value in enumerate(args):
            self.uc.reg_write(arm.UC_ARM64_REG_X0 + index, value)
        self.uc.reg_write(arm.UC_ARM64_REG_LR, self.RETURN)
        self.uc.emu_start(function, self.RETURN, count=2_000_000)
        return self.reg(0) & 1

    def messages(self, batch: bytes):
        """Yields (type, parsed values) exactly as AndroidPanelApp::Frame would see them."""
        context, data = self.CHANNEL + 0x38, self.CHANNEL + 0x1000
        first, second = self.CHANNEL + 0x20000, self.CHANNEL + 0x21000
        self.uc.mem_write(data, batch + b"\xff")
        self.uc.mem_write(context, bytes(0x28))
        self.call(self.CONTEXT_INIT, context, data, len(batch))
        pairs = {5: self.TEXT, 7: self.COMPOSE, 8: self.COMMAND, 11: self.DEEP_LINK}
        while self.call(self.CONTEXT_NEXT, context):
            kind = struct.unpack("<I", self.uc.mem_read(context + 0x20, 4))[0]
            if kind == 3:
                slots = [second + 8 * i for i in range(7)]
                assert self.call(self.LAYERED_INPUT, self.CHANNEL, first, 0x80, *slots[:5],
                                 stack=tuple(slots[5:]))
                values = [struct.unpack("<" + k, self.uc.mem_read(slot, struct.calcsize(k)))[0]
                          for slot, k in zip(slots, "ffqqfff")]
                yield kind, (self.text(first), *values)
            elif kind in pairs:
                assert self.call(pairs[kind], self.CHANNEL, first, 0x80 if kind != 11 else 0x400, second, 0x400)
                yield kind, (self.text(first), self.text(second))
            else:
                yield kind, ()


class WireTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("javac") or not shutil.which("java"):
            raise unittest.SkipTest("no JDK")
        with tempfile.TemporaryDirectory(prefix="hzos-wire-") as temp:
            harness = pathlib.Path(temp) / "WireHarness.java"
            harness.write_text(HARNESS, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", temp, str(WIRE), str(harness)],
                           check=True, capture_output=True)
            out = subprocess.run(["java", "-cp", temp, "org.hzos.shell.WireHarness"], check=True,
                                 capture_output=True, text=True).stdout.splitlines()
        cls.batch, cls.replies, cls.misc = bytes.fromhex(out[0]), out[1], out[2]

    def test_reply_reader_joins_split_reads(self):
        self.assertEqual(self.replies, "configure 3 1 2 3 4 5|layerResize #main 1427 892 1 0|nop")
        self.assertEqual(self.misc, "true true false C")

    def test_v71_sdk_parses_our_messages(self):
        try:
            import elftools  # noqa: F401
            import unicorn  # noqa: F401
        except ImportError as error:
            raise unittest.SkipTest(str(error))
        with zipfile.ZipFile(source_apk("library")) as archive:
            blob = archive.read("lib/arm64-v8a/libpanelappsdk.so")
        self.assertEqual(hashlib.sha256(blob).hexdigest(), PanelAppSdk.SHA256)
        parsed = list(PanelAppSdk(blob).messages(self.batch))
        self.assertEqual(parsed, [
            (9, ()),
            (3, ("#main", 0.25, 0.75, 1 << 22 | 1 << 36, 3, 0.0, -4.0, 0.0)),
            (11, ("org.hzos.shell", "/storage")),
            (5, (COOKIE, "two words")),
            (7, (COOKIE, "tw")),
            (8, (COOKIE, "BACKSPACE")),
            (10, ()),
        ])


class PatchTest(unittest.TestCase):
    def test_local_library_provider_includes_quest_vr_activities(self):
        source = (HOST / "fallback-src" / "com" / "oculus" / "panelapp" / "library" /
                  "hosted" / "LocalLibraryProvider.java").read_text(encoding="utf-8")
        self.assertIn('new Intent(Intent.ACTION_MAIN).addCategory("com.oculus.intent.category.VR")', source)
        self.assertIn("addActivities(packageManager.queryIntentActivities(vr, 0), apps);", source)
        self.assertIn("new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)", source)
        self.assertIn('new Intent("com.oculus.vrshell.SHELL_MAIN")', source)

    def test_library_patches_apply_once(self):
        with zipfile.ZipFile(source_apk("library")) as archive:
            dex = bytearray(archive.read("classes2.dex"))
            params = archive.read(host.PARAMS_DEFAULTS)
        size = len(dex)
        host.skip_library_caller_check(dex)
        self.assertEqual(len(dex), size)
        with self.assertRaises(host.PatchError):
            host.skip_library_caller_check(dex)
        patched = host.enable_unknown_sources(params)
        self.assertTrue(patched.startswith(params))
        with self.assertRaises(host.PatchError):
            host.enable_unknown_sources(patched)

    def test_library_apps_uses_local_provider_and_unknown_sources_keeps_pm_scan(self):
        with zipfile.ZipFile(source_apk("library")) as archive:
            dex = bytearray(archive.read("classes2.dex"))
            manifest = archive.read("AndroidManifest.xml")
        original = host.dex_patch.Dex(bytes(dex))
        library_api = host._method_index(
            original, "Lcom/oculus/vrshell/util/library/LibraryApiUtil;", "getApplicationsBlocking",
            "(Landroid/content/Context;)Ljava/util/List;")
        unknown_source_caller = (
            "Lcom/oculus/vrshell/util/unknownsources/UnknownSourcesUtil$Companion;",
            "getUnknownSources", "(Landroid/content/Context;)Ljava/util/ArrayList;")
        self.assertEqual(len(host._invoke_sites(original, unknown_source_caller, library_api)), 1)
        original_site = host._invoke_sites(original, unknown_source_caller, library_api)[0][0]

        note = host.skip_unknown_sources_ocms_dedupe(dex)
        self.assertIn("PackageManager", note)
        changed_offsets = [i for i, (before, after) in enumerate(zip(original.data, dex)) if before != after]
        self.assertTrue(changed_offsets)
        self.assertTrue(all(original_site <= offset < original_site + 6 for offset in changed_offsets))
        patched = host.dex_patch.Dex(bytes(dex))
        empty_list = host._method_index(patched, "Ljava/util/Collections;", "emptyList", "()Ljava/util/List;")
        self.assertEqual(host._invoke_sites(patched, unknown_source_caller, library_api), [])
        self.assertEqual(len(host._invoke_sites(patched, unknown_source_caller, empty_list)), 1)
        with self.assertRaises(host.PatchError):
            host.skip_unknown_sources_ocms_dedupe(dex)

        hosted_manifest, _ = build.patch_manifest("library", manifest)
        strings, _pool_size = host.axml.parse_string_pool(hosted_manifest, 8)
        self.assertIn(host.LOCAL_LIBRARY_PROVIDER, strings)
        self.assertIn(host.LOCAL_LIBRARY_AUTHORITY, strings)

    def test_local_provider_dex_is_built_as_a_new_entry(self):
        output = REPO / "artifacts" / "hzos-panel-host" / "LibraryPanelApp-v71-hosted.apk"
        manifest_path = REPO / "artifacts" / "hzos-panel-host" / "build-manifest.json"
        self.assertTrue(output.is_file(), "build the hosted Library before running panel-host tests")
        record = json.loads(manifest_path.read_text(encoding="utf-8"))["library"]
        self.assertEqual(record["source_sha256"], build.TARGETS["library"]["sha256"])
        self.assertEqual(record["added_entries"], ["classes3.dex"])
        self.assertTrue(any("Quest VR" in patch for patch in record["patches"]))
        with zipfile.ZipFile(output) as archive:
            provider = host.dex_patch.Dex(archive.read("classes3.dex"))
            classes = provider.class_names()
            self.assertIn("Lcom/oculus/panelapp/library/hosted/LocalLibraryProvider;", classes)
            self.assertIn("Lcom/oculus/panelapp/library/hosted/LocalLibraryProvider$1;", classes)

    def test_settings_patches_apply_once(self):
        with zipfile.ZipFile(source_apk("settings")) as archive:
            original = archive.read("classes2.dex")
        dex = bytearray(original)
        host.skip_settings_caller_check(dex)
        host.skip_location_reset(dex)
        host.assume_no_lock_pattern(dex)
        self.assertEqual(len(host.stub_vrdevice_calls(dex)), len(host.VRDEVICE_CALLS))
        self.assertEqual(len(dex), len(original))
        # 4 bytes for the caller check, 2 for the location reset, 8 for the lock pattern and at most
        # 8 per brightness call
        changed = sum(a != b for a, b in zip(original, dex))
        self.assertLessEqual(changed, 4 + 2 + 8 + 8 * len(host.VRDEVICE_CALLS))
        for patch in (host.stub_vrdevice_calls, host.skip_location_reset, host.assume_no_lock_pattern):
            with self.assertRaises(host.PatchError):
                patch(dex)

    def test_lock_status_and_reauthentication_are_unchanged(self):
        with zipfile.ZipFile(source_apk("settings")) as archive:
            original = archive.read("classes2.dex")
        dex = bytearray(original)
        host.assume_no_lock_pattern(dex)
        parsed = host.dex_patch.Dex(original)
        at = host._insns(parsed, host.LOCKSCREEN_HELPER, "shouldUseLockPattern", "(Landroid/content/Context;)Z")
        self.assertEqual([i for i, (a, b) in enumerate(zip(original, dex)) if a != b and not at <= i < at + 8], [])

    def test_link_library_returns_without_a_broker(self):
        try:
            import unicorn
            from elftools.elf.elffile import ELFFile
            from unicorn import arm64_const as arm
        except ImportError as error:
            raise unittest.SkipTest(str(error))
        import io
        with zipfile.ZipFile(source_apk("settings")) as archive:
            original = archive.read(host.LINK_LIBRARY)
        patched = host.stub_link_library(original)
        with self.assertRaises(host.PatchError):
            host.stub_link_library(patched)

        elf = ELFFile(io.BytesIO(original))
        exports = {s.name[len(host.LINK_SYMBOL_PREFIX):]: (s["st_value"], s["st_size"])
                   for s in elf.get_section_by_name(".dynsym").iter_symbols()
                   if s.name.startswith(host.LINK_SYMBOL_PREFIX)}
        for name in ("shouldShowOculusLinkButton", "isOculusLinkBasicSessionConnected"):
            exports.pop(name)
        self.assertEqual(exports, host.LINK_ENTRY_POINTS)
        code = next(s for s in elf.iter_segments() if s["p_type"] == "PT_LOAD" and s["p_flags"] & 1)
        self.assertEqual((code["p_vaddr"], code["p_offset"]), (0, 0))
        allowed = {i for address, size in exports.values() for i in range(address, address + size)}
        self.assertEqual([i for i, (a, b) in enumerate(zip(original, patched)) if a != b and i not in allowed], [])

        # Run each entry point. Nothing outside the patched stubs is mapped as valid code.
        env, functions, new_string, done, stack = 0x100000, 0x101000, 0x102000, 0x103000, 0x108000
        for name in exports:
            uc = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
            uc.mem_map(0, 0x10000)
            for i in sorted(allowed):
                uc.mem_write(i, patched[i:i + 1])
            uc.mem_map(env, 0x10000)
            uc.mem_write(env, struct.pack("<Q", functions))
            uc.mem_write(functions + 167 * 8, struct.pack("<Q", new_string))  # JNIEnv->NewStringUTF
            uc.mem_write(new_string, struct.pack("<I", 0xD65F03C0))
            seen = []
            uc.hook_add(unicorn.UC_HOOK_CODE, lambda u, *_: seen.append(
                (u.reg_read(arm.UC_ARM64_REG_X0), bytes(u.mem_read(u.reg_read(arm.UC_ARM64_REG_X1), 1)))),
                begin=new_string, end=new_string)
            for register, value in ((arm.UC_ARM64_REG_X0, env), (arm.UC_ARM64_REG_X1, env),
                                    (arm.UC_ARM64_REG_LR, done), (arm.UC_ARM64_REG_SP, stack)):
                uc.reg_write(register, value)
            uc.emu_start(exports[name][0], done, count=20)
            self.assertEqual(uc.reg_read(arm.UC_ARM64_REG_PC), done, name)
            self.assertEqual(uc.reg_read(arm.UC_ARM64_REG_SP), stack, name)
            if name == "getPairingState":
                self.assertEqual(seen, [(env, b"\0")])
            else:
                self.assertEqual((uc.reg_read(arm.UC_ARM64_REG_X0), seen), (0, []), name)

    def test_missing_service_is_reported(self):
        with zipfile.ZipFile(source_apk("library")) as archive:
            manifest = archive.read("AndroidManifest.xml")
        with self.assertRaises(host.PatchError):
            host.require_host_permission(manifest, ("com.example.Missing",))


if __name__ == "__main__":
    unittest.main()
