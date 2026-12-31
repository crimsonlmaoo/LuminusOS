#!/usr/bin/env python3
"""Build the pinned v71 Anytime dock APK and a standalone surface host.

    python -u -X utf8 ui/hzos-anytime/build.py

Both APKs are local debug builds signed by ui/hzos-shell/build/debug.keystore.
No adb, device or network access is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "ui" / "v71-port"))
import dex_patch  # noqa: E402
import patch_manifest_native_libs  # noqa: E402
import patch_vrshell_manifest  # noqa: E402
import patch_anytime_host as hostpatch  # noqa: E402
from build_v71_panel_ui import (DEFAULT_KEYSTORE, KEY_ALIAS, KEYSTORE_PASSWORD, find_build_tools,
                                find_sdk, run, sha256)  # noqa: E402

V71_BUILD = "51203760112800150"
SOURCE_RELATIVE = "system_ext/priv-app/SystemUX/SystemUX.apk"
SOURCE_SHA256 = "0ace71fd132366b140f006fd5a6d6839d8432be58283da5d945da93770ded7bf"
VERSION_NAME = "71.0.0.578.522"
PACKAGE_NAME = "com.oculus.systemux"
OUTPUT = REPO / "artifacts" / "hzos-anytime"
SOURCE = REPO / "artifacts" / "v71-ui" / V71_BUILD / "files" / SOURCE_RELATIVE
HOST_PACKAGE = "org.hzos.anytime.host"


class BuildError(RuntimeError):
    pass


def patch_apk_manifest(data: bytes) -> tuple[bytes, list[str]]:
    data, relaxed = patch_manifest_native_libs.patch_manifest(data)
    if relaxed == 0:
        raise BuildError("SystemUX manifest has no required native-library entries to relax")
    data = patch_vrshell_manifest.patch_manifest(data)
    data = hostpatch.require_host_permission(data)
    return data, [
        f"uses-native-library required=false ({relaxed} declarations)",
        "uses-library com.oculus.os.platform required=false",
        f"android:permission={hostpatch.HOST_PERMISSION} on all {len(hostpatch.PANEL_SERVICES)} shared-handler panel services",
    ]


def verify_hosted_systemux(output: pathlib.Path, changed: set[str], tools: pathlib.Path) -> int:
    with zipfile.ZipFile(SOURCE) as original, zipfile.ZipFile(output) as hosted:
        names = [name for name in original.namelist() if not dex_patch._is_signature_entry(name)]
        for name in names:
            if (original.read(name) != hosted.read(name)) != (name in changed):
                raise BuildError(f"unexpected content change in SystemUX entry {name}")
    aapt2 = tools / ("aapt2.exe" if (tools / "aapt2.exe").exists() else "aapt2")
    tree = subprocess.run([str(aapt2), "dump", "xmltree", "--file", "AndroidManifest.xml", str(output)],
                          check=True, capture_output=True, text=True, encoding="utf-8").stdout
    if (f'package="{PACKAGE_NAME}"' not in tree
            or tree.count(f'="{hostpatch.HOST_PERMISSION}"') != len(hostpatch.PANEL_SERVICES)
            or '="com.oculus.os.platform"' not in tree):
        raise BuildError("rebuilt SystemUX manifest is missing the expected package, library or host permissions")
    if tree.count("android:required(0x0101028e)=false") < 3 or "libossdk.oculus.so" not in tree or "libripcclient.oculus.so" not in tree:
        raise BuildError("rebuilt SystemUX manifest still marks its native libraries as required")
    return len(names) - len(changed)


def build_hosted_systemux(tools: pathlib.Path, keystore: pathlib.Path) -> dict:
    if not SOURCE.is_file():
        raise BuildError(f"missing pinned v71 APK: {SOURCE}")
    digest = sha256(SOURCE)
    if digest != SOURCE_SHA256:
        raise BuildError(f"source is not pinned v71 {VERSION_NAME}: sha256={digest}")
    with zipfile.ZipFile(SOURCE) as archive:
        if "classes2.dex" not in archive.namelist():
            raise BuildError("pinned SystemUX no longer contains classes2.dex")
        dex = bytearray(archive.read("classes2.dex"))
        patch_notes = [
            hostpatch.skip_meta_caller_check(dex),
            hostpatch.guard_optional_spatial_media_manager(dex),
            hostpatch.disable_privileged_media_session_listener(dex),
        ]
        dex_patch.fix_dex_header(dex)
        manifest, manifest_notes = patch_apk_manifest(archive.read("AndroidManifest.xml"))
    overrides = {"classes2.dex": bytes(dex), "AndroidManifest.xml": manifest}
    unsigned = OUTPUT / "SystemUX-v71-hosted-unsigned.apk"
    aligned = OUTPUT / "SystemUX-v71-hosted-aligned.apk"
    output = OUTPUT / "SystemUX-v71-hosted.apk"
    dex_patch.rewrite_apk(SOURCE, unsigned, overrides, force_deflate={"AndroidManifest.xml"})
    exe = ".exe" if (tools / "zipalign.exe").exists() else ""
    run([str(tools / f"zipalign{exe}"), "-p", "-f", "4", str(unsigned), str(aligned)])
    signer = str(tools / ("apksigner.bat" if os.name == "nt" else "apksigner"))
    run([signer, "sign", "--ks", str(keystore), "--ks-key-alias", KEY_ALIAS,
         "--ks-pass", f"pass:{KEYSTORE_PASSWORD}", "--key-pass", f"pass:{KEYSTORE_PASSWORD}",
         "--out", str(output), str(aligned)], batch=True)
    run([signer, "verify", "--verbose", str(output)], batch=True)
    unsigned.unlink()
    aligned.unlink()
    unchanged = verify_hosted_systemux(output, set(overrides), tools)
    return {
        "package": PACKAGE_NAME,
        "v71_build": V71_BUILD,
        "version_name": VERSION_NAME,
        "source": SOURCE_RELATIVE,
        "source_sha256": digest,
        "output": output.relative_to(REPO).as_posix(),
        "output_sha256": sha256(output),
        "changed_entries": sorted(overrides),
        "unchanged_entries": unchanged,
        "patches": patch_notes + manifest_notes,
    }


def write_classes_jar(classes: pathlib.Path, target: pathlib.Path) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as jar:
        for path in sorted(classes.rglob("*.class")):
            jar.write(path, path.relative_to(classes).as_posix())


def build_host_apk(sdk: pathlib.Path, tools: pathlib.Path, keystore: pathlib.Path) -> pathlib.Path:
    platforms = sorted((sdk / "platforms").glob("*"), reverse=True)
    platform = next((path for path in platforms if (path / "android.jar").is_file()), None)
    if platform is None:
        raise BuildError(f"no Android platform android.jar under {sdk / 'platforms'}")
    android_jar = platform / "android.jar"
    work = OUTPUT / "host-build"
    shutil.rmtree(work, ignore_errors=True)
    for name in ("gen", "classes", "dex"):
        (work / name).mkdir(parents=True, exist_ok=True)
    unsigned, aligned = work / "host-unsigned.apk", work / "host-aligned.apk"
    aapt2 = tools / ("aapt2.exe" if (tools / "aapt2.exe").exists() else "aapt2")
    run([str(aapt2), "link", "-o", str(unsigned), "-I", str(android_jar),
         "--manifest", str(HERE / "hostapp" / "AndroidManifest.xml"), "--java", str(work / "gen"),
         "--min-sdk-version", "29", "--target-sdk-version", "34",
         "--version-code", "1", "--version-name", "0.1"])
    source_files = sorted((HERE / "hostapp" / "src").rglob("*.java")) + sorted((work / "gen").rglob("*.java"))
    if not source_files:
        raise BuildError("host app has no Java source files")
    run(["javac", "-encoding", "UTF-8", "-source", "8", "-target", "8",
         "-classpath", str(android_jar), "-d", str(work / "classes"), *map(str, source_files)])
    classes_jar = work / "classes.jar"
    write_classes_jar(work / "classes", classes_jar)
    d8 = tools / ("d8.bat" if os.name == "nt" else "d8")
    run([str(d8), "--min-api", "29", "--lib", str(android_jar), "--output", str(work / "dex"), str(classes_jar)], batch=True)
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.write(work / "dex" / "classes.dex", "classes.dex")
    exe = ".exe" if (tools / "zipalign.exe").exists() else ""
    run([str(tools / f"zipalign{exe}"), "-p", "-f", "4", str(unsigned), str(aligned)])
    output = OUTPUT / "HzosAnytimeHost.apk"
    signer = str(tools / ("apksigner.bat" if os.name == "nt" else "apksigner"))
    run([signer, "sign", "--ks", str(keystore), "--ks-key-alias", KEY_ALIAS,
         "--ks-pass", f"pass:{KEYSTORE_PASSWORD}", "--key-pass", f"pass:{KEYSTORE_PASSWORD}",
         "--out", str(output), str(aligned)], batch=True)
    run([signer, "verify", "--verbose", str(output)], batch=True)
    return output


def main() -> int:
    sdk = find_sdk()
    tools = find_build_tools(sdk)
    keystore = DEFAULT_KEYSTORE
    if not keystore.is_file():
        raise BuildError(f"missing HZOS Shell debug key {keystore}; build ui/hzos-shell first")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    systemux = build_hosted_systemux(tools, keystore)
    host_apk = build_host_apk(sdk, tools, keystore)
    records = {
        "systemux": systemux,
        "host": {
            "package": HOST_PACKAGE,
            "output": host_apk.relative_to(REPO).as_posix(),
            "output_sha256": sha256(host_apk),
            "signed_with": keystore.relative_to(REPO).as_posix(),
        },
    }
    manifest = OUTPUT / "build-manifest.json"
    manifest.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(records, indent=2))
    return 0


if __name__ == "__main__":
    try:
        result = main()
    except (BuildError, hostpatch.PatchError, OSError, RuntimeError, subprocess.CalledProcessError, SystemExit) as error:
        print(f"build failed: {error}", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(result)
