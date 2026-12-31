#!/usr/bin/env python3
"""Stage the local Quest 2 Horizon OS UI payload from extracted OTA partitions.

This is an offline, read-only source scanner. It reuses the repository's pure-Python
Ext4Image/Source reader, then writes selected stock files and a provenance manifest to
the ignored artifacts/v71-ui/<build>/ directory. It never accesses a device.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_SOURCE = REPO / "artifacts" / "ota" / "extracted" / "q2_51203760112800150"
DEFAULT_BUILD = "51203760112800150"
VENDOR_READER = REPO / "vendor" / "meta" / "hollywood" / "extract-files.py"
INVENTORY_HELPER = REPO / "ui" / "tools" / "ui_inventory.py"

AUDIO_EXTS = {
    ".3gp", ".3gpp", ".aac", ".ac3", ".aiff", ".alac", ".amr", ".awb",
    ".caf", ".flac", ".m4a", ".m4b", ".mid", ".midi", ".mka", ".mp3",
    ".oga", ".ogg", ".opus", ".qcp", ".wav", ".weba", ".wma", ".wem",
}
FONT_EXTS = {".otf", ".ttc", ".ttf"}
IMAGE_EXTS = {".avif", ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
MODEL_EXTS = {".bin", ".exr", ".glb", ".gltf", ".hdr", ".ktx", ".mtl", ".obj"}
UI_TOKENS = (
    "com.oculus", "oculus", "vrshell", "vrguardian", "vrlockscreen", "metacam",
    "horizon", "systemui", "launcher", "settings", "trackingfidelity", "runtime",
    "platform.providers", "platformprovider", "keyboard", "guardian", "vrservice",
    "systemdriver", "vrdriver", "permissioncontroller", "shell",
)
PLATFORM_LIBS = {
    "libandroid.so", "libc.so", "libdl.so", "libEGL.so", "libGLESv1_CM.so",
    "libGLESv2.so", "libGLESv3.so", "libjnigraphics.so", "liblog.so", "libm.so",
    "libmediandk.so", "libnativewindow.so", "libOpenSLES.so", "libvulkan.so",
}


class StageError(RuntimeError):
    pass


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise StageError(f"cannot load local helper: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def component_for(path: str, package: str | None = None) -> str:
    value = f"{path} {package or ''}".casefold()
    if "vrshell" in value or "oculusshell" in value or "shell" in value:
        return "vrshell"
    if "vrguardian" in value or "guardian" in value or "boundary" in value:
        return "guardian"
    if "vrlockscreen" in value or "lockscreen" in value:
        return "vrlockscreen"
    if "metacam" in value or "camera" in value:
        return "metacam"
    if "vrruntimeservice" in value or "runtime" in value or "vrapi" in value:
        return "vr-runtime"
    if "systemdriver" in value or "system-driver" in value or "vrdriver" in value:
        return "systemdriver"
    if "trackingfidelity" in value or "tracking.fidelity" in value:
        return "tracking-fidelity"
    if "platform.providers" in value or "platformprovider" in value:
        return "platform-providers"
    if "com.oculus.horizon" in value or "horizon" in value:
        return "horizon-services"
    if "systemui" in value:
        return "systemui"
    if "settings" in value:
        return "settings"
    if "launcher" in value:
        return "launcher"
    if "overlay" in value:
        return "resource-overlay"
    return "ui-adjacent"


def is_ui_apk(path: str) -> bool:
    folded = path.casefold().replace("\\", "/")
    parts = folded.split("/")
    if "overlay" in parts:
        return True
    if "framework-res.apk" in folded or "framework-res__" in folded:
        return True
    # Privileged apps contain the stock UI and platform-facing Quest services.
    if "priv-app" in parts:
        return True
    return any(token in folded for token in UI_TOKENS)


def is_priority_apk(path: str) -> bool:
    folded = path.casefold().replace("\\", "/")
    parts = folded.split("/")
    if "overlay" in parts or "framework-res.apk" in folded or "framework-res__" in folded:
        return True
    partition = parts[0] if parts else ""
    if partition in {"system_ext", "product"} and any(part in {"app", "priv-app"} for part in parts):
        return True
    return any(token in folded for token in UI_TOKENS)


def is_external_ui_asset(path: str) -> str | None:
    posix = PurePosixPath(path)
    name = posix.name.casefold()
    suffix = posix.suffix.casefold()
    folded = path.casefold()
    if suffix in AUDIO_EXTS:
        return "audio"
    if "bootanimation" in name and suffix in {".zip", ".desc", ".txt"}:
        return "bootanimation"
    if suffix in FONT_EXTS and any(part.casefold() in {"font", "fonts"} for part in posix.parts):
        return "font"
    if suffix in IMAGE_EXTS and any(token in folded for token in (
        "drawable", "mipmap", "icon", "wallpaper", "environment", "skybox",
        "background", "vrshell", "oculus", "launcher",
    )):
        return "image"
    if suffix in MODEL_EXTS and any(token in folded for token in (
        "environment", "skybox", "scene", "model", "world", "home", "shell", "oculus",
    )):
        return "environment_asset"
    return None


def safe_output(path: Path) -> Path:
    output = path.expanduser().resolve()
    root = (REPO / "artifacts" / "v71-ui").resolve()
    if not output.is_relative_to(root):
        raise StageError(f"output must be below the local artifacts/v71-ui directory: {output}")
    return output


def stage_stream(source, source_path: str, output: Path, rel: str, *, component: str,
                 package: str | None, category: str, member: str | None = None) -> dict:
    target = output / "files" / Path(rel)
    if not target.resolve().is_relative_to((output / "files").resolve()):
        raise StageError(f"unsafe output path from source: {rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with target.open("wb") as destination:
        if member is None:
            chunks = source.chunks(source_path)
        else:
            chunks = (member,)
        for chunk in chunks:
            destination.write(chunk)
            digest.update(chunk)
    source_partition = source_path.split("/", 1)[0]
    provenance = source_path if member is None else f"{source_path}!/{member}"
    return {
        "component": component,
        "package": package,
        "source_partition": source_partition,
        "source_path": provenance,
        "staged_path": (Path("files") / rel).as_posix(),
        "size_bytes": target.stat().st_size,
        "sha256": digest.hexdigest(),
        "category": category,
    }


def archive_to_temp(source, path: str, temp_path: Path) -> None:
    with temp_path.open("wb") as destination:
        for chunk in source.chunks(path):
            destination.write(chunk)


def apk_assets(apk_path: Path, source_path: str, dest: Path, component: str,
               package: str | None) -> list[dict]:
    records = []
    try:
        archive = zipfile.ZipFile(apk_path)
    except (OSError, zipfile.BadZipFile):
        return records
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            member = info.filename.replace("\\", "/")
            member_posix = PurePosixPath(member)
            if member_posix.is_absolute() or ".." in member_posix.parts:
                continue
            suffix = member_posix.suffix.casefold()
            folded = member.casefold()
            category = None
            if suffix in AUDIO_EXTS:
                category = "audio_apk"
            elif re.search(r"(?:^|/)res/(?:drawable|mipmap)[^/]*/", folded):
                category = "icon_drawable"
            elif suffix in IMAGE_EXTS and any(token in folded for token in (
                "icon", "drawable", "mipmap", "wallpaper", "environment", "skybox",
            )):
                category = "icon_drawable"
            elif suffix in MODEL_EXTS and any(token in folded for token in (
                "environment", "skybox", "scene", "model", "world", "home", "shell",
            )):
                category = "environment_asset"
            elif suffix == ".so" and re.match(r"^lib/(?:arm64-v8a|armeabi-v7a)/", folded):
                category = "apk_native_library"
            if category is None:
                continue
            apk_member_root = PurePosixPath("_apk_members") / PurePosixPath(f"{source_path}.members")
            rel = (apk_member_root / member_posix).as_posix()
            target = dest / "files" / Path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(info) as src, target.open("wb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
                    digest.update(chunk)
            records.append({
                "component": component,
                "package": package,
                "source_partition": source_path.split("/", 1)[0],
                "source_path": f"{source_path}!/{member}",
                "staged_path": Path("files", rel).as_posix(),
                "size_bytes": target.stat().st_size,
                "sha256": digest.hexdigest(),
                "category": category,
            })
    return records


def resolve_native_dependencies(source, apk_paths: list[str], vendor_reader, paths_by_name: dict[str, list[str]]) -> tuple[set[str], list[dict]]:
    """Find ELF DT_NEEDED libraries and resolve APK-local libraries before partition files."""
    requested: list[tuple[str, str]] = []
    embedded_by_apk: dict[str, dict[str, tuple[str, object]]] = {}
    for apk_path in apk_paths:
        try:
            data = source.read(apk_path)
            with zipfile.ZipFile(__import__("io").BytesIO(data)) as archive:
                local_libraries = embedded_by_apk.setdefault(apk_path, {})
                for info in archive.infolist():
                    if info.is_dir() or not info.filename.casefold().endswith(".so"):
                        continue
                    libdata = archive.read(info)
                    elf = vendor_reader.parse_elf(libdata) if len(libdata) >= 64 else None
                    if elf and elf.is_android:
                        local_libraries.setdefault(PurePosixPath(info.filename).name, (info.filename, elf))
                        requested.extend((apk_path, name) for name in elf.needed)
        except (OSError, zipfile.BadZipFile, KeyError):
            continue

    pending = list(requested)
    found: set[str] = set()
    processed_embedded: set[tuple[str, str]] = set()
    evidence: list[dict] = []
    while pending:
        requester, libname = pending.pop()
        if libname in PLATFORM_LIBS:
            evidence.append({"requester": requester, "needed": libname, "resolution": "Android platform library"})
            continue
        local = embedded_by_apk.get(requester, {}).get(libname)
        if local:
            member, elf = local
            evidence.append({"requester": requester, "needed": libname,
                             "resolution": f"embedded in same APK: {requester}!/{member}"})
            marker = (requester, member)
            if marker not in processed_embedded:
                processed_embedded.add(marker)
                pending.extend((requester, needed) for needed in elf.needed)
            continue
        candidates = paths_by_name.get(libname, [])
        requester_partition = requester.split("/", 1)[0]
        order = ([requester_partition, "system_ext", "product", "system", "vendor", "odm"]
                 if requester_partition in {"system", "system_ext", "product"}
                 else [requester_partition, "vendor", "odm", "system_ext", "product", "system"])
        rank = {name: index for index, name in enumerate(order)}
        candidates = sorted(candidates, key=lambda p: (rank.get(p.split("/", 1)[0], 99), p))
        if not candidates:
            evidence.append({"requester": requester, "needed": libname, "resolution": "unresolved in extracted partitions"})
            continue
        chosen = candidates[0]
        evidence.append({"requester": requester, "needed": libname, "resolution": chosen})
        if chosen in found:
            continue
        found.add(chosen)
        try:
            elf = vendor_reader.parse_elf(source.read(chosen))
        except OSError:
            elf = None
        if elf and elf.is_android:
            pending.extend((chosen, needed) for needed in elf.needed)
    return found, evidence


def clean_previous(output: Path) -> None:
    manifest_path = output / "manifest.json"
    if not manifest_path.is_file():
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StageError(f"refusing to overwrite output with unreadable manifest {manifest_path}: {exc}")
    root = (output / "files").resolve()
    for record in manifest.get("files", []):
        relative = record.get("staged_path")
        if not relative:
            continue
        target = (output / relative).resolve()
        if target.is_relative_to(root) and target.is_file():
            target.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, default=DEFAULT_SOURCE,
                        help="payload-dumper output with partition images or unpacked partition roots")
    parser.add_argument("--build", default=DEFAULT_BUILD, help="stock build id, used as the output directory")
    parser.add_argument("--output", type=Path, help="output directory under artifacts/v71-ui (default: <build>)")
    parser.add_argument("--skip-apk-members", action="store_true",
                        help="skip extracting APK-contained sounds/icons/models (APKs are still staged)")
    parser.add_argument("--priority-only", action="store_true",
                        help="stage core Quest/system UI APKs plus all external sounds/assets; record omitted candidates")
    args = parser.parse_args(argv)
    source_root = args.source.expanduser().resolve()
    output = safe_output(args.output or (REPO / "artifacts" / "v71-ui" / args.build))
    if not source_root.is_dir():
        print(f"extract_v71_ui: source directory not found: {source_root}", file=sys.stderr)
        return 2
    try:
        vendor_reader = load_module(VENDOR_READER, "hzos_vendor_extract_files")
        inventory_helper = load_module(INVENTORY_HELPER, "hzos_ui_inventory")
        source = vendor_reader.Source(source_root)
        try:
            all_paths = []
            for partition in source.trees:
                print(f"Indexing {partition} partition paths...", flush=True)
                partition_paths = source.paths(partition)
                all_paths.extend(partition_paths)
                print(f"  found {len(partition_paths)} files", flush=True)
            all_paths.sort()
            all_apk_candidates = [path for path in all_paths if path.casefold().endswith(".apk") and is_ui_apk(path)]
            apk_paths = ([path for path in all_apk_candidates if is_priority_apk(path)]
                         if args.priority_only else all_apk_candidates)
            omitted_apks = sorted(set(all_apk_candidates) - set(apk_paths))
            print(f"Found {len(all_apk_candidates)} UI/service/overlay APK candidates; staging {len(apk_paths)} across {len(source.trees)} partitions", flush=True)
            # Build a basename index for dependency closure, without materializing the files.
            libs_by_name: dict[str, list[str]] = {}
            for path in all_paths:
                base = PurePosixPath(path).name
                if base.casefold().endswith(".so") and "/lib" in path.casefold():
                    libs_by_name.setdefault(base, []).append(path)

            output.mkdir(parents=True, exist_ok=True)
            clean_previous(output)
            (output / "files").mkdir(exist_ok=True)
            records: list[dict] = []
            apk_records: dict[str, dict] = {}
            with tempfile.TemporaryDirectory(prefix="hzos-v71-stage-") as temp_dir:
                temp_root = Path(temp_dir)
                for source_path in all_paths:
                    suffix = PurePosixPath(source_path).suffix.casefold()
                    if suffix != ".apk":
                        category = is_external_ui_asset(source_path)
                        if category:
                            component = component_for(source_path)
                            rel = source_path
                            records.append(stage_stream(source, source_path, output, rel,
                                                        component=component, package=None, category=category))
                        continue
                    if source_path not in apk_paths:
                        continue
                    print(f"Staging APK: {source_path}", flush=True)
                    rel = source_path
                    staged_record = stage_stream(source, source_path, output, rel,
                                                 component=component_for(source_path), package=None,
                                                 category="overlay_apk" if "/overlay/" in source_path.casefold() else "apk")
                    staged_apk = output / staged_record["staged_path"]
                    details = inventory_helper.parse_apk_manifest(staged_apk)
                    package = details.get("package")
                    component = component_for(source_path, package)
                    staged_record["package"] = package
                    staged_record["component"] = component
                    staged_record["manifest"] = {
                        "parse_method": details.get("manifest_parse"),
                        "target_package": details.get("target_package"),
                        "permissions": details.get("permissions", []),
                        "activities": details.get("activities", []),
                        "min_sdk": details.get("min_sdk"),
                        "target_sdk": details.get("target_sdk"),
                        "is_overlay": details.get("is_overlay", False),
                    }
                    records.append(staged_record)
                    apk_records[source_path] = staged_record
                    if not args.skip_apk_members:
                        records.extend(apk_assets(staged_apk, source_path, output, component, package))

                print(f"Staged APKs and standalone assets ({len(records)} files); resolving native dependencies...", flush=True)
                dependencies, dependency_evidence = resolve_native_dependencies(source, apk_paths,
                                                                                 vendor_reader, libs_by_name)
                # Also include recognizable Meta/VR native libraries loaded dynamically by stock apps.
                named_libs = {
                    path for path in all_paths if PurePosixPath(path).name.casefold().endswith(".so")
                    and re.search(r"oculus|horizon|vrapi|guardian|tracking|composer|metacam|vrservice|vrdriver|systemdriver|vrruntime",
                                  PurePosixPath(path).name.casefold())
                }
                for source_path in sorted(dependencies | named_libs):
                    if any(record.get("source_path") == source_path for record in records):
                        continue
                    records.append(stage_stream(source, source_path, output, source_path,
                                                component=component_for(source_path), package=None,
                                                category="native_library"))

            # Companion oat artifacts can help explain stock app packaging, but Android 12
            # compiled caches are not assumed runnable on the Android 14 target.
            apk_parents = {PurePosixPath(path).parent for path in apk_paths}
            apk_stems = {PurePosixPath(path).stem for path in apk_paths}
            for path in all_paths:
                posix = PurePosixPath(path)
                if posix.parent in apk_parents and posix.suffix.casefold() in {".odex", ".vdex", ".art", ".dm"} and posix.stem in apk_stems:
                    records.append(stage_stream(source, path, output, path,
                                                component=component_for(path), package=None,
                                                category="dex_cache"))

            records.sort(key=lambda item: (item["category"], item["source_path"].casefold()))
            android_version = "12" if args.build == "51203760112800150" else ("14" if args.build == "52371960014100150" else None)
            packages = {}
            for record in records:
                if record.get("package") and record.get("category") in {"apk", "overlay_apk"}:
                    packages.setdefault(record["package"], {
                        "component": record["component"],
                        "source_paths": [],
                    })["source_paths"].append(record["source_path"])
            manifest = {
                "schema_version": 1,
                "build_id": args.build,
                "android_version": android_version,
                "source_root": str(source_root),
                "generated_by": str(Path(__file__).resolve()),
                "coverage": {
                    "mode": "priority-only" if args.priority_only else "all-candidates",
                    "candidate_apk_count": len(all_apk_candidates),
                    "staged_apk_count": len(apk_paths),
                    "omitted_apk_paths": omitted_apks,
                },
                "files": records,
                "packages": packages,
                "native_dependency_resolution": dependency_evidence,
                "notes": [
                    "All staged firmware/APK/assets are local research copies; do not redistribute or commit.",
                    "APK-contained icons, sounds, models and native libraries are also extracted under files/_apk_members/<apk-path>.members/.",
                    "Dependency closure follows ELF DT_NEEDED; libraries loaded only by name at runtime may need manual review.",
                ],
            }
            (output / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            counts: dict[str, int] = {}
            for record in records:
                counts[record["category"]] = counts.get(record["category"], 0) + 1
            print(f"Staged {len(records)} files to {output}")
            for category, count in sorted(counts.items()):
                print(f"  {category}: {count}")
            print(f"Identified {len(packages)} APK packages; manifest: {output / 'manifest.json'}")
            return 0
        finally:
            source.close()
    except (OSError, StageError, vendor_reader.ExtractError if 'vendor_reader' in locals() else RuntimeError) as exc:
        print(f"extract_v71_ui: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
