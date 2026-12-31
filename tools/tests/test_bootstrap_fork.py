import contextlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bootstrap_fork  # noqa: E402

SERIAL = "FAKESERIAL0042"  # made up
MASKED = "**********0042"
TEMPLATE = """\
<!-- template-only:start -->
# Template
Contains no serials.
<!-- template-only:end -->

Workspace <WORKSPACE> on <CODENAME>, build <STOCK_BUILD>, tools <PLATFORM_TOOLS>.
adb -s <SERIAL> reboot; fastboot -s <SERIAL> boot <diagnostic-boot.img>
https://github.com/<you>/<custom-os>.git
"""
FULL_ARGS = [
    "--serial", SERIAL, "--stock-build", "v0 build 123", "--workspace", r"X:\new\1fork",
    "--platform-tools", r"X:\platform-tools", "--github-user", "someone", "--repo-name", "my-os",
]


class RenderTests(unittest.TestCase):
    def test_mask_serial(self):
        self.assertEqual(bootstrap_fork.mask_serial(SERIAL), MASKED)
        self.assertEqual(bootstrap_fork.mask_serial("ABCD1234"), "********")

    def test_missing_values_keep_placeholder_and_are_reported(self):
        text, unfilled = bootstrap_fork.render(TEMPLATE, {"<SERIAL>": SERIAL, "<CODENAME>": "hollywood"})
        self.assertIn("build <STOCK_BUILD>", text)
        self.assertEqual(
            unfilled, ["<WORKSPACE>", "<STOCK_BUILD>", "<PLATFORM_TOOLS>", "<you>", "<custom-os>"])

    def test_substitution_is_single_pass(self):
        text, _ = bootstrap_fork.render("<WORKSPACE>", {"<WORKSPACE>": "<SERIAL>", "<SERIAL>": SERIAL})
        self.assertNotIn(SERIAL, text)


class RealRepoTests(unittest.TestCase):
    """Read-only checks against the tracked template and .gitignore."""

    def setUp(self):
        self.template = (bootstrap_fork.ROOT / "FORK_TEMPLATE.md").read_text(encoding="utf-8")

    def test_template_and_tool_agree_on_placeholders(self):
        body = bootstrap_fork.TEMPLATE_ONLY_RE.sub("", self.template)
        for token in bootstrap_fork.PLACEHOLDERS:
            self.assertIn(token, body)
        self.assertLessEqual(set(re.findall(r"<[A-Z][A-Z_]*>", body)), set(bootstrap_fork.PLACEHOLDERS))

    def test_template_renders_completely(self):
        text, unfilled = bootstrap_fork.render(
            self.template, {token: "value" for token in bootstrap_fork.PLACEHOLDERS})
        self.assertEqual(unfilled, [])
        self.assertNotIn("template-only", text)
        self.assertIn("## 3. Safety invariants", text)

    def test_fork_md_and_backups_are_ignored(self):
        if not (bootstrap_fork.ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        for rel in ("fork.md", bootstrap_fork.BACKUP_DIR + "/stamp/fork.md"):
            self.assertIsNone(bootstrap_fork.ignore_problem(bootstrap_fork.ROOT, rel))


@unittest.skipUnless(shutil.which("git"), "git not found")
class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        # Ignore the caller's git hooks environment and personal/global ignore rules.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", XDG_CONFIG_HOME=self.td.name)
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.root = Path(self.td.name) / "repo"
        self.root.mkdir()
        (self.root / "FORK_TEMPLATE.md").write_text(TEMPLATE, encoding="utf-8")
        (self.root / ".gitignore").write_text("fork.md\n/artifacts/\n", encoding="utf-8")
        self.git("init", "-q")
        self.fork = self.root / "fork.md"

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, timeout=30)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = bootstrap_fork.main(list(args), root=self.root)
            except SystemExit as e:
                rc = e.code
        self.assertNotIn(SERIAL, out.getvalue() + err.getvalue())
        return rc, out.getvalue(), err.getvalue()

    def files(self):
        return sorted(p.name for p in self.root.iterdir() if p.name != ".git")

    def test_writes_filled_brief(self):
        rc, out, _ = self.run_main(*FULL_ARGS)
        self.assertEqual(rc, 0)
        text = self.fork.read_text(encoding="utf-8")
        self.assertIn(r"Workspace X:\new\1fork on hollywood, build v0 build 123, tools X:\platform-tools.", text)
        self.assertIn(f"adb -s {SERIAL} reboot; fastboot -s {SERIAL} boot <diagnostic-boot.img>", text)
        self.assertIn("https://github.com/someone/my-os.git", text)
        self.assertNotIn("Contains no serials", text)
        self.assertIn("Never commit", text)
        self.assertIn(MASKED, out)
        self.assertIn("Next steps:", out)
        self.assertNotIn("Left unfilled", out)
        self.assertEqual(self.files(), [".gitignore", "FORK_TEMPLATE.md", "fork.md"])

    def test_workspace_defaults_to_repo_root(self):
        self.assertEqual(self.run_main("--serial", SERIAL)[0], 0)
        self.assertIn(f"Workspace {self.root} on", self.fork.read_text(encoding="utf-8"))

    def test_refuses_existing_without_force(self):
        self.fork.write_text("hand-written state", encoding="utf-8")
        rc, _, err = self.run_main(*FULL_ARGS)
        self.assertEqual(rc, 1)
        self.assertIn("--force", err)
        self.assertEqual(self.fork.read_text(encoding="utf-8"), "hand-written state")

    def test_force_replaces_and_keeps_backup(self):
        self.fork.write_text("hand-written state", encoding="utf-8")
        self.assertEqual(self.run_main(*FULL_ARGS, "--force")[0], 0)
        self.assertIn(SERIAL, self.fork.read_text(encoding="utf-8"))
        backups = list((self.root / "artifacts").rglob("fork.md"))
        self.assertEqual([b.read_text(encoding="utf-8") for b in backups], ["hand-written state"])

    def test_dry_run_and_stdout_write_nothing(self):
        for flag in ("--dry-run", "--stdout"):
            with self.subTest(flag=flag):
                rc, out, err = self.run_main(*FULL_ARGS, flag)
                self.assertEqual(rc, 0)
                self.assertIn(f"adb -s {MASKED} reboot", out)
                self.assertNotIn("Next steps:", out)
                self.assertIn("nothing written", err)
                self.assertEqual(self.files(), [".gitignore", "FORK_TEMPLATE.md"])

    def test_dry_run_leaves_existing_brief_even_with_force(self):
        self.fork.write_text("hand-written state", encoding="utf-8")
        self.assertIn("would refuse", self.run_main(*FULL_ARGS, "--dry-run")[2])
        self.assertEqual(self.run_main(*FULL_ARGS, "--dry-run", "--force")[0], 0)
        self.assertEqual(self.fork.read_text(encoding="utf-8"), "hand-written state")
        self.assertFalse((self.root / "artifacts").exists())

    def test_refuses_when_not_ignored(self):
        (self.root / ".gitignore").write_text("", encoding="utf-8")
        rc, _, err = self.run_main(*FULL_ARGS, "--force")
        self.assertEqual(rc, 1)
        self.assertIn("not gitignored", err)
        self.assertFalse(self.fork.exists())

    def test_refuses_when_tracked_despite_ignore_rule(self):
        self.fork.write_text("tracked", encoding="utf-8")
        self.git("add", "-f", "fork.md")
        self.assertEqual(self.run_main(*FULL_ARGS, "--force")[0], 1)
        self.assertEqual(self.fork.read_text(encoding="utf-8"), "tracked")

    def test_refuses_when_ignore_state_cannot_be_checked(self):
        with mock.patch.object(bootstrap_fork.subprocess, "run", side_effect=FileNotFoundError("git")):
            rc, _, err = self.run_main(*FULL_ARGS)
        self.assertEqual(rc, 1)
        self.assertIn("cannot verify", err)
        self.assertFalse(self.fork.exists())

    def test_rejects_unsafe_values_without_echoing_them(self):
        for args in (["--serial", SERIAL + ";reboot"], ["--serial", ""], ["--stock-build", "a|b"],
                     ["--workspace", "a\nb"]):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(*args)[0], 2)
                self.assertFalse(self.fork.exists())

    def test_warns_about_other_codename(self):
        self.assertIn("WARNING", self.run_main(*FULL_ARGS, "--codename", "otherdevice")[1])


if __name__ == "__main__":
    unittest.main()
