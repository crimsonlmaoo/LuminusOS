#!/usr/bin/env python3
"""Build the HZOS freeform-window demo APK with the locally installed Android SDK."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
MODULE = pathlib.Path(__file__).resolve().parent
SOURCE = MODULE / "src" / "org" / "hzos" / "windows" / "WindowsActivity.java"
OUTPUT = ROOT / "artifacts" / "hzos-windows"
WORK = OUTPUT / ".build"
APK = OUTPUT / "hzos-windows-demo.apk"
KEYSTORE = ROOT / "ui" / "hzos-shell" / "build" / "debug.keystore"
PACKAGE = "org.hzos.windows"
ACTIVITY = "org.hzos.windows.WindowsActivity"
KEY_ALIAS = "androiddebugkey"
KEY_PASSWORD = "android"
TARGET_PACKAGES = (
    "org.hzos.apps.calendar",
    "org.hzos.apps.clock",
    "org.hzos.apps.notes",
    "org.hzos.apps.calculator",
)


def numeric_version(path: pathlib.Path) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in path.name.split("-", 1)[-1].split("."))
    except ValueError:
        return (0,)


def find_sdk() -> pathlib.Path:
    candidates = (os.environ.get("ANDROID_SDK_ROOT"), os.environ.get("ANDROID_HOME"),
                  str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk")))
    for candidate in candidates:
        if candidate and (pathlib.Path(candidate) / "platforms").is_dir():
            return pathlib.Path(candidate)
    raise RuntimeError("Android SDK not found; set ANDROID_SDK_ROOT to its directory")


def run(command: list[str], *, batch: bool = False, capture: bool = False) -> subprocess.CompletedProcess[str]:
    actual = ["cmd.exe", "/d", "/c", *command] if batch and os.name == "nt" else command
    print("+", subprocess.list2cmdline(actual), flush=True)
    return subprocess.run(actual, check=True, text=True, encoding="utf-8",
                          errors="replace", stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.STDOUT if capture else None)


def write_manifest(destination: pathlib.Path) -> None:
    queries = "\n".join(f'        <package android:name="{package}" />' for package in TARGET_PACKAGES)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(f'''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{PACKAGE}" android:versionCode="1" android:versionName="1.0">
    <queries>
{queries}
    </queries>
    <application android:label="HZOS Windows" android:icon="@drawable/launcher"
        android:allowBackup="false" android:supportsRtl="true"
        android:resizeableActivity="true"
        android:theme="@android:style/Theme.Material.NoActionBar">
        <activity android:name="{ACTIVITY}" android:exported="true"
            android:resizeableActivity="true" android:screenOrientation="unspecified">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
''', encoding="utf-8")


def write_icon(destination: pathlib.Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text('''<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp" android:height="108dp"
    android:viewportWidth="108" android:viewportHeight="108">
    <path android:fillColor="#FF6C7CFF"
        android:pathData="M8,8 H100 V100 H8 Z" />
    <path android:fillColor="#FFFFFFFF"
        android:pathData="M20,25 H50 V53 H20 Z M58,25 H88 V53 H58 Z M20,61 H50 V89 H20 Z M58,61 H88 V89 H58 Z" />
</vector>
''', encoding="utf-8")


def find_tools(sdk: pathlib.Path) -> tuple[pathlib.Path, dict[str, pathlib.Path]]:
    platforms = sorted((sdk / "platforms").glob("android-*"), key=numeric_version, reverse=True)
    platform = next((item for item in platforms if (item / "android.jar").is_file()), None)
    if platform is None:
        raise RuntimeError(f"No Android platform android.jar found under {sdk / 'platforms'}")
    build_tools = sorted((sdk / "build-tools").glob("*"), key=numeric_version, reverse=True)
    suffix = ".exe" if os.name == "nt" else ""
    tools_dir = next((item for item in build_tools if (item / f"aapt2{suffix}").is_file()), None)
    if tools_dir is None:
        raise RuntimeError(f"No Android build-tools found under {sdk / 'build-tools'}")
    tools = {
        "aapt2": tools_dir / f"aapt2{suffix}",
        "zipalign": tools_dir / f"zipalign{suffix}",
        "d8": tools_dir / ("d8.bat" if os.name == "nt" else "d8"),
        "apksigner": tools_dir / ("apksigner.bat" if os.name == "nt" else "apksigner"),
    }
    for name, path in tools.items():
        if not path.is_file():
            raise RuntimeError(f"Android build tool missing: {path} ({name})")
    return platform / "android.jar", tools


def verify_apk(tools: dict[str, pathlib.Path]) -> None:
    aapt2, zipalign, apksigner = tools["aapt2"], tools["zipalign"], tools["apksigner"]
    badging = run([str(aapt2), "dump", "badging", str(APK)], capture=True).stdout
    for expected in (f"name='{PACKAGE}'", "application-label:'HZOS Windows'",
                     f"launchable-activity: name='{ACTIVITY}'"):
        if expected not in badging:
            raise RuntimeError(f"APK badging missing {expected!r}:\n{badging}")
    manifest = run([str(aapt2), "dump", "xmltree", "--file", "AndroidManifest.xml",
                    str(APK)], capture=True).stdout
    for expected in ('name(0x01010003)="org.hzos.windows.WindowsActivity"',
                     "resizeableActivity(0x010104f6)=true",
                     'org.hzos.apps.calculator',
                     'org.hzos.apps.calendar'):
        if expected not in manifest:
            raise RuntimeError(f"APK manifest missing expected declaration {expected!r}")
    run([str(zipalign), "-c", "-p", "4", str(APK)])
    run([str(apksigner), "verify", "--verbose", str(APK)], batch=True)


def build() -> int:
    if not SOURCE.is_file():
        raise RuntimeError(f"Java source not found: {SOURCE}")
    if not KEYSTORE.is_file():
        raise RuntimeError(f"HZOS debug keystore not found: {KEYSTORE}")
    sdk = pathlib.Path(os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
                       or str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk")))
    if not (sdk / "platforms").is_dir():
        raise RuntimeError(f"Android SDK not found under {sdk}")
    android_jar, tools = find_tools(sdk)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    stage = WORK / "app"
    (stage / "res" / "drawable").mkdir(parents=True)
    manifest = stage / "AndroidManifest.xml"
    write_manifest(manifest)
    write_icon(stage / "res" / "drawable" / "launcher.xml")
    resources = stage / "resources.zip"
    run([str(tools["aapt2"]), "compile", "--dir", str(stage / "res"), "-o", str(resources)])

    classes = WORK / "classes"
    classes.mkdir()
    run(["javac", "-encoding", "UTF-8", "-source", "8", "-target", "8",
         "-classpath", str(android_jar), "-d", str(classes), str(SOURCE)])
    classes_jar = WORK / "classes.jar"
    with zipfile.ZipFile(classes_jar, "w", zipfile.ZIP_DEFLATED) as jar:
        for class_file in sorted(classes.rglob("*.class")):
            jar.write(class_file, class_file.relative_to(classes).as_posix())
    dex_dir = WORK / "dex"
    dex_dir.mkdir()
    run([str(tools["d8"]), "--min-api", "29", "--lib", str(android_jar),
         "--output", str(dex_dir), str(classes_jar)], batch=os.name == "nt")

    unsigned = WORK / "unsigned.apk"
    generated = WORK / "generated"
    generated.mkdir()
    run([str(tools["aapt2"]), "link", "-o", str(unsigned), "-I", str(android_jar),
         "--manifest", str(manifest), "--java", str(generated),
         "--min-sdk-version", "29", "--target-sdk-version", "34",
         "--version-code", "1", "--version-name", "1.0", "--auto-add-overlay",
         str(resources)])
    with zipfile.ZipFile(unsigned, "a") as apk_zip:
        apk_zip.write(dex_dir / "classes.dex", "classes.dex", compress_type=zipfile.ZIP_DEFLATED)
    aligned = WORK / "aligned.apk"
    run([str(tools["zipalign"]), "-f", "-p", "4", str(unsigned), str(aligned)])
    run([str(tools["apksigner"]), "sign", "--ks", str(KEYSTORE),
         "--ks-key-alias", KEY_ALIAS, "--ks-pass", f"pass:{KEY_PASSWORD}",
         "--key-pass", f"pass:{KEY_PASSWORD}", "--out", str(APK), str(aligned)],
        batch=os.name == "nt")
    verify_apk(tools)
    digest = hashlib.sha256(APK.read_bytes()).hexdigest()
    info = {
        "package": PACKAGE,
        "activity": ACTIVITY,
        "version": "1.0",
        "target_sdk": 34,
        "apk": APK.name,
        "size_bytes": APK.stat().st_size,
        "sha256": digest,
        "launches": list(TARGET_PACKAGES),
    }
    (OUTPUT / "manifest.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    print(f"built {APK} ({APK.stat().st_size:,} bytes)")
    print(f"sha256 {digest}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(build())
    except (OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        print(f"build failed: {error}", file=sys.stderr)
        raise SystemExit(1)
