#!/usr/bin/env python3
"""Build the HZOS Shell APK using only the locally installed Android SDK."""
from __future__ import annotations

import os
import pathlib
import json
import shutil
import subprocess
import sys
import zipfile


ROOT = pathlib.Path(__file__).resolve().parents[2]
APP = pathlib.Path(__file__).resolve().parent
BUILD = APP / "build"
V71_BUILD = "51203760112800150"
DEFAULT_V71_UI_ROOT = ROOT / "artifacts" / "v71-ui" / V71_BUILD


# Source paths are from the v71 extraction manifest. These local-only resources are copied
# into BUILD at build time and are never part of the tracked source tree.
V71_RESOURCES = {
    "raw/hzos_environment.jpg": "system_ext/priv-app/ShellEnv/ShellEnv.apk!/assets/skybox1.jpg",
    "raw/hzos_ui_press.ogg": "system_ext/priv-app/VrShell/VrShell.apk!/assets/audio/shell_ui_button_general.ogg",
    "raw/hzos_ui_show.ogg": "system_ext/priv-app/VrShell/VrShell.apk!/assets/audio/shell_ui_show.ogg",
    "raw/hzos_ui_hide.ogg": "system_ext/priv-app/VrShell/VrShell.apk!/assets/audio/shell_ui_hide.ogg",
}


def find_sdk() -> pathlib.Path:
    candidates = [os.environ.get("ANDROID_SDK_ROOT"), os.environ.get("ANDROID_HOME"),
                  str(pathlib.Path.home() / ("AppData/Local/Android/Sdk" if os.name == "nt" else "Android/Sdk"))]
    for candidate in candidates:
        if candidate and (pathlib.Path(candidate) / "platforms").is_dir():
            return pathlib.Path(candidate)
    raise RuntimeError("Android SDK not found; set ANDROID_SDK_ROOT to its directory")


def run(command: list[str], *, batch: bool = False) -> None:
    actual = ["cmd.exe", "/d", "/c", *command] if batch and os.name == "nt" else command
    print("+", subprocess.list2cmdline(actual))
    subprocess.run(actual, cwd=APP, check=True)


def write_classes_jar(classes: pathlib.Path, jar_path: pathlib.Path) -> None:
    with zipfile.ZipFile(jar_path, "w", zipfile.ZIP_DEFLATED) as jar:
        for class_file in sorted(classes.rglob("*.class")):
            jar.write(class_file, class_file.relative_to(classes).as_posix())


def stage_v71_resources(destination: pathlib.Path) -> int:
    """Copy selected extracted v71 resources into the ignored APK build directory."""
    v71_root = pathlib.Path(os.environ.get("HZOS_V71_UI_ROOT", str(DEFAULT_V71_UI_ROOT)))
    manifest_path = v71_root / "manifest.json"
    if not manifest_path.is_file():
        print(f"v71 UI assets unavailable at {v71_root}; using a plain backdrop and silent UI")
        return 0

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("build_id") != V71_BUILD:
            raise RuntimeError(f"{v71_root} is build {manifest.get('build_id')}, not Quest 2 v71 {V71_BUILD}")
        records = manifest.get("files", [])
        staged_by_source = {
            record.get("source_path"): record.get("staged_path")
            for record in records
            if isinstance(record, dict)
        }
    except (OSError, ValueError, AttributeError) as error:
        print(f"v71 UI manifest could not be read ({error}); using a plain backdrop and silent UI")
        return 0

    copied = 0
    v71_root_resolved = v71_root.resolve()
    for output_name, source_name in V71_RESOURCES.items():
        staged_name = staged_by_source.get(source_name)
        if not staged_name:
            print(f"v71 asset not listed in manifest: {source_name}")
            continue
        source = (v71_root / staged_name).resolve()
        try:
            source.relative_to(v71_root_resolved)
        except ValueError:
            print(f"v71 asset path escapes its root; skipping: {staged_name}")
            continue
        if not source.is_file():
            print(f"v71 asset missing from staged files: {staged_name}")
            continue
        output = destination / pathlib.PurePosixPath(output_name)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, output)
        copied += 1
        print(f"staged v71 {output_name} <= {source_name}")
    return copied


def main() -> int:
    sdk = find_sdk()
    platforms = sorted((sdk / "platforms").glob("android-*"), reverse=True)
    platform = next((p for p in platforms if (p / "android.jar").is_file()), None)
    if platform is None:
        raise RuntimeError(f"No Android platform android.jar found under {sdk / 'platforms'}")
    build_tools = sorted((sdk / "build-tools").glob("*"), reverse=True)
    build_tools = [p for p in build_tools if (p / "aapt2.exe").exists() or (p / "aapt2").exists()]
    if not build_tools:
        raise RuntimeError(f"No Android build-tools found under {sdk / 'build-tools'}")
    tools = build_tools[0]
    suffix = ".exe" if os.name == "nt" else ""
    aapt2 = tools / f"aapt2{suffix}"
    zipalign = tools / f"zipalign{suffix}"
    d8 = tools / ("d8.bat" if os.name == "nt" else "d8")
    apksigner = tools / ("apksigner.bat" if os.name == "nt" else "apksigner")
    manifest = APP / "AndroidManifest.xml"
    android_jar = platform / "android.jar"

    # Keep the local debug.keystore between builds so `adb install -r` updates work.
    if BUILD.exists():
        for leftover in ("gen", "classes", "dex", "generated-res"):
            shutil.rmtree(BUILD / leftover, ignore_errors=True)
        for leftover_file in ("resources.zip", "unsigned.apk", "aligned.apk", "classes.jar",
                              "generated-resources.zip",
                              "hzos-shell-debug.apk", "hzos-shell-debug.apk.idsig"):
            try:
                (BUILD / leftover_file).unlink()
            except FileNotFoundError:
                pass
    for subdir in ("gen", "classes", "dex"):
        (BUILD / subdir).mkdir(parents=True, exist_ok=True)

    compiled_resources = BUILD / "resources.zip"
    generated_resources = BUILD / "generated-resources.zip"
    generated_res_dir = BUILD / "generated-res"
    unsigned = BUILD / "unsigned.apk"
    linked_java = BUILD / "gen"
    run([str(aapt2), "compile", "--dir", str(APP / "res"), "-o", str(compiled_resources)])
    staged_count = stage_v71_resources(generated_res_dir)
    resource_archives = [str(compiled_resources)]
    if staged_count:
        run([str(aapt2), "compile", "--dir", str(generated_res_dir), "-o", str(generated_resources)])
        resource_archives.append(str(generated_resources))
    link_command = [str(aapt2), "link", "-o", str(unsigned), "-I", str(android_jar),
         "--manifest", str(manifest), "--java", str(linked_java),
         "--min-sdk-version", "29", "--target-sdk-version", "34",
         "--version-code", "4", "--version-name", "0.4", "--auto-add-overlay",
         *resource_archives]
    run(link_command)

    java_files = sorted((APP / "src").rglob("*.java")) + sorted(linked_java.rglob("*.java"))
    classes = BUILD / "classes"
    run(["javac", "-encoding", "UTF-8", "-source", "8", "-target", "8",
         "-classpath", str(android_jar), "-d", str(classes), *map(str, java_files)])
    classes_jar = BUILD / "classes.jar"
    write_classes_jar(classes, classes_jar)
    run([str(d8), "--min-api", "29", "--lib", str(android_jar), "--output",
         str(BUILD / "dex"), str(classes_jar)], batch=True)
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(BUILD / "dex" / "classes.dex", "classes.dex")

    aligned = BUILD / "aligned.apk"
    run([str(zipalign), "-f", "4", str(unsigned), str(aligned)])
    keystore = BUILD / "debug.keystore"
    if not keystore.exists():
        run(["keytool", "-genkeypair", "-keystore", str(keystore), "-storepass", "android",
             "-keypass", "android", "-alias", "androiddebugkey", "-keyalg", "RSA",
             "-keysize", "2048", "-validity", "10000", "-dname",
             "CN=HZOS Shell Debug,O=HZOS,C=US"])
    output = BUILD / "hzos-shell-debug.apk"
    run([str(apksigner), "sign", "--ks", str(keystore), "--ks-key-alias", "androiddebugkey",
         "--ks-pass", "pass:android", "--key-pass", "pass:android", "--out", str(output),
         str(aligned)], batch=True)
    run([str(apksigner), "verify", "--verbose", str(output)], batch=True)
    print(f"Built {output} ({output.stat().st_size:,} bytes; staged {staged_count}/{len(V71_RESOURCES)} v71 assets)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"build failed: {error}", file=sys.stderr)
        raise SystemExit(1)
