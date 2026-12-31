#!/usr/bin/env python3
"""Build a local freeform-ready APK from the verified v71 Navigator source."""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import subprocess
import sys
import zipfile

REPO = pathlib.Path(__file__).resolve().parents[2]
SOURCE = REPO / "artifacts" / "v71-ui" / "51203760112800150" / "files" / "system_ext" / "priv-app" / "LibraryPanelApp" / "LibraryPanelApp.apk"
OUTPUT = REPO / "artifacts" / "hzos-navbar" / "LibraryPanelApp-v71-hzos-navbar.apk"
KEYSTORE = REPO / "ui" / "hzos-shell" / "build" / "debug.keystore"
EXPECTED_SOURCE_SIZE = 10_760_655
EXPECTED_SOURCE_SHA256 = "fbb855e9d6d7ac27babd977488de3fbe00991657aa29d2903f6e5b6bb8f4317a"
PACKAGE = "com.oculus.panelapp.library"
ACTIVITY = "com.oculus.navigator.app.SystemBarActivity"
KEY_ALIAS = "androiddebugkey"
KEY_PASSWORD = "android"

import patch_navbar_manifest  # noqa: E402


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(command: list[str], *, batch: bool = False) -> subprocess.CompletedProcess[str]:
    actual = ["cmd.exe", "/d", "/c", *command] if batch and os.name == "nt" else command
    print("+", subprocess.list2cmdline(actual), flush=True)
    return subprocess.run(actual, check=True, text=True, capture_output=True)


def find_build_tools(explicit: pathlib.Path | None) -> pathlib.Path:
    candidates: list[pathlib.Path] = []
    if explicit is not None:
        candidates.append(explicit)
    configured = os.environ.get("ANDROID_BUILD_TOOLS")
    if configured:
        candidates.append(pathlib.Path(configured))
    sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    if sdk:
        candidates.append(pathlib.Path(sdk) / "build-tools" / "34.0.0")
    candidates.append(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk"))
    for path in candidates:
        if (path / ("aapt2.exe" if os.name == "nt" else "aapt2")).is_file():
            return path
    raise RuntimeError("Android build-tools 34.0.0 not found; set ANDROID_BUILD_TOOLS")


def is_signature(name: str) -> bool:
    upper = name.upper()
    return upper == "META-INF/MANIFEST.MF" or (
        upper.startswith("META-INF/") and upper.endswith((".SF", ".RSA", ".DSA", ".EC"))
    )


def rewrite_apk(source: pathlib.Path, unsigned: pathlib.Path, manifest: bytes) -> int:
    unsigned.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(unsigned, "w", allowZip64=True) as dst:
        for info in src.infolist():
            if is_signature(info.filename):
                continue
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.external_attr = info.external_attr
            new_info.create_system = info.create_system
            new_info.compress_type = zipfile.ZIP_DEFLATED if info.filename == "AndroidManifest.xml" else info.compress_type
            if info.filename == "AndroidManifest.xml":
                dst.writestr(new_info, manifest)
            else:
                with src.open(info) as inp, dst.open(new_info, "w") as out:
                    while True:
                        block = inp.read(1024 * 1024)
                        if not block:
                            break
                        out.write(block)
            count += 1
    return count


def verify_payload(source: pathlib.Path, output: pathlib.Path) -> int:
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(output) as dst:
        src_names = {name for name in src.namelist() if name != "AndroidManifest.xml" and not is_signature(name)}
        dst_names = {name for name in dst.namelist() if name != "AndroidManifest.xml" and not is_signature(name)}
        if src_names != dst_names:
            raise RuntimeError("APK entry set changed beyond manifest/signature entries")
        for name in sorted(src_names):
            if src.read(name) != dst.read(name):
                raise RuntimeError(f"non-manifest APK entry changed: {name}")
    return len(src_names)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=pathlib.Path, default=SOURCE)
    parser.add_argument("--output", type=pathlib.Path, default=OUTPUT)
    parser.add_argument("--keystore", type=pathlib.Path, default=KEYSTORE)
    parser.add_argument("--build-tools", type=pathlib.Path)
    args = parser.parse_args(argv)

    if not args.source.is_file():
        raise SystemExit(f"v71 source APK not found: {args.source}")
    if args.source.stat().st_size != EXPECTED_SOURCE_SIZE or sha256(args.source) != EXPECTED_SOURCE_SHA256:
        raise SystemExit("source APK is not the pinned Quest 2 v71 LibraryPanelApp (size/hash mismatch)")
    if not args.keystore.is_file():
        raise SystemExit(f"debug keystore not found: {args.keystore}")
    build_tools = find_build_tools(args.build_tools)
    suffix = ".exe" if os.name == "nt" else ""

    with zipfile.ZipFile(args.source) as archive:
        manifest = archive.read("AndroidManifest.xml")
    manifest = patch_navbar_manifest.patch_manifest(manifest)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    unsigned = args.output.with_name(args.output.stem + "-unsigned.apk")
    aligned = args.output.with_name(args.output.stem + "-aligned.apk")
    rewrite_apk(args.source, unsigned, manifest)
    run([str(build_tools / f"zipalign{suffix}"), "-p", "-f", "4", str(unsigned), str(aligned)])
    run(
        [
            str(build_tools / ("apksigner.bat" if os.name == "nt" else "apksigner")),
            "sign",
            "--ks",
            str(args.keystore),
            "--ks-key-alias",
            KEY_ALIAS,
            "--ks-pass",
            f"pass:{KEY_PASSWORD}",
            "--key-pass",
            f"pass:{KEY_PASSWORD}",
            "--out",
            str(args.output),
            str(aligned),
        ],
        batch=os.name == "nt",
    )
    run([str(build_tools / f"zipalign{suffix}"), "-c", "-p", "4", str(args.output)])
    run(
        [
            str(build_tools / ("apksigner.bat" if os.name == "nt" else "apksigner")),
            "verify",
            "--verbose",
            str(args.output),
        ],
        batch=os.name == "nt",
    )
    manifest_text = run(
        [
            str(build_tools / f"aapt2{suffix}"),
            "dump",
            "xmltree",
            "--file",
            "AndroidManifest.xml",
            str(args.output),
        ]
    ).stdout
    if f'package="{PACKAGE}"' not in manifest_text or f'name(0x01010003)="{ACTIVITY}"' not in manifest_text:
        raise RuntimeError("rebuilt manifest lost the expected package/activity")
    if "resizeableActivity(0x010104f6)=true" not in manifest_text:
        raise RuntimeError("rebuilt manifest does not mark SystemBarActivity resizable")
    if "defaultWidth(0x010104f4)=1794.000000px" not in manifest_text or "defaultHeight(0x010104f5)=82.000000px" not in manifest_text:
        raise RuntimeError("rebuilt manifest lost v71's 1794x82 panel defaults")
    if 'com.oculus.os.platform' not in manifest_text:
        raise RuntimeError("rebuilt manifest lost the optional Oculus platform library declaration")

    payload_entries = verify_payload(args.source, args.output)
    print(
        f"built {args.output}\n"
        f"source sha256 {EXPECTED_SOURCE_SHA256}\n"
        f"output sha256 {sha256(args.output)}\n"
        f"verified {payload_entries} original non-manifest entries byte-identical; "
        f"4 optional native-library declarations; 1794x82 preferred size; resizable=true"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())