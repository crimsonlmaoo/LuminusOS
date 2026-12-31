"""Offline tests for the kernel scripts. HZOS_KERNEL_TREE=<Linux checkout> adds a check of the
fragments against the real Kconfig files."""
import contextlib
import io
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

KERNEL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KERNEL / "scripts"))
import check_config as cc  # noqa: E402
import check_modules as cm  # noqa: E402

FRAGMENTS = sorted((KERNEL / "configs").glob("*.config"))


class CheckConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.write("Kconfig", 'config FOO\n\tbool "Foo"\n\nmenuconfig BAR\n\ttristate\nconfig NAME\n\tstring "n"\n'
                              'config COUNT\n\tint "c"\nconfig DEF\n\tdef_bool y\n')
        self.write("include/linux/a.h", "#ifdef CONFIG_FOO\n#endif\n#if defined(CONFIG_BAR_MODULE)\n#endif\n")
        self.write("arch/arm64/include/asm/b.h", "int CONFIG_FOOBAR;\n")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cc.main([str(a) for a in argv])
        return code, out.getvalue()

    def test_symbols(self):
        good = self.write("good", '# text\nCONFIG_FOO=y\nCONFIG_BAR=m\nCONFIG_NAME="x"\nCONFIG_COUNT=3\n# CONFIG_DEF is not set\n')
        self.assertEqual(self.run_main("symbols", "--tree", self.root, good)[0], 0)
        bad = self.write("bad", "CONFIG_FOO=m\nCONFIG_NOPE=y\nCONFIG_COUNT=y\nCONFIG_BAR=y\nCONFIG_BAR=y\n")
        code, out = self.run_main("symbols", "--tree", self.root, bad)
        self.assertEqual(code, 1)
        self.assertIn("4 problem(s)", out)
        for text in ("CONFIG_NOPE is not defined", "CONFIG_FOO=m does not fit", "CONFIG_BAR is listed twice"):
            self.assertIn(text, out)
        for broken in ("CONFIG_FOO y\n", "# CONFIG_FOO is off\n"):
            self.assertEqual(self.run_main("symbols", "--tree", self.root, self.write("x", broken))[0], 2)

    def test_applied(self):
        config = self.write(".config", "CONFIG_FOO=y\n# CONFIG_BAR is not set\nCONFIG_COUNT=3\n")
        first = self.write("first", "CONFIG_FOO=y\nCONFIG_COUNT=2\n# CONFIG_DEF is not set\n")
        second = self.write("second", "CONFIG_COUNT=3\n")
        self.assertEqual(self.run_main("applied", "--config", config, first, second)[0], 0)
        self.assertEqual(self.run_main("applied", "--config", config, first)[0], 1)

    def test_kmi(self):
        base = self.write("base", "CONFIG_COUNT=1\n")
        new = self.write("new", "CONFIG_COUNT=2\nCONFIG_FOO=y\nCONFIG_BAR=y\n")
        code, out = self.run_main("kmi", "--tree", self.root, "--base", base, "--new", new)
        self.assertEqual(code, 0)
        self.assertIn("3 symbol(s) differ, 2 referenced", out)
        self.assertIn("REVIEW CONFIG_FOO include/linux/a.h:1\n", out)
        self.assertIn("REVIEW CONFIG_BAR include/linux/a.h:3\n", out)
        self.assertIn("ok     CONFIG_COUNT", out)


class CheckModulesTest(unittest.TestCase):
    def module(self, versions, magic):
        names = b"\0__versions\0.modinfo\0.shstrtab\0"
        data = [b"", b"".join(struct.pack("<Q56s", crc, n.encode()) for n, crc in versions.items()),
                b"license=GPL\0vermagic=" + magic.encode() + b"\0", names]
        body, headers = b"", b""
        for name, blob in zip((b"", b"__versions", b".modinfo", b".shstrtab"), data):
            headers += struct.pack("<IIQQQQIIQQ", names.index(name + b"\0") if name else 0, 1, 0, 0, 64 + len(body),
                                   len(blob), 0, 0, 1, 0)
            body += blob
        elf = bytearray(64)
        elf[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<Q", elf, 40, 64 + len(body))
        struct.pack_into("<HHH", elf, 58, 64, 4, 3)
        return bytes(elf) + body + headers

    def test_check(self):
        flags = cm.expected_flags("CONFIG_SMP=y\nCONFIG_PREEMPT=y\nCONFIG_MODULE_UNLOAD=y\nCONFIG_MODVERSIONS=y")
        self.assertEqual(flags, "SMP preempt mod_unload modversions aarch64")
        symvers = cm.read_symvers("0x00000001\ta\tvmlinux\tEXPORT_SYMBOL\n0xffffffff\tb\tvmlinux\tEXPORT_SYMBOL\n")
        crcs, magic = cm.read_module(self.module({"a": 1, "b": 0xFFFFFFFF}, "4.19.1-stock " + flags))
        self.assertEqual(cm.check(crcs, magic, symvers, flags), [])
        crcs, magic = cm.read_module(self.module({"a": 2, "c": 1}, "4.19.1 SMP aarch64"))
        self.assertEqual(len(cm.check(crcs, magic, symvers, flags)), 3)
        self.assertEqual(cm.check({}, "", symvers, None), ["has no symbol versions"])


class FilesTest(unittest.TestCase):
    def test_fragments_parse(self):
        self.assertEqual([p.name for p in FRAGMENTS], ["hzos-debug.config", "hzos.config"])
        for path in FRAGMENTS:
            keys = [k for k, _ in cc.parse_fragment(path)]
            self.assertEqual(len(keys), len(set(keys)), path)

    def test_pins(self):
        text = (KERNEL / "kernel.env").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^KERNEL_COMMIT=[0-9a-f]{40}$")
        # build.ps1 reads the same file with this pattern.
        for line in text.splitlines():
            self.assertTrue(line.startswith("#") or re.match(r'^\w+=("[^"$`]*"|[^\s"$`]*)$', line), line)

    def test_shell_syntax(self):
        # On Windows "bash" may be the WSL launcher, which cannot open C:\ paths; use Git's.
        git = shutil.which("git")
        bash = shutil.which("bash") if os.name != "nt" else None
        if git and os.name == "nt":
            candidates = [p / "bin" / "bash.exe" for p in pathlib.Path(git).resolve().parents]
            bash = next((str(c) for c in candidates if c.is_file()), None)
        if not bash:
            self.skipTest("no bash")
        script = KERNEL / "scripts" / "build.sh"
        self.assertNotIn(b"\r", script.read_bytes())
        r = subprocess.run([bash, "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(shutil.which("powershell"), "no PowerShell")
    def test_powershell_syntax(self):
        script = KERNEL / "scripts" / "build.ps1"
        command = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                   f"'{script}', [ref]$null, [ref]$e); $e | ForEach-Object {{ $_.Message }}; exit $e.Count")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    @unittest.skipUnless(os.environ.get("HZOS_KERNEL_TREE"), "HZOS_KERNEL_TREE is not set")
    def test_fragments_against_tree(self):
        self.assertEqual(cc.check_symbols(cc.scan_kconfig(os.environ["HZOS_KERNEL_TREE"]), FRAGMENTS), [])


if __name__ == "__main__":
    unittest.main()
