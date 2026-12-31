#!/usr/bin/env python3
"""Build tiny HZOS sample apps with the locally installed Android SDK only."""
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
APP = pathlib.Path(__file__).resolve().parent
SOURCE = APP / "src" / "org" / "hzos" / "testapps" / "DemoActivity.java"
OUTPUT = ROOT / "artifacts" / "hzos-testapps"
WORK = OUTPUT / ".build"
KEYSTORE = ROOT / "ui" / "hzos-shell" / "build" / "debug.keystore"

# Each package is an ordinary exported launcher app. The icon paths below are original,
# hand-authored VectorDrawable geometry generated into each APK's private staging tree.
APPS = [
    {
        "slug": "calendar", "package": "org.hzos.apps.calendar", "label": "HZOS Calendar",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#705DEB",
        "icon_paths": [
            ("stroke", "M27,34 H81 V82 H27 Z M37,26 V17 M71,26 V17 M27,45 H81"),
            ("stroke", "M39,57 H40 M54,57 H55 M69,57 H70 M39,70 H40 M54,70 H55 M69,70 H70"),
        ],
    },
    {
        "slug": "clock", "package": "org.hzos.apps.clock", "label": "HZOS Clock",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#3987F5",
        "icon_paths": [("stroke", "M54,19 A35,35 0 1,1 53.9,19 Z M54,32 V54 L70,64")],
    },
    {
        "slug": "contacts", "package": "org.hzos.apps.contacts", "label": "HZOS Contacts",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#19B187",
        "icon_paths": [
            ("stroke", "M54,23 A13,13 0 1,1 53.9,23 Z"),
            ("stroke", "M27,84 C29,66 39,58 54,58 C69,58 79,66 81,84"),
        ],
    },
    {
        "slug": "messaging", "package": "org.hzos.apps.messaging", "label": "HZOS Messaging",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#DA5286",
        "icon_paths": [
            ("stroke", "M27,30 Q27,23 35,23 H73 Q81,23 81,31 V58 Q81,66 73,66 H49 L32,81 V65 Q27,62 27,56 Z"),
            ("stroke", "M39,43 H69 M39,53 H59"),
        ],
    },
    {
        "slug": "phone", "package": "org.hzos.apps.phone", "label": "HZOS Phone",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#24AD76",
        "icon_paths": [("fill", "M35,21 L48,35 L40,44 C45,55 53,63 64,68 L72,60 L87,72 L81,86 Q77,91 68,88 C45,80 28,63 20,41 Q17,34 22,28 Z")],
    },
    {
        "slug": "notes", "package": "org.hzos.apps.notes", "label": "HZOS Notes",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#E7A236",
        "icon_paths": [
            ("stroke", "M31,20 H77 V87 L54,76 L31,87 Z"),
            ("stroke", "M41,40 H67 M41,51 H67 M41,62 H60"),
        ],
    },
    {
        "slug": "files", "package": "org.hzos.apps.files", "label": "HZOS Files",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#9763DA",
        "icon_paths": [("fill", "M14,31 Q14,25 21,25 H43 L51,35 H87 Q94,35 94,42 V78 Q94,85 87,85 H21 Q14,85 14,78 Z")],
    },
    {
        "slug": "gallery", "package": "org.hzos.apps.gallery", "label": "HZOS Gallery",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#E85F4A",
        "icon_paths": [
            ("stroke", "M25,26 H83 V82 H25 Z"),
            ("stroke", "M33,72 L47,56 L57,67 L66,57 L77,72"),
            ("stroke", "M67,39 A5,5 0 1,1 66.9,39 Z"),
        ],
    },
    {
        "slug": "music", "package": "org.hzos.apps.music", "label": "HZOS Music",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#2AA0C5",
        "icon_paths": [
            ("stroke", "M62,24 V65 M62,24 L82,19 V60"),
            ("fill", "M61,58 A9,7 0 1,1 60.9,58 Z M81,53 A9,7 0 1,1 80.9,53 Z"),
        ],
    },
    {
        "slug": "calculator", "package": "org.hzos.apps.calculator", "label": "HZOS Calculator",
        "activity": "org.hzos.testapps.DemoActivity", "icon_color": "#5B79A1",
        "icon_paths": [
            ("stroke", "M29,20 H79 Q83,20 83,24 V84 H25 V24 Q25,20 29,20 Z M35,32 H73 V43 H35 Z"),
            ("stroke", "M38,55 H39 M54,55 H55 M70,55 H71 M38,70 H39 M54,70 H55 M70,70 H71"),
        ],
    },
]


def numeric_version(path: pathlib.Path) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in path.name.split("-", 1)[-1].split("."))
    except ValueError:
        return (0,)


def find_sdk() -> pathlib.Path:
    candidates = [os.environ.get("ANDROID_SDK_ROOT"), os.environ.get("ANDROID_HOME"),
                  str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk"))]
    for candidate in candidates:
        if candidate and (pathlib.Path(candidate) / "platforms").is_dir():
            return pathlib.Path(candidate)
    raise RuntimeError("Android SDK not found; set ANDROID_SDK_ROOT to its directory")


def run(command: list[str], *, batch: bool = False, capture: bool = False) -> subprocess.CompletedProcess[str]:
    actual = ["cmd.exe", "/d", "/c", *command] if batch and os.name == "nt" else command
    print("+", subprocess.list2cmdline(actual))
    return subprocess.run(actual, cwd=ROOT, check=True, text=True, encoding="utf-8",
                          errors="replace", stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.STDOUT if capture else None)


def write_icon(app: dict, destination: pathlib.Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    paths = []
    for kind, path_data in app["icon_paths"]:
        if kind == "fill":
            paths.append(f'<path android:fillColor="#FFFFFFFF" android:pathData="{path_data}"/>')
        else:
            paths.append(
                '<path android:fillColor="#00000000" android:strokeColor="#FFFFFFFF" '
                f'android:strokeWidth="5" android:strokeLineCap="round" '
                f'android:strokeLineJoin="round" android:pathData="{path_data}"/>'
            )
    xml = "\n".join([
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"',
        '    android:width="108dp" android:height="108dp"',
        '    android:viewportWidth="108" android:viewportHeight="108">',
        f'    <path android:fillColor="{app["icon_color"]}" '
        'android:pathData="M8,8 H100 Q100,8 100,20 V88 Q100,100 88,100 H20 Q8,100 8,88 V20 Q8,8 20,8 Z"/>',
        *["    " + path for path in paths],
        '</vector>',
        "",
    ])
    destination.write_text(xml, encoding="utf-8")


def write_manifest(app: dict, destination: pathlib.Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    xml = f'''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{app['package']}" android:versionCode="1" android:versionName="1.0">
    <application android:label="{app['label']}" android:icon="@drawable/launcher"
        android:allowBackup="false" android:supportsRtl="true"
        android:theme="@android:style/Theme.Material.NoActionBar">
        <activity android:name="{app['activity']}" android:exported="true"
            android:screenOrientation="unspecified">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
'''
    destination.write_text(xml, encoding="utf-8")


def ensure_keystore() -> None:
    if KEYSTORE.is_file():
        return
    KEYSTORE.parent.mkdir(parents=True, exist_ok=True)
    run(["keytool", "-genkeypair", "-keystore", str(KEYSTORE), "-storepass", "android",
         "-keypass", "android", "-alias", "androiddebugkey", "-keyalg", "RSA",
         "-keysize", "2048", "-validity", "10000", "-dname",
         "CN=HZOS Shell Debug,O=HZOS,C=US"])


def check_apk(app: dict, apk: pathlib.Path, tools: dict[str, pathlib.Path]) -> None:
    aapt2, zipalign, apksigner = tools["aapt2"], tools["zipalign"], tools["apksigner"]
    badging = run([str(aapt2), "dump", "badging", str(apk)], capture=True).stdout
    expected = [
        f"name='{app['package']}'",
        f"application-label:'{app['label']}'",
        f"{app['activity']}",
        "application-icon-160:",
    ]
    for item in expected:
        if item not in badging:
            raise RuntimeError(f"badging check failed for {apk.name}: missing {item!r}\n{badging}")
    print(f"badging OK: {app['package']} / {app['label']} / launcher {app['activity']}")
    resources = run([str(aapt2), "dump", "resources", str(apk)], capture=True).stdout
    if "drawable/launcher" not in resources:
        raise RuntimeError(f"resource dump does not contain the launcher icon for {apk.name}")
    print(f"icon resource OK: {apk.name} drawable/launcher")
    run([str(zipalign), "-c", "-p", "4", str(apk)])
    run([str(apksigner), "verify", "--verbose", str(apk)], batch=True)


def build() -> int:
    sdk = find_sdk()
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
    android_jar = platform / "android.jar"
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    for stale in OUTPUT.glob("hzos-*.apk"):
        stale.unlink()
    manifest_output = OUTPUT / "manifest.json"
    if manifest_output.exists():
        manifest_output.unlink()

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
         "--output", str(dex_dir), str(classes_jar)], batch=True)
    dex = dex_dir / "classes.dex"
    if not dex.is_file():
        raise RuntimeError("d8 completed without producing classes.dex")

    ensure_keystore()
    records = []
    for app in APPS:
        stage = WORK / app["slug"]
        resource_dir = stage / "res" / "drawable"
        write_icon(app, resource_dir / "launcher.xml")
        manifest = stage / "AndroidManifest.xml"
        write_manifest(app, manifest)
        compiled_resources = stage / "resources.zip"
        run([str(tools["aapt2"]), "compile", "--dir", str(stage / "res"),
             "-o", str(compiled_resources)])
        unsigned = stage / "unsigned.apk"
        java_output = stage / "gen"
        java_output.mkdir(parents=True)
        run([str(tools["aapt2"]), "link", "-o", str(unsigned), "-I", str(android_jar),
             "--manifest", str(manifest), "--java", str(java_output),
             "--min-sdk-version", "29", "--target-sdk-version", "34",
             "--version-code", "1", "--version-name", "1.0", "--auto-add-overlay",
             str(compiled_resources)])
        with zipfile.ZipFile(unsigned, "a") as apk_zip:
            apk_zip.write(dex, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)
        aligned = stage / "aligned.apk"
        run([str(tools["zipalign"]), "-f", "-p", "4", str(unsigned), str(aligned)])
        apk = OUTPUT / f"hzos-{app['slug']}.apk"
        run([str(tools["apksigner"]), "sign", "--ks", str(KEYSTORE),
             "--ks-key-alias", "androiddebugkey", "--ks-pass", "pass:android",
             "--key-pass", "pass:android", "--out", str(apk), str(aligned)], batch=True)
        check_apk(app, apk, tools)
        records.append({
            "package": app["package"],
            "label": app["label"],
            "version": "1.0",
            "version_code": 1,
            "activity": app["activity"],
            "apk": apk.name,
            "size_bytes": apk.stat().st_size,
            "sha256": hashlib.sha256(apk.read_bytes()).hexdigest(),
        })
        print(f"Built {apk} ({apk.stat().st_size:,} bytes)")

    manifest_output.write_text(json.dumps({"apps": records}, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {manifest_output} with {len(records)} APK hashes")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(build())
    except (OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        print(f"build failed: {error}", file=sys.stderr)
        raise SystemExit(1)
