#!/usr/bin/env python3
"""Build the pinned v71 Settings APK as an HZOS-debug-signed inspection artifact.

The APK keeps package name com.android.settings, so it cannot coexist with the GSI's
AOSP Settings package. The build removes android.uid.system to make the manifest
data-app-compatible, but this does not resolve that package collision or grant the
platform permissions the original system app expects.

Offline only: no adb, fastboot, device, or network access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "ui" / "v71-port"))
import dex_patch  # noqa: E402
import patch_manifest_native_libs  # noqa: E402
import patch_vrshell_manifest  # noqa: E402

V71_BUILD = "51203760112800150"
SOURCE_REL = pathlib.Path("artifacts/v71-ui") / V71_BUILD / "files/system_ext/priv-app/Settings/Settings.apk"
SOURCE_SHA256 = "9225ddc4e0a65fa24ea0a22ae814e31dca3b556594dbd022a95b6f3e670614d2"
OUTPUT_DIR = REPO / "artifacts" / "hzos-settings"
OUTPUT_NAME = "Settings-v71-resigned.apk"
DEFAULT_KEYSTORE = REPO / "ui" / "hzos-shell" / "build" / "debug.keystore"
KEY_ALIAS = "androiddebugkey"
KEYSTORE_PASSWORD = "android"

ANDROID_NS_URI = "http://schemas.android.com/apk/res/android"
EXPECTED_PACKAGE = "com.android.settings"


class BuildError(RuntimeError):
    """A pinned source or output failed validation."""


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_sdk() -> pathlib.Path:
    candidates = (os.environ.get("ANDROID_SDK_ROOT"), os.environ.get("ANDROID_HOME"),
                  str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk")))
    for candidate in candidates:
        if candidate and (pathlib.Path(candidate) / "build-tools").is_dir():
            return pathlib.Path(candidate)
    raise BuildError("Android SDK not found; set ANDROID_SDK_ROOT")


def find_build_tools(sdk: pathlib.Path) -> pathlib.Path:
    found = sorted(
        (path for path in (sdk / "build-tools").glob("*")
         if (path / "zipalign.exe").exists() or (path / "zipalign").exists()),
        key=lambda path: tuple(int(part) if part.isdigit() else part
                               for part in path.name.split(".")),
    )
    if not found:
        raise BuildError(f"no Android build-tools found under {sdk / 'build-tools'}")
    return found[-1]


def tool_path(tools: pathlib.Path, name: str) -> pathlib.Path:
    suffix = ".exe" if os.name == "nt" else ""
    path = tools / f"{name}{suffix}"
    if not path.exists() and name == "apksigner" and os.name == "nt":
        path = tools / "apksigner.bat"
    if not path.exists():
        raise BuildError(f"missing Android build tool: {path}")
    return path


def run(command: list[str], *, capture: bool = False) -> subprocess.CompletedProcess:
    actual = ["cmd.exe", "/d", "/c", *command] if os.name == "nt" and command[0].lower().endswith(".bat") else command
    print("+", subprocess.list2cmdline(actual), flush=True)
    return subprocess.run(actual, check=True, capture_output=capture, text=capture,
                          encoding="utf-8" if capture else None, errors="replace" if capture else None)


def remove_system_shared_uid(data: bytes) -> tuple[bytes, int]:
    """Remove only the root manifest's android:sharedUserId attribute."""
    if len(data) < 8 or struct.unpack_from("<HH", data, 0) != (0x0003, 8):
        raise BuildError("unexpected binary XML header")
    if struct.unpack_from("<I", data, 4)[0] != len(data):
        raise BuildError("binary XML size does not match its header")

    strings, pool_size = patch_manifest_native_libs.parse_string_pool(data, 8)
    try:
        shared_idx = strings.index("sharedUserId")
        manifest_idx = strings.index("manifest")
    except ValueError as error:
        raise BuildError(f"source manifest lacks required string: {error}") from error

    resource_map_pos = 8 + pool_size
    chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, resource_map_pos)
    if chunk_type != 0x0180 or header_size != 8:
        raise BuildError("source manifest has no expected resource map")
    nodes_pos = resource_map_pos + chunk_size
    pos = nodes_pos
    while pos + 16 <= len(data):
        node_type, node_header, node_size = struct.unpack_from("<HHI", data, pos)
        if node_size < node_header or pos + node_size > len(data):
            raise BuildError(f"invalid binary XML node at {pos:#x}")
        if node_type == 0x0102:
            element_idx = struct.unpack_from("<I", data, pos + 20)[0]
            if element_idx == manifest_idx:
                attr_start, attr_size, attr_count = struct.unpack_from("<HHH", data, pos + 24)
                if attr_size != 20:
                    raise BuildError(f"unexpected manifest attribute size: {attr_size}")
                attrs_pos = pos + 16 + attr_start
                matches = []
                for index in range(attr_count):
                    attr_pos = attrs_pos + index * attr_size
                    name_idx = struct.unpack_from("<I", data, attr_pos + 4)[0]
                    if name_idx == shared_idx:
                        matches.append((index, attr_pos))
                if len(matches) != 1:
                    raise BuildError(f"expected one root sharedUserId attribute, found {len(matches)}")
                _index, attr_pos = matches[0]
                patched = bytearray(data[:attr_pos] + data[attr_pos + attr_size:])
                struct.pack_into("<I", patched, pos + 4, node_size - attr_size)
                struct.pack_into("<H", patched, pos + 28, attr_count - 1)
                struct.pack_into("<I", patched, 4, len(patched))
                return bytes(patched), 1
        pos += node_size
    raise BuildError("root <manifest> start element not found")


def set_core_app_false(data: bytes) -> tuple[bytes, int]:
    """Clear the system-only coreApp marker on the copied manifest."""
    strings, pool_size = patch_manifest_native_libs.parse_string_pool(data, 8)
    try:
        manifest_idx = strings.index("manifest")
        core_idx = strings.index("coreApp")
    except ValueError as error:
        raise BuildError(f"source manifest lacks a core-app attribute: {error}") from error

    resource_map_pos = 8 + pool_size
    chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, resource_map_pos)
    if chunk_type != 0x0180 or header_size != 8:
        raise BuildError("source manifest has no expected resource map")
    pos = resource_map_pos + chunk_size
    while pos + 16 <= len(data):
        node_type, node_header, node_size = struct.unpack_from("<HHI", data, pos)
        if node_size < node_header or pos + node_size > len(data):
            raise BuildError(f"invalid binary XML node at {pos:#x}")
        if node_type == 0x0102 and struct.unpack_from("<I", data, pos + 20)[0] == manifest_idx:
            attr_start, attr_size, attr_count = struct.unpack_from("<HHH", data, pos + 24)
            if attr_size != 20:
                raise BuildError(f"unexpected manifest attribute size: {attr_size}")
            attrs_pos = pos + 16 + attr_start
            matches = []
            for index in range(attr_count):
                attr_pos = attrs_pos + index * attr_size
                if struct.unpack_from("<I", data, attr_pos + 4)[0] == core_idx:
                    matches.append(attr_pos)
            if len(matches) != 1:
                raise BuildError(f"expected one root coreApp attribute, found {len(matches)}")
            attr_pos = matches[0]
            value_type = data[attr_pos + 15]
            value = struct.unpack_from("<I", data, attr_pos + 16)[0]
            if value_type != 0x12 or value != 0xFFFFFFFF:
                raise BuildError(f"expected coreApp=true boolean, got type={value_type:#x} value={value:#x}")
            patched = bytearray(data)
            struct.pack_into("<I", patched, attr_pos + 16, 0)
            return bytes(patched), 1
        pos += node_size
    raise BuildError("root <manifest> start element not found")


def patch_manifest(data: bytes) -> tuple[bytes, list[str]]:
    notes: list[str] = []
    strings, _pool_size = patch_manifest_native_libs.parse_string_pool(data, 8)
    native_count = 0
    if "uses-native-library" in strings:
        data, native_count = patch_manifest_native_libs.patch_manifest(data)
    notes.append(f"uses-native-library required=false ({native_count} declarations; source has none when zero)")

    data, _removed_uid = remove_system_shared_uid(data)
    notes.append("removed android:sharedUserId=android.uid.system for data-app-compatible signing")
    data, _cleared_core = set_core_app_false(data)
    notes.append("cleared coreApp=true for data-app-compatible manifest metadata")

    data = patch_vrshell_manifest.patch_manifest(data)
    notes.append("added optional uses-library com.oculus.os.platform")
    return data, notes


def verify_manifest(aapt2: pathlib.Path, apk: pathlib.Path) -> str:
    result = run([str(aapt2), "dump", "xmltree", "--file", "AndroidManifest.xml", str(apk)], capture=True)
    tree = result.stdout
    for expected in (f'package="{EXPECTED_PACKAGE}"', "com.oculus.os.platform",
                     "SettingsHomepageActivity", "android.intent.category.LAUNCHER"):
        if expected not in tree:
            raise BuildError(f"rebuilt manifest is missing {expected!r}")
    if "sharedUserId(" in tree:
        raise BuildError("rebuilt manifest still declares a shared user ID")
    if "coreApp=false" not in tree or "coreApp=true" in tree:
        raise BuildError("rebuilt manifest did not clear coreApp")
    return tree


def verify_entries(source: pathlib.Path, output: pathlib.Path) -> int:
    signature_suffixes = (".SF", ".RSA", ".DSA", ".EC")

    def is_signature(name: str) -> bool:
        upper = name.upper()
        return upper == "META-INF/MANIFEST.MF" or (
            upper.startswith("META-INF/") and upper.endswith(signature_suffixes)
        )

    unchanged = 0
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(output) as dst:
        src_names = {name for name in src.namelist() if not is_signature(name)}
        dst_names = {name for name in dst.namelist() if not is_signature(name)}
        if src_names != dst_names:
            raise BuildError("APK entry names changed outside signature metadata")
        for name in sorted(src_names):
            if name == "AndroidManifest.xml":
                if src.read(name) == dst.read(name):
                    raise BuildError("AndroidManifest.xml was not patched")
            else:
                if src.read(name) != dst.read(name):
                    raise BuildError(f"untouched APK entry changed: {name}")
                unchanged += 1
    return unchanged


def build(source: pathlib.Path, keystore: pathlib.Path, output_dir: pathlib.Path,
          tools: pathlib.Path) -> dict:
    if not source.is_file():
        raise BuildError(f"missing pinned v71 Settings APK: {source}")
    source_hash = sha256(source)
    if source_hash != SOURCE_SHA256:
        raise BuildError(f"source SHA-256 mismatch: expected {SOURCE_SHA256}, got {source_hash}")
    if not keystore.is_file():
        raise BuildError(f"missing HZOS Shell debug keystore: {keystore}")

    with zipfile.ZipFile(source) as archive:
        manifest, patch_notes = patch_manifest(archive.read("AndroidManifest.xml"))

    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / OUTPUT_NAME
    aapt2 = tool_path(tools, "aapt2")
    zipalign = tool_path(tools, "zipalign")
    apksigner = tool_path(tools, "apksigner")

    with tempfile.TemporaryDirectory(prefix="hzos-settings-") as temporary:
        temp = pathlib.Path(temporary)
        unsigned = temp / "Settings-unsigned.apk"
        aligned = temp / "Settings-aligned.apk"
        dex_patch.rewrite_apk(source, unsigned, {"AndroidManifest.xml": manifest},
                              force_deflate={"AndroidManifest.xml"})
        run([str(zipalign), "-p", "-f", "4", str(unsigned), str(aligned)])
        signer = [str(apksigner), "sign", "--ks", str(keystore), "--ks-key-alias", KEY_ALIAS,
                  "--ks-pass", f"pass:{KEYSTORE_PASSWORD}", "--key-pass", f"pass:{KEYSTORE_PASSWORD}",
                  "--out", str(output), str(aligned)]
        run(signer)
    run([str(apksigner), "verify", str(output)])
    verify_manifest(aapt2, output)
    unchanged = verify_entries(source, output)

    record = {
        "v71_build": V71_BUILD,
        "version_name": "12",
        "package": EXPECTED_PACKAGE,
        "source": source.relative_to(REPO).as_posix(),
        "source_sha256": source_hash,
        "output": output.relative_to(REPO).as_posix(),
        "output_sha256": sha256(output),
        "unchanged_entries": unchanged,
        "changed_entries": ["AndroidManifest.xml"],
        "patches": patch_notes,
        "signing": {"keystore": keystore.relative_to(REPO).as_posix(),
                    "alias": KEY_ALIAS},
        "runtime_note": "Package collides with GSI AOSP Settings; artifact is for inspection/image work.",
    }
    (output_dir / "build-manifest.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, indent=2))
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=pathlib.Path, default=REPO / SOURCE_REL)
    parser.add_argument("--keystore", type=pathlib.Path, default=DEFAULT_KEYSTORE)
    parser.add_argument("--output-dir", type=pathlib.Path, default=OUTPUT_DIR)
    parser.add_argument("--sdk", type=pathlib.Path)
    args = parser.parse_args(argv)
    try:
        sdk = args.sdk or find_sdk()
        build(args.source.resolve(), args.keystore.resolve(), args.output_dir.resolve(), find_build_tools(sdk))
    except (BuildError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

