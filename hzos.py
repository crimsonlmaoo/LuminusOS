#!/usr/bin/env python3
"""HZOS offline workspace CLI.

Base-coding phase helper: doctor, validate, status. This script never talks to a headset,
never invokes adb/fastboot, and never downloads anything. All commands are offline.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent
IGNORED_DIRS = {
    ".git", "artifacts", "out", "build", "build_tmp", "__pycache__", ".venv",
    "node_modules", ".gradle", ".idea", ".vscode", "downloads", "extracted",
    "proprietary",
}

def _android_sdk_path() -> pathlib.Path:
    configured = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    if configured:
        return pathlib.Path(configured).expanduser()
    if os.name == "nt":
        local_app_data = pathlib.Path(os.environ.get("LOCALAPPDATA", pathlib.Path.home() / "AppData" / "Local"))
        return local_app_data / "Android" / "Sdk"
    return pathlib.Path.home() / "Android" / "Sdk"


def _android_ndk_path(sdk: pathlib.Path) -> pathlib.Path | None:
    configured = os.environ.get("ANDROID_NDK_HOME") or os.environ.get("ANDROID_NDK_ROOT")
    if configured:
        return pathlib.Path(configured).expanduser()
    ndk_root = sdk / "ndk"
    candidates = sorted((path for path in ndk_root.iterdir() if path.is_dir()), reverse=True) if ndk_root.is_dir() else []
    return candidates[0] if candidates else None


_SDK = _android_sdk_path()
_PAYLOAD_DUMPER = shutil.which("payload-dumper-go") or shutil.which("payload-dumper-go.exe")
REFERENCE_PATHS: dict[str, pathlib.Path | None] = {
    "kernel source (set LUMINUS_KERNEL_SOURCE)": pathlib.Path(os.environ["LUMINUS_KERNEL_SOURCE"]).expanduser()
    if os.environ.get("LUMINUS_KERNEL_SOURCE") else None,
    "upstream port repo (set LUMINUS_UPSTREAM_PORT)": pathlib.Path(os.environ["LUMINUS_UPSTREAM_PORT"]).expanduser()
    if os.environ.get("LUMINUS_UPSTREAM_PORT") else None,
    "linux artifacts": ROOT / "artifacts",
    "payload-dumper-go on PATH": pathlib.Path(_PAYLOAD_DUMPER) if _PAYLOAD_DUMPER else None,
    "Android SDK": _SDK,
    "Android NDK": _android_ndk_path(_SDK),
    "local-only brief": ROOT / "src" / "fork.md",
}


def iter_files(patterns=("*.py",), skip_dirs=None):
    skip = set(IGNORED_DIRS) | set(skip_dirs or ())
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
        for name in sorted(files):
            p = pathlib.Path(base) / name
            if any(p.match(pat) for pat in patterns):
                yield p


def cmd_doctor(args):
    print(f"HZOS doctor  (repo: {ROOT})")
    print("-" * 72)
    ok = True
    print(f"python: {sys.version.split()[0]}  ({sys.executable})")
    if sys.version_info < (3, 9):
        print("  WARN: Python 3.9+ recommended")
    for tool in ("git", "python", "java", "bash", "wsl"):
        found = shutil.which(tool)
        print(f"tool {tool:7s}: {'OK  ' + found if found else 'not found (optional)'}")
    print("-" * 72)
    for label, path in REFERENCE_PATHS.items():
        if path is None:
            print(f"[NOT SET] {label}")
            continue
        exists = path.exists()
        size = f"  [{path.stat().st_size:,} bytes]" if exists and path.is_file() else ""
        print(f"[{'OK     ' if exists else 'MISSING'}] {label}: {path}{size}")
    sdk = REFERENCE_PATHS["Android SDK"]
    if sdk is not None and sdk.exists():
        bt = sorted(p.name for p in (sdk / "build-tools").glob("*") if p.is_dir()) if (sdk / "build-tools").exists() else []
        pl = sorted(p.name for p in (sdk / "platforms").glob("*") if p.is_dir()) if (sdk / "platforms").exists() else []
        print(f"         build-tools: {', '.join(bt) or 'none'}; platforms: {', '.join(pl) or 'none'}")    print("-" * 72)
    print("Device tools detected but NEVER invoked by this CLI:",
          ", ".join(t for t in ("adb", "fastboot") if shutil.which(t)) or "none on PATH")
    print("Reminder: base-coding phase is offline-only; no device testing until the user approves.")
    if args.strict and not ok:
        return 1
    return 0


def _compile_python(paths):
    failures = []
    checked = 0
    with tempfile.TemporaryDirectory(prefix="hzos-validate-") as td:
        for i, p in enumerate(paths):
            cfile = pathlib.Path(td) / f"c{i}.pyc"
            try:
                py_compile.compile(str(p), cfile=str(cfile), doraise=True)
                checked += 1
            except py_compile.PyCompileError as e:
                failures.append((str(p.relative_to(ROOT)), str(e).strip().splitlines()[-1]))
            except Exception as e:  # noqa: BLE001
                failures.append((str(p.relative_to(ROOT)), repr(e)))
    return checked, failures


def _check_json():
    failures = []
    checked = 0
    for p in iter_files(patterns=("*.json",)):
        try:
            json.loads(p.read_text(encoding="utf-8-sig"))
            checked += 1
        except Exception as e:  # noqa: BLE001
            failures.append((str(p.relative_to(ROOT)), str(e)))
    return checked, failures


def _discover_test_dirs():
    out = []
    for base, dirs, _files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
        if pathlib.Path(base).name in ("tests", "test") and any(
            (pathlib.Path(base)).glob("test_*.py")
        ):
            out.append(pathlib.Path(base))
    return sorted(out)


def _run_tests(test_dir):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    cmd = [sys.executable, "-u", "-X", "utf8", "-m", "unittest", "discover", "-s", str(test_dir), "-p", "test_*.py", "-v"]
    # Run from repo root so repo-relative imports work; tests should be written accordingly.
    r = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
    tail = "\n".join((r.stdout or "").strip().splitlines()[-8:])
    if r.stderr and r.stderr.strip():
        tail += "\n" + "\n".join(r.stderr.strip().splitlines()[-8:])
    return r.returncode, tail


def _forbidden_tracked():
    problems = []
    try:
        r = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        tracked = [x.strip() for x in r.stdout.splitlines() if x.strip()]
    except Exception as e:  # noqa: BLE001
        return [f"git ls-files failed: {e}"]
    legacy_ok = ("src/assets/", "src/metalogshim/", "evidence/")
    for f in tracked:
        low = f.lower()
        if low.endswith("fork.md"):
            problems.append(f"tracked local-only brief: {f}")
        if low.endswith((".img", ".raw", ".zip", ".apk", ".apex", ".so")) and not low.startswith(legacy_ok):
            problems.append(f"tracked binary artifact: {f}")
    return problems


def cmd_validate(args):
    print(f"HZOS validate  (repo: {ROOT})")
    print("-" * 72)
    failures = 0

    py_files = list(iter_files(patterns=("*.py",)))
    checked, errs = _compile_python(py_files)
    print(f"python syntax : {checked}/{len(py_files)} files OK")
    for rel, err in errs:
        print(f"  FAIL {rel}: {err}")
    failures += len(errs)

    js_checked, js_errs = _check_json()
    print(f"json parse    : {js_checked} files OK" if not js_errs else f"json parse    : {js_checked} ok, {len(js_errs)} failed")
    for rel, err in js_errs:
        print(f"  FAIL {rel}: {err}")
    failures += len(js_errs)

    tracked_problems = _forbidden_tracked()
    if tracked_problems:
        print("tracked files : FAIL")
        for problem in tracked_problems:
            print(f"  {problem}")
        failures += len(tracked_problems)
    else:
        print("tracked files : OK (no fork.md, no binaries outside legacy assets/evidence)")

    if not args.no_tests:
        test_dirs = _discover_test_dirs()
        print(f"unit tests    : {len(test_dirs)} test dir(s)")
        for td in test_dirs:
            try:
                rc, tail = _run_tests(td)
            except subprocess.TimeoutExpired:
                print(f"  FAIL {td.relative_to(ROOT)} (timeout)")
                failures += 1
                continue
            status = "OK" if rc == 0 else f"FAIL rc={rc}"
            print(f"  [{status}] {td.relative_to(ROOT)}")
            if rc != 0 or args.verbose:
                for line in tail.splitlines():
                    print(f"      {line}")
            if rc != 0:
                failures += 1

    print("-" * 72)
    print("RESULT:", "PASS" if failures == 0 else f"FAIL ({failures} problem group(s))")
    return 0 if failures == 0 else 1


def _dir_stats(rel):
    d = ROOT / rel
    if not d.exists():
        return None
    count = 0
    for base, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x not in IGNORED_DIRS and x not in ("proprietary", "build")]
        count += len(files)
    return count


def cmd_status(args):
    print(f"HZOS status  (repo: {ROOT})")
    print("-" * 72)
    areas = [
        ("legacy boot port", "src"), ("legacy scripts", "scripts"), ("legacy tools", "tools"),
        ("ota", "ota"), ("device tree", "device"), ("vendor tree", "vendor"),
        ("manifests", "manifests"), ("kernel", "kernel"), ("boot", "boot"),
        ("horizon", "horizon"), ("identity", "identity"), ("ui", "ui"), ("apps", "apps"),
    ]
    for label, rel in areas:
        n = _dir_stats(rel)
        print(f"  {label:18s} {rel + '/':14s} {'-- not yet --' if n is None else f'{n} file(s)'}")
    cat = ROOT / "ota" / "catalog.json"
    if cat.exists():
        try:
            data = json.loads(cat.read_text(encoding="utf-8-sig"))
            entries = data.get("entries") if isinstance(data, dict) else data
            if isinstance(entries, list):
                print(f"\nOTA catalog: {len(entries)} entries")
                for e in entries:
                    if isinstance(e, dict):
                        bid = e.get("build_id", e.get("build")) or "unavailable"
                        print(f"  - role={str(e.get('role', '?')):<14s} version={str(e.get('version', '?')):<8s} "
                              f"build={bid}")
        except Exception as e:  # noqa: BLE001
            print(f"OTA catalog: unreadable ({e})")
    apk_dir = ROOT / "ui" / "hzos-shell"
    hits = [p for p in apk_dir.rglob("*.apk") if p.name not in ("aligned.apk", "unsigned.apk")] if apk_dir.exists() else []
    if hits:
        print("\nBuilt APK(s):")
        for h in hits:
            print(f"  - {h.relative_to(ROOT)} ({h.stat().st_size:,} bytes)")
    print("\nGit status:")
    try:
        r = subprocess.run(["git", "status", "--short", "--branch"], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        for line in r.stdout.splitlines()[:60]:
            print("  " + line)
        extra = len(r.stdout.splitlines()) - 60
        if extra > 0:
            print(f"  ... ({extra} more)")
    except Exception as e:  # noqa: BLE001
        print(f"  git unavailable: {e}")
    return 0


def cmd_catalog(args):
    cat = ROOT / "ota" / "catalog.json"
    if not cat.exists():
        print("ota/catalog.json not present yet")
        return 1
    data = json.loads(cat.read_text(encoding="utf-8-sig"))
    entries = data.get("entries", data) if isinstance(data, dict) else data
    for e in entries:
        role = str(e.get("role") or "?")
        version = str(e.get("version") or "?")
        build = str(e.get("build_id", e.get("build")) or "unavailable")
        android = str(e.get("android_version", e.get("android")) or "?")
        print(f"[{role:>16s}] version={version:<8s} build={build:<22s} android={android}")
        if e.get("url"):
            print(f"    url: {e.get('url')}")
        print(f"    sha256: {e.get('sha256') or 'n/a'}")
        notes = e.get("notes")
        if notes:
            if isinstance(notes, list):
                for note in notes:
                    print(f"    note: {note}")
            else:
                print(f"    notes: {notes}")
    return 0


def cmd_shell_apk(args):
    """Invoke the UI workstream's offline APK build script if present."""
    d = ROOT / "ui" / "hzos-shell"
    for name in ("build.py", "build.ps1"):
        script = d / name
        if script.exists():
            if name.endswith(".py"):
                cmd = [sys.executable, "-u", "-X", "utf8", str(script)]
            else:
                cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
            print("Running:", " ".join(cmd))
            return subprocess.call(cmd, cwd=str(d))
    print("No ui/hzos-shell/build.py or build.ps1 present yet.")
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hzos.py", description="HZOS offline workspace CLI (no device access)")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("doctor", help="check local tools and reference paths")
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_doctor)
    p = sub.add_parser("validate", help="offline syntax/JSON/unit-test validation")
    p.add_argument("--no-tests", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("status", help="summarize workstreams and git status")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("catalog", help="print OTA catalog summary")
    p.set_defaults(func=cmd_catalog)
    p = sub.add_parser("shell-apk", help="build HZOS Shell APK offline via the UI workstream script")
    p.set_defaults(func=cmd_shell_apk)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
