#!/usr/bin/env python3
"""Build the HZOS v71ui VrShell APK offline (for local authorized testing only).

Starting from the pulled v71 VrShell.apk and the four Oculus framework jars,
this tool reproduces every binary artifact used by the DSU system_ext staging:

  1. Merges com.oculus.os.platform.jar's classes.dex with vros-framework.jar's
     classes.dex into ONE dex via d8 --min-api 29 and writes
     <work>/hzos_platform_merged_single.jar. A shared library only loads its
     primary classes.dex, so the merged jar is what lets VrShell (which adds
     <uses-library com.oculus.os.platform>) resolve both platform and vros classes.
  2. Patches VrShell's binary manifest: inserts
       <uses-library android:name="com.oculus.os.platform" android:required="false"/>
     and declares com.oculus.permission.READ_FOCUS_STATE as a normal permission
     (see patch_vrshell_manifest.py / add_manifest_permissions.py).
  3. Appends classes3.dex (vros-framework), classes4.dex (oculus-system-services)
     and classes5.dex (ocui) after the stock classes.dex / classes2.dex.
  4. Applies the five HZOS compatibility instruction patches
     (patch_vrshell_v71ui.py).
  5. Page-aligns with `zipalign -p -f 4` (required so the embedded .so files
     can be mapped directly from the APK) and signs with the HZOS debug keystore.

Inputs live under ignored artifacts/; nothing proprietary is written to tracked
paths. Requires Android SDK build-tools (d8, zipalign, apksigner) and a JDK.

Example:
    python ui/v71-port/build_vrshell_v71ui.py
    python ui/v71-port/build_vrshell_v71ui.py --jars-dir artifacts/v71-quick/jars
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import add_manifest_permissions  # noqa: E402
import dex_patch  # noqa: E402
import patch_vrshell_manifest  # noqa: E402
import patch_vrshell_v71ui  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_VRSHELL = REPO / "artifacts" / "v71-quick" / "apks" / "VrShell.apk"
DEFAULT_JARS_DIR = REPO / "artifacts" / "v71-quick" / "jars"
DEFAULT_WORK_DIR = REPO / "artifacts" / "v71-quick" / "work"
DEFAULT_KEYSTORE = REPO / "ui" / "hzos-shell" / "build" / "debug.keystore"
KEY_ALIAS = "androiddebugkey"
KEYSTORE_PASSWORD = "android"

JARS = {
    "platform": "com.oculus.os.platform.jar",
    "vros": "vros-framework.jar",
    "system_services": "oculus-system-services.jar",
    "ocui": "ocui.jar",
}
EXTRA_DEX = (
    ("classes3.dex", "vros"),
    ("classes4.dex", "system_services"),
    ("classes5.dex", "ocui"),
)
DECLARED_PERMISSIONS = ["com.oculus.permission.READ_FOCUS_STATE"]
MERGED_JAR_MANIFEST = b"Manifest-Version: 1.0\nCreated-By: soong_zip\n\n"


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


def run(command: list[str], *, batch: bool = False, cwd: pathlib.Path | None = None) -> None:
    actual = ["cmd.exe", "/d", "/c", *command] if batch and os.name == "nt" else command
    print("+", subprocess.list2cmdline(actual), flush=True)
    subprocess.run(actual, cwd=cwd, check=True)


def jar_dex(path: pathlib.Path) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read("classes.dex")


def build_merged_platform_jar(jars_dir: pathlib.Path, dst_jar: pathlib.Path, build_tools: pathlib.Path,
                              scratch: pathlib.Path) -> bytes:
    """Merge platform + vros dex into one classes.dex with d8; returns the dex bytes."""
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    inputs = []
    for key in ("platform", "vros"):
        dex = scratch / f"{key}.dex"
        dex.write_bytes(jar_dex(jars_dir / JARS[key]))
        inputs.append(str(dex))
    out_dir = scratch / "out"
    out_dir.mkdir()
    d8 = build_tools / ("d8.bat" if os.name == "nt" else "d8")
    run([str(d8), "--min-api", "29", "--output", str(out_dir), *inputs], batch=os.name == "nt")
    merged = (out_dir / "classes.dex").read_bytes()
    dex_patch.write_zip_entries(
        dst_jar,
        [("META-INF/MANIFEST.MF", MERGED_JAR_MANIFEST), ("classes.dex", merged)],
        compression=zipfile.ZIP_DEFLATED,
    )
    return merged


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vrshell", type=pathlib.Path, default=DEFAULT_VRSHELL)
    parser.add_argument("--jars-dir", type=pathlib.Path, default=DEFAULT_JARS_DIR)
    parser.add_argument("--work-dir", type=pathlib.Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--keystore", type=pathlib.Path, default=DEFAULT_KEYSTORE)
    args = parser.parse_args(argv)

    for required in (args.vrshell, args.keystore, *(args.jars_dir / name for name in JARS.values())):
        if not required.is_file():
            print(f"error: missing input {required}", file=sys.stderr)
            return 2

    build_tools = find_build_tools(find_sdk())
    args.work_dir.mkdir(parents=True, exist_ok=True)
    scratch = args.work_dir / "build"

    # 1. Single-dex merged platform+vros shared library jar.
    merged_jar = args.work_dir / "hzos_platform_merged_single.jar"
    merged_dex = build_merged_platform_jar(args.jars_dir, merged_jar, build_tools, scratch / "platform")
    print(f"merged platform jar: {merged_jar.name} classes.dex {len(merged_dex):,} bytes "
          f"sha256 {hashlib.sha256(merged_dex).hexdigest()[:16]}")

    # 2. Manifest: uses-library first, then normal permission declarations.
    with zipfile.ZipFile(args.vrshell) as archive:
        manifest = archive.read("AndroidManifest.xml")
    manifest = patch_vrshell_manifest.patch_manifest(manifest)
    manifest = add_manifest_permissions.patch_manifest(manifest, DECLARED_PERMISSIONS)

    # 3 + 4. Stock dex patched in memory, extra dex appended as classes3-5.
    with zipfile.ZipFile(args.vrshell) as archive:
        blobs = {name: bytearray(archive.read(name)) for name in ("classes.dex", "classes2.dex")}
    patch_vrshell_v71ui.patch_dex_blobs(blobs)
    overrides = {"AndroidManifest.xml": manifest, **{name: bytes(blob) for name, blob in blobs.items()}}
    additions = {dex_name: jar_dex(args.jars_dir / JARS[jar_key]) for dex_name, jar_key in EXTRA_DEX}

    unsigned = args.work_dir / "VrShell-v71ui-unsigned.apk"
    count = dex_patch.rewrite_apk(
        args.vrshell, unsigned, overrides, additions, strip_signatures=True, force_deflate={"AndroidManifest.xml"}
    )
    print(f"wrote {unsigned.name} ({unsigned.stat().st_size:,} bytes, {count} entries)")

    # 5. Page-align (so embedded libs can load directly) and sign.
    aligned = args.work_dir / "VrShell-v71ui-aligned.apk"
    resigned = args.work_dir / "VrShell-v71ui-resigned.apk"
    suffix = ".exe" if os.name == "nt" else ""
    run([str(build_tools / f"zipalign{suffix}"), "-p", "-f", "4", str(unsigned), str(aligned)])
    run([
        str(build_tools / ("apksigner.bat" if os.name == "nt" else "apksigner")), "sign",
        "--ks", str(args.keystore), "--ks-key-alias", KEY_ALIAS,
        "--ks-pass", f"pass:{KEYSTORE_PASSWORD}", "--key-pass", f"pass:{KEYSTORE_PASSWORD}",
        "--out", str(resigned), str(aligned),
    ], batch=os.name == "nt")

    for path in (merged_jar, unsigned, resigned):
        print(f"{path.name}: {path.stat().st_size:,} bytes sha256 {sha256(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
