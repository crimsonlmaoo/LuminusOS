#!/usr/bin/env python3
"""Create the local-only fork.md brief from FORK_TEMPLATE.md.

Fills the template's placeholders with your headset and machine details and writes
fork.md in the repository root. Offline: the only program it runs is `git check-ignore`,
and fork.md (plus a backup under artifacts/ with --force) is the only file it writes.

SAFETY: it refuses to write unless git ignores fork.md, refuses to replace an existing
fork.md without --force, and masks the headset serial in everything it prints. Only
fork.md itself contains the full serial.

Usage:
  python -u -X utf8 tools\\bootstrap_fork.py --serial <SERIAL> --stock-build <BUILD> --dry-run
  python -u -X utf8 tools\\bootstrap_fork.py --serial <SERIAL> --stock-build <BUILD>
"""
from __future__ import annotations

import argparse
import datetime
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE_NAME = "FORK_TEMPLATE.md"
OUTPUT_NAME = "fork.md"
BACKUP_DIR = "artifacts/fork-backups"
EXPECTED_CODENAME = "hollywood"

# Template token -> argparse destination. Any other <...> text in the template is prose.
PLACEHOLDERS = {
    "<WORKSPACE>": "workspace",
    "<SERIAL>": "serial",
    "<CODENAME>": "codename",
    "<STOCK_BUILD>": "stock_build",
    "<PLATFORM_TOOLS>": "platform_tools",
    "<you>": "github_user",
    "<custom-os>": "repo_name",
}

SERIAL_RE = re.compile(r"[A-Za-z0-9._:-]{4,64}")
UNSAFE_VALUE_RE = re.compile(r"[\x00-\x1f\x7f<>|`]")
TEMPLATE_ONLY_RE = re.compile(
    r"<!-- template-only:start -->.*?<!-- template-only:end -->\n*", re.DOTALL)

BANNER = """\
# Custom Quest 2 OS — local fork brief

> **Local-only and gitignored. Never commit or share this file:** it contains your headset
> serial and private paths. Generated from `FORK_TEMPLATE.md` by `tools/bootstrap_fork.py`;
> edit it by hand from here on.

"""

CHECKLIST = """\
Next steps:
  [ ] Fill in the "Current state" list in section 0 of fork.md, and any placeholder left above.
  [ ] Read the safety invariants (section 3) and AGENTS.md before touching the headset.
  [ ] python -u -X utf8 hzos.py doctor
  [ ] python -u -X utf8 hzos.py validate
  [ ] git status --short   (fork.md must NOT be listed; never `git add -f` it)
  [ ] Point git at your own repository (section 6).
  [ ] Single device operator only: compare the running build with the one in fork.md."""


def mask_serial(serial: str) -> str:
    """Keep the last four characters of a long serial; hide a short one completely."""
    return "*" * (len(serial) - 4) + serial[-4:] if len(serial) > 8 else "*" * len(serial)


def redact(text: str, serial: str | None) -> str:
    return text.replace(serial, mask_serial(serial)) if serial else text


def value_problems(values: dict[str, str | None]) -> list[str]:
    """Reject values that would break the Markdown or commands. Never echoes a value."""
    problems = []
    for token, value in values.items():
        if value is None:
            continue
        option = "--" + PLACEHOLDERS[token].replace("_", "-")
        if token == "<SERIAL>" and not SERIAL_RE.fullmatch(value):
            problems.append(f"{option} must be 4-64 letters, digits or . _ : -")
        elif not value.strip() or UNSAFE_VALUE_RE.search(value):
            problems.append(f"{option} must be non-empty without control characters or < > | `")
    return problems


def render(template: str, values: dict[str, str | None]) -> tuple[str, list[str]]:
    """Return (fork.md text, placeholders left unfilled)."""
    body = TEMPLATE_ONLY_RE.sub("", template)
    unfilled = [t for t in PLACEHOLDERS if values.get(t) is None and t in body]
    token_re = re.compile("|".join(map(re.escape, PLACEHOLDERS)))
    # One pass with a function: Windows path backslashes and token-like values stay literal.
    body = token_re.sub(lambda m: values.get(m.group()) or m.group(), body)
    return BANNER + body, unfilled


def ignore_problem(root: pathlib.Path, rel: str) -> str | None:
    """Explain why rel is not safely ignored, or None. git reports tracked files as not ignored."""
    try:
        r = subprocess.run(["git", "check-ignore", "-q", "--", rel], cwd=str(root),
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"cannot verify that {rel} is gitignored: {e}"
    if r.returncode == 0:
        return None
    if r.returncode == 1:
        return f"{rel} is tracked or not gitignored; untrack it and restore the .gitignore rule"
    return f"cannot verify that {rel} is gitignored (is this a git checkout?): {r.stderr.strip()}"


def write_blockers(root: pathlib.Path, force: bool) -> list[str]:
    out = root / OUTPUT_NAME
    blockers = []
    problem = ignore_problem(root, OUTPUT_NAME)
    if problem:
        blockers.append(problem)
    if out.is_symlink() or (out.exists() and not out.is_file()):
        blockers.append(f"{OUTPUT_NAME} exists but is not a regular file")
    elif out.exists() and not force:
        blockers.append(f"{OUTPUT_NAME} already exists; use --force to replace it (a backup is kept)")
    return blockers


def back_up(root: pathlib.Path) -> str:
    """Copy the current fork.md, the only copy of its hand-written state, under artifacts/."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    rel = f"{BACKUP_DIR}/{stamp}/{OUTPUT_NAME}"
    problem = ignore_problem(root, rel)
    if problem:
        raise OSError(f"no safe backup location: {problem}")
    dest = root / rel
    dest.parent.mkdir(parents=True)
    dest.write_bytes((root / OUTPUT_NAME).read_bytes())
    return rel


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Create the local-only, gitignored fork.md from FORK_TEMPLATE.md.",
        epilog="Omitted values keep their placeholder in fork.md and are listed in the output.")
    ap.add_argument("--serial", help="headset serial as shown by `adb devices` (masked in output)")
    ap.add_argument("--stock-build", help="stock OS version/build on your headset")
    ap.add_argument("--workspace", help="workspace path (default: this repository's root)")
    ap.add_argument("--codename", default=EXPECTED_CODENAME, help="device codename (default: %(default)s)")
    ap.add_argument("--platform-tools", help="directory containing adb and fastboot")
    ap.add_argument("--github-user", help="GitHub account or organisation that owns your fork")
    ap.add_argument("--repo-name", help="GitHub repository name of your fork")
    ap.add_argument("--force", action="store_true",
                    help=f"replace an existing fork.md after copying it to {BACKUP_DIR}/")
    ap.add_argument("--dry-run", "--stdout", dest="dry_run", action="store_true",
                    help="print the result with the serial masked and write nothing")
    return ap


def main(argv: list[str] | None = None, root: pathlib.Path = ROOT) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.workspace is None:
        args.workspace = str(root)
    values = {token: getattr(args, dest) for token, dest in PLACEHOLDERS.items()}
    problems = value_problems(values)
    if problems:
        ap.error("; ".join(problems))

    def say(text: str, stream=None) -> None:
        print(redact(text, args.serial), file=stream or sys.stdout)

    try:
        template = (root / TEMPLATE_NAME).read_text(encoding="utf-8")
    except OSError as e:
        say(f"ERROR: cannot read {TEMPLATE_NAME}: {e}", sys.stderr)
        return 1
    text, unfilled = render(template, values)
    blockers = write_blockers(root, args.force)

    # A dry run keeps stdout to the rendered brief; everything else goes to stderr.
    info = sys.stderr if args.dry_run else sys.stdout
    if args.dry_run:
        say(text)
        for blocker in blockers:
            say(f"NOTE: a real run would refuse: {blocker}", info)
    elif blockers:
        for blocker in blockers:
            say(f"ERROR: {blocker}", sys.stderr)
        return 1
    else:
        out = root / OUTPUT_NAME
        try:
            if out.exists():
                say(f"Backed up the old {OUTPUT_NAME} to {back_up(root)}")
            with open(out, "w" if args.force else "x", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError as e:
            say(f"ERROR: could not write {OUTPUT_NAME}: {e}", sys.stderr)
            return 1

    say("Dry run: nothing written." if args.dry_run else f"Wrote {root / OUTPUT_NAME} (gitignored)", info)
    for token, value in values.items():
        if value is not None:
            say(f"  {token:<17} {value}", info)
    if unfilled:
        say(f"Left unfilled: {', '.join(unfilled)}", info)
    if args.codename != EXPECTED_CODENAME:
        say(f"WARNING: this tree only supports {EXPECTED_CODENAME}; its boot images, kernel and "
            "device steps do not apply to another codename.", info)
    say(CHECKLIST, info)
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
