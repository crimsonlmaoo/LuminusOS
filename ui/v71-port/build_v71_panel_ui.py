#!/usr/bin/env python3
"""Build re-signed v71 panel/window APKs that render real v71 UI on the HZOS GSI.

Two original v71 APKs are plain Android Activities that draw a normal window and
do not need VrShell's XR runtime:

  LibraryPanelApp  com.oculus.panelapp.library  .navigator.app.SystemBarActivity
      the v71 Navigator bar (settings/wifi/battery, Meta/users/cast, avatar/bell/clock)
  SystemUX         com.oculus.systemux          .panelapp.devicepairing.DevicePairingActivity
      the Startup/Device setup flow (e.g. "Welcome to Xbox Cloud Gaming (Beta)")

Both were verified on-device to render when installed as data apps (see
docs/IMAGE_SURGERY.md / docs/VRSHELL_RUNTIME.md section 4c). Two manifest edits
are required on Android 14 HZOS GSI, applied here in order:

  1. patch_manifest_native_libs.py: set android:required="false" on every
     <uses-native-library> (libossdk.oculus.so / libripcclient.oculus.so are not
     public libraries on the GSI, so PackageManager would refuse the install).
  2. patch_vrshell_manifest.py: insert
     <uses-library android:name="com.oculus.os.platform" android:required="false"/>
     so the app class loader includes the merged platform+vros jar and resolves
     com.oculus.os.VrAccountManager etc.

Then zipalign -p -f 4 and sign with the HZOS debug keystore. These are local
test builds (debug key, not Meta's platform signature); they are not suitable
for distribution. APK outputs stay under ignored artifacts/.

Usage:
    python ui/v71-port/build_v71_panel_ui.py
    python ui/v71-port/build_v71_panel_ui.py --target systemux --work-dir artifacts/v71-quick/work/panels
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import subprocess
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import dex_patch  # noqa: E402
import patch_manifest_native_libs  # noqa: E402
import patch_vrshell_manifest  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_UI_ROOT = REPO / "artifacts" / "v71-ui" / "51203760112800150"
DEFAULT_WORK_DIR = REPO / "artifacts" / "v71-quick" / "work" / "panels"
DEFAULT_KEYSTORE = REPO / "ui" / "hzos-shell" / "build" / "debug.keystore"
KEY_ALIAS = "androiddebugkey"
KEYSTORE_PASSWORD = "android"

TARGETS = {
    "library_panel": (
        "files/system_ext/priv-app/LibraryPanelApp/LibraryPanelApp.apk",
        "LibraryPanelApp-v71resigned.apk",
        4,  # uses-native-library required=true attributes in the stock manifest
    ),
    "systemux": (
        "files/system_ext/priv-app/SystemUX/SystemUX.apk",
        "SystemUX-v71resigned.apk",
        2,
    ),
}


def find_sdk() -> pathlib.Path:
    for candidate in (os.environ.get("ANDROID_SDK_ROOT"), os.environ.get("ANDROID_HOME"),
                      str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk"))):
        if candidate and (pathlib.Path(candidate) / "build-tools").is_dir():
            return pathlib.Path(candidate)
    raise RuntimeError("Android SDK not found; set ANDROID_SDK_ROOT")


def find_build_tools(sdk: pathlib.Path) -> pathlib.Path:
    tools = sorted(p for p in (sdk / "build-tools").glob("*")
                   if (p / "zipalign.exe").exists() or (p / "zipalign").exists())
    if not tools:
        raise RuntimeError("no Android build-tools with zipalign found")
    return tools[-1]


def run(command: list[str], *, batch: bool = False) -> None:
    actual = ["cmd.exe", "/d", "/c", *command] if batch and os.name == "nt" else command
    print("+", subprocess.list2cmdline(actual), flush=True)
    subprocess.run(actual, check=True)


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_target(name: str, ui_root: pathlib.Path, work_dir: pathlib.Path, build_tools: pathlib.Path,
                 keystore: pathlib.Path) -> pathlib.Path:
    source_rel, output_name, expected_native = TARGETS[name]
    source = ui_root / source_rel
    if not source.is_file():
        raise RuntimeError(f"missing v71 APK: {source}")
    with zipfile.ZipFile(source) as archive:
        manifest = archive.read("AndroidManifest.xml")
    manifest, native_count = patch_manifest_native_libs.patch_manifest(manifest)
    if native_count != expected_native:
        print(f"note: {name}: changed {native_count} uses-native-library attributes "
              f"(expected {expected_native} for v71)", flush=True)
    manifest = patch_vrshell_manifest.patch_manifest(manifest)

    work_dir.mkdir(parents=True, exist_ok=True)
    unsigned = work_dir / f"{name}-unsigned.apk"
    aligned = work_dir / f"{name}-aligned.apk"
    resigned = work_dir / output_name
    entries = dex_patch.rewrite_apk(
        source, unsigned, {"AndroidManifest.xml": manifest},
        strip_signatures=True, force_deflate={"AndroidManifest.xml"},
    )
    suffix = ".exe" if os.name == "nt" else ""
    run([str(build_tools / f"zipalign{suffix}"), "-p", "-f", "4", str(unsigned), str(aligned)])
    run([
        str(build_tools / ("apksigner.bat" if os.name == "nt" else "apksigner")), "sign",
        "--ks", str(keystore), "--ks-key-alias", KEY_ALIAS,
        "--ks-pass", f"pass:{KEYSTORE_PASSWORD}", "--key-pass", f"pass:{KEYSTORE_PASSWORD}",
        "--out", str(resigned), str(aligned),
    ], batch=os.name == "nt")
    print(f"{name}: {resigned.name} {resigned.stat().st_size:,} bytes "
          f"sha256 {sha256(resigned)} ({native_count} native libs relaxed, {entries} entries)", flush=True)
    return resigned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ui-root", type=pathlib.Path, default=DEFAULT_UI_ROOT)
    parser.add_argument("--work-dir", type=pathlib.Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--keystore", type=pathlib.Path, default=DEFAULT_KEYSTORE)
    parser.add_argument("--target", choices=["all", *TARGETS], default="all")
    args = parser.parse_args(argv)
    if not args.keystore.is_file():
        print(f"error: missing keystore {args.keystore}", file=sys.stderr)
        return 2
    build_tools = find_build_tools(find_sdk())
    names = list(TARGETS) if args.target == "all" else [args.target]
    for name in names:
        build_target(name, args.ui_root, args.work_dir, build_tools, args.keystore)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
