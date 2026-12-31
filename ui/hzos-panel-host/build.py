#!/usr/bin/env python3
"""Build v71 panel APKs that HZOS Shell can host.

Input is pinned by SHA-256 to the Quest 2 v71 OTA 51203760112800150; anything else is refused.
Outputs are debug-signed local test builds under the ignored artifacts/hzos-panel-host/ directory,
with a build-manifest.json that records source and output hashes and every patch applied.

    python ui/hzos-panel-host/build.py
    python ui/hzos-panel-host/build.py --target settings --keep-vrdevice
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "ui" / "v71-port"))
import dex_patch  # noqa: E402
import patch_manifest_native_libs  # noqa: E402
import patch_panel_host as host  # noqa: E402
import patch_vrshell_manifest  # noqa: E402
from build_v71_panel_ui import (DEFAULT_KEYSTORE, KEY_ALIAS, KEYSTORE_PASSWORD, find_build_tools,  # noqa: E402
                                find_sdk, run, sha256)

V71_BUILD = "51203760112800150"
UI_ROOT = REPO / "artifacts" / "v71-ui" / V71_BUILD
OUTPUT = REPO / "artifacts" / "hzos-panel-host"
NAVBAR_PATCH = REPO / "ui" / "hzos-navbar"

TARGETS = {
    "library": {
        "source": "system_ext/priv-app/LibraryPanelApp/LibraryPanelApp.apk",
        "sha256": "fbb855e9d6d7ac27babd977488de3fbe00991657aa29d2903f6e5b6bb8f4317a",
        "version": "71.0.0.588.685",
        "package": "com.oculus.panelapp.library",
        "output": "LibraryPanelApp-v71-hosted.apk",
        "services": ("com.oculus.panelapp.library.LibraryStandalonePanelService",),
    },
    "settings": {
        "source": "system_ext/priv-app/SettingsPanelApp/SettingsPanelApp.apk",
        "sha256": "db70fd0a5a8a2a3373a59fe0df9b6c616c5e0ad8c913986cd1b062d7566f6702",
        "version": "9.0.0.627.532",
        "package": "com.oculus.panelapp.settings",
        "output": "SettingsPanelApp-v71-hosted.apk",
        "services": ("com.oculus.panelapp.settings.SettingsStandalonePanelService",
                     "com.oculus.panelapp.quicksettings.QuickSettingsStandalonePanelService"),
    },
}


def patch_library(archive: zipfile.ZipFile) -> tuple[dict[str, bytes], list[str]]:
    dex = bytearray(archive.read("classes2.dex"))
    notes = [host.skip_library_caller_check(dex), host.skip_unknown_sources_ocms_dedupe(dex)]
    dex_patch.fix_dex_header(dex)
    params = host.enable_unknown_sources(archive.read(host.PARAMS_DEFAULTS))
    notes.append(f"{host.PARAMS_DEFAULTS}: {host.UNKNOWN_SOURCES_FLAG}=true")
    return {"classes2.dex": bytes(dex), host.PARAMS_DEFAULTS: params}, notes


def build_local_library_provider(tools: pathlib.Path) -> bytes:
    """Compile the small PackageManager-backed provider into an extra APK dex file."""
    javac = shutil.which("javac")
    if not javac:
        raise host.PatchError("javac is required to compile the local Library provider")
    platforms = sorted((find_sdk() / "platforms").glob("android-*/android.jar"))
    if not platforms:
        raise host.PatchError("Android SDK platform android.jar not found")
    android_jar = platforms[-1]
    source = HERE / "fallback-src" / "com" / "oculus" / "panelapp" / "library" / "hosted" / "LocalLibraryProvider.java"
    if not source.is_file():
        raise host.PatchError(f"missing local Library provider source: {source}")
    with tempfile.TemporaryDirectory(prefix="hzos-library-provider-") as temporary:
        work = pathlib.Path(temporary)
        classes = work / "classes"
        dex_dir = work / "dex"
        classes.mkdir()
        dex_dir.mkdir()
        run([javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-bootclasspath",
             str(android_jar), "-d", str(classes), str(source)])
        d8 = tools / ("d8.bat" if (tools / "d8.bat").exists() else "d8")
        compiled_classes = sorted(str(path) for path in classes.rglob("*.class"))
        if not compiled_classes:
            raise host.PatchError("javac did not produce local Library provider classes")
        run([str(d8), "--min-api", "30", "--lib", str(android_jar), "--output", str(dex_dir),
             *compiled_classes],
            batch=True)
        compiled = dex_dir / "classes.dex"
        if not compiled.is_file():
            raise host.PatchError("D8 did not produce the local Library provider dex")
        return compiled.read_bytes()


def patch_settings(archive: zipfile.ZipFile, keep_vrdevice: bool,
                   keep_link: bool) -> tuple[dict[str, bytes], list[str]]:
    dex = bytearray(archive.read("classes2.dex"))
    notes = [host.skip_settings_caller_check(dex), host.skip_location_reset(dex), host.assume_no_lock_pattern(dex)]
    if not keep_vrdevice:
        notes += host.stub_vrdevice_calls(dex)
    dex_patch.fix_dex_header(dex)
    overrides = {"classes2.dex": bytes(dex)}
    if not keep_link:
        overrides[host.LINK_LIBRARY] = host.stub_link_library(archive.read(host.LINK_LIBRARY))
        notes.append(f"{host.LINK_LIBRARY}: {len(host.LINK_ENTRY_POINTS)} JNI entry points report no Link connection")
    return overrides, notes


def patch_manifest(name: str, data: bytes) -> tuple[bytes, list[str]]:
    data, relaxed = patch_manifest_native_libs.patch_manifest(data)
    if not relaxed:
        raise host.PatchError(f"{name}: no uses-native-library attributes were changed")
    data = patch_vrshell_manifest.patch_manifest(data)
    data = host.require_host_permission(data, TARGETS[name]["services"])
    notes = [f"uses-native-library required=false ({relaxed})",
             "uses-library com.oculus.os.platform required=false",
             f"android:permission={host.HOST_PERMISSION} on {len(TARGETS[name]['services'])} panel service(s)"]
    if name == "library":
        data = host.add_local_library_provider(data)
        notes.append(f"local PackageManager Library provider at content://{host.LOCAL_LIBRARY_AUTHORITY}/apps "
                     "(Android launcher, Quest VR and SHELL_MAIN activities/services)")
    if name == "library" and (NAVBAR_PATCH / "patch_navbar_manifest.py").is_file():
        # Same package as the Navigator bar build: include its manifest edit so that one installed APK
        # serves both the hosted Library panel and SystemBarActivity.
        sys.path.insert(0, str(NAVBAR_PATCH))
        import patch_navbar_manifest
        data = patch_navbar_manifest.patch_resizable_activity(data)
        notes.append("ui/hzos-navbar: SystemBarActivity resizeableActivity=true")
    return data, notes


def verify_output(source: pathlib.Path, output: pathlib.Path, changed: set[str], added: set[str],
                  tools: pathlib.Path, target: dict) -> int:
    """Verify source entries, the local provider dex and the rebuilt binary manifest."""
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(output) as dst:
        names = [n for n in src.namelist() if not dex_patch._is_signature_entry(n)]
        output_names = {n for n in dst.namelist() if not dex_patch._is_signature_entry(n)}
        if output_names - set(names) != added:
            raise host.PatchError(f"unexpected added entries: {sorted(output_names - set(names))}")
        if set(names) - output_names:
            raise host.PatchError(f"missing APK entries: {sorted(set(names) - output_names)}")
        for entry in names:
            if (src.read(entry) != dst.read(entry)) != (entry in changed):
                raise host.PatchError(f"unexpected content for {entry}")
    aapt2 = tools / ("aapt2.exe" if (tools / "aapt2.exe").exists() else "aapt2")
    tree = subprocess.run([str(aapt2), "dump", "xmltree", "--file", "AndroidManifest.xml", str(output)],
                          check=True, capture_output=True, text=True, encoding="utf-8").stdout
    if (f'package="{target["package"]}"' not in tree or '="com.oculus.os.platform"' not in tree
            or tree.count(f'="{host.HOST_PERMISSION}"') != len(target["services"])):
        raise host.PatchError("rebuilt manifest is missing an expected entry")
    if target["package"] == "com.oculus.panelapp.library" and (
            f'="{host.LOCAL_LIBRARY_PROVIDER}"' not in tree
            or f'="{host.LOCAL_LIBRARY_AUTHORITY}"' not in tree):
        raise host.PatchError("rebuilt Library manifest is missing the local OCMS provider")
    return len(names) - len(changed)


def build(name: str, keep_vrdevice: bool, keep_link: bool, keystore: pathlib.Path, tools: pathlib.Path) -> dict:
    target = TARGETS[name]
    source = UI_ROOT / "files" / target["source"]
    if not source.is_file():
        raise host.PatchError(f"missing v71 APK: {source}")
    digest = sha256(source)
    if digest != target["sha256"]:
        raise host.PatchError(f"{source} is not the pinned v71 {target['version']} build ({digest})")
    with zipfile.ZipFile(source) as archive:
        if name == "library":
            overrides, notes = patch_library(archive)
        else:
            overrides, notes = patch_settings(archive, keep_vrdevice, keep_link)
        overrides["AndroidManifest.xml"], manifest_notes = patch_manifest(name, archive.read("AndroidManifest.xml"))
    additions = {"classes3.dex": build_local_library_provider(tools)} if name == "library" else {}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    unsigned, aligned = OUTPUT / f"{name}-unsigned.apk", OUTPUT / f"{name}-aligned.apk"
    output = OUTPUT / target["output"]
    dex_patch.rewrite_apk(source, unsigned, overrides, additions,
                          force_deflate={"AndroidManifest.xml"})
    suffix = ".exe" if (tools / "zipalign.exe").exists() else ""
    run([str(tools / f"zipalign{suffix}"), "-p", "-f", "4", str(unsigned), str(aligned)])
    signer = str(tools / ("apksigner.bat" if suffix else "apksigner"))
    run([signer, "sign", "--ks", str(keystore), "--ks-key-alias", KEY_ALIAS,
         "--ks-pass", f"pass:{KEYSTORE_PASSWORD}", "--key-pass", f"pass:{KEYSTORE_PASSWORD}",
         "--out", str(output), str(aligned)], batch=True)
    run([signer, "verify", str(output)], batch=True)
    unsigned.unlink()
    aligned.unlink()
    same = verify_output(source, output, set(overrides), set(additions), tools, target)
    record = {"package": target["package"], "v71_build": V71_BUILD, "version_name": target["version"],
              "source": target["source"], "source_sha256": digest,
              "output": output.relative_to(REPO).as_posix(), "output_sha256": sha256(output),
              "unchanged_entries": same, "changed_entries": sorted(overrides),
              "added_entries": sorted(additions), "patches": manifest_notes + notes}
    print(json.dumps(record, indent=2))
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["all", *TARGETS], default="all")
    parser.add_argument("--keystore", type=pathlib.Path, default=DEFAULT_KEYSTORE,
                        help="must be the key that signs HZOS Shell")
    parser.add_argument("--keep-vrdevice", action="store_true",
                        help="keep the VrApiManager calls (only when the vrdevice service runs)")
    parser.add_argument("--keep-link", action="store_true",
                        help="keep the Quest Link library (only when the XRSP broker runs)")
    args = parser.parse_args(argv)
    if not args.keystore.is_file():
        print(f"error: missing keystore {args.keystore}; build ui/hzos-shell first", file=sys.stderr)
        return 2
    tools = find_build_tools(find_sdk())
    manifest_path = OUTPUT / "build-manifest.json"
    records = json.loads(manifest_path.read_text("utf-8")) if manifest_path.is_file() else {}
    try:
        for name in (TARGETS if args.target == "all" else [args.target]):
            records[name] = build(name, args.keep_vrdevice, args.keep_link, args.keystore, tools)
    except host.PatchError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    manifest_path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
