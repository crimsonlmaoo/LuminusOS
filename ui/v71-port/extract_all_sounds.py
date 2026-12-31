#!/usr/bin/env python3
"""Extract every recognized sound file from all partitions and package archives."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
VENDOR_READER = REPO / "vendor" / "meta" / "hollywood" / "extract-files.py"
AUDIO_EXTS = {
    ".3gp", ".3gpp", ".aac", ".ac3", ".aiff", ".alac", ".amr", ".awb",
    ".caf", ".flac", ".m4a", ".m4b", ".mid", ".midi", ".mka", ".mp3",
    ".oga", ".ogg", ".opus", ".qcp", ".wav", ".weba", ".wma", ".wem",
}
AUDIO_HINTS = ("audio", "sound", "sfx", "ringtone", "notification", "alarm", "keypress", "voice")


class SoundExtractionError(RuntimeError):
    pass


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise SoundExtractionError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def safe_member(name: str) -> PurePosixPath | None:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        return None
    if ":" in path.parts[0]:
        return None
    return path


def has_audio_signature(data: bytes) -> bool:
    if data.startswith((b"OggS", b"fLaC", b"ID3")):
        return True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] in {b"WAVE", b"QLCM"}:
        return True
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return True
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xF6) == 0xF0:  # ADTS AAC
        return True
    if len(data) >= 3 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:  # raw MP3 frame
        return True
    return data.startswith(bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c"))  # ASF/WMA


def write_asset(root: Path, relative: PurePosixPath, data: bytes) -> tuple[str, str]:
    destination = root.joinpath(*relative.parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as stream:
        stream.write(data)
    return destination.relative_to(root).as_posix(), hashlib.sha256(data).hexdigest()


def extract_build(manifest_path: Path, build_root: Path, reader, records: list[dict]) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    build = str(manifest["build_id"])
    source = reader.Source(Path(manifest["source_root"]))
    source_paths: list[str] = []
    try:
        for partition in source.trees:
            source_paths.extend(source.paths(partition))
        source_paths.sort(key=str.casefold)
        standalone = [p for p in source_paths if PurePosixPath(p).suffix.casefold() in AUDIO_EXTS]
        archive_paths = [p for p in source_paths if PurePosixPath(p).suffix.casefold() in {".apk", ".zip", ".jar"}]
        print(f"{build}: scanning {len(standalone)} standalone audio files and {len(archive_paths)} APK/ZIP/JAR archives", flush=True)

        output_base = PurePosixPath(build)
        for path in standalone:
            data = source.read(path)
            relative = output_base / PurePosixPath(path)
            staged, digest = write_asset(build_root, relative, data)
            records.append({
                "build_id": build,
                "source_partition": path.split("/", 1)[0],
                "source_path": path,
                "source_apk": None,
                "apk_member": None,
                "staged_path": staged,
                "size_bytes": len(data),
                "sha256": digest,
                "detection": "file extension",
            })

        scan_errors: list[str] = []
        for index, archive_path in enumerate(archive_paths, 1):
            if index == 1 or index % 25 == 0 or index == len(archive_paths):
                print(f"{build}: archive scan {index}/{len(archive_paths)}", flush=True)
            try:
                archive_data = source.read(archive_path)
                with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        member = safe_member(info.filename)
                        if member is None:
                            continue
                        extension_match = member.suffix.casefold() in AUDIO_EXTS
                        hinted = any(token in info.filename.casefold() for token in AUDIO_HINTS)
                        if not extension_match and not hinted:
                            continue
                        data = archive.read(info)
                        if not extension_match and not has_audio_signature(data):
                            continue
                        archive_kind = "_apk_members" if PurePosixPath(archive_path).suffix.casefold() == ".apk" else "_archive_members"
                        relative = output_base / archive_kind / PurePosixPath(f"{archive_path}.members") / member
                        staged, digest = write_asset(build_root, relative, data)
                        records.append({
                            "build_id": build,
                            "source_partition": archive_path.split("/", 1)[0],
                            "source_path": f"{archive_path}!/{member.as_posix()}",
                            "source_archive": archive_path,
                            "source_apk": archive_path if PurePosixPath(archive_path).suffix.casefold() == ".apk" else None,
                            "archive_member": member.as_posix(),
                            "staged_path": staged,
                            "size_bytes": len(data),
                            "sha256": digest,
                            "detection": "file extension" if extension_match else "audio signature and path hint",
                        })
            except (OSError, KeyError, zipfile.BadZipFile) as exc:
                scan_errors.append(f"{archive_path}: {exc}")
        if scan_errors:
            raise SoundExtractionError("APK scan errors: " + "; ".join(scan_errors[:12]))
        return {"build_id": build, "partition_file_count": len(source_paths),
                "standalone_audio_count": len(standalone), "archive_count": len(archive_paths)}
    finally:
        source.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", action="append", required=True,
                        help="staged build manifest; repeat once per build to include")
    parser.add_argument("--output", type=Path,
                        default=REPO / "artifacts" / "v71-ui" / "Sounds",
                        help="new output directory named Sounds")
    parser.add_argument("--replace", action="store_true",
                        help="replace the existing output directory after a successful extraction")
    args = parser.parse_args(argv)
    output = args.output.expanduser().resolve()
    try:
        output.relative_to((REPO / "artifacts").resolve())
    except ValueError:
        print(f"refusing to write outside artifacts/: {output}", file=sys.stderr)
        return 2
    partial = output.with_name(output.name + ".partial")
    backup = output.with_name(output.name + ".previous")
    if partial.exists() or (output.exists() and not args.replace):
        print(f"refusing to overwrite existing output or partial directory: {output}", file=sys.stderr)
        return 2
    if output.exists() and backup.exists():
        print(f"refusing to overwrite backup directory: {backup}", file=sys.stderr)
        return 2

    try:
        reader = load_module(VENDOR_READER, "hzos_vendor_reader_for_sounds")
        partial.mkdir(parents=True)
        records: list[dict] = []
        builds = [extract_build(Path(value).expanduser().resolve(), partial, reader, records)
                  for value in args.manifest]
        records.sort(key=lambda item: (item["build_id"], item["source_path"].casefold()))
        total_size = sum(item["size_bytes"] for item in records)
        (partial / "manifest.json").write_text(json.dumps({
            "schema_version": 1,
            "builds": builds,
            "sound_count": len(records),
            "total_size_bytes": total_size,
            "files": records,
            "notes": [
                "Includes audio-extension files from all five partitions and every APK, ZIP, and JAR archive in each source image.",
                "Archive members with unknown extensions are included when their path hints at audio and their file header matches a recognized audio container.",
                "Original stock sounds are proprietary local research assets; this folder is for inspection and must not be redistributed.",
            ],
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (partial / "README.txt").write_text(
            "Quest audio inspection folder\n\n"
            "Each build ID has its own directory. Standalone sounds mirror their partition paths.\n"
            "APK sounds live under _apk_members; ZIP/JAR sounds live under _archive_members.\n"
            "Both archive folders preserve the source archive path and member path.\n"
            "manifest.json records the source path, size, SHA-256, and detection method for every file.\n"
            "These are local proprietary firmware assets; do not redistribute them.\n",
            encoding="utf-8",
        )
        if output.exists():
            os.replace(output, backup)
            try:
                os.replace(partial, output)
            except OSError:
                os.replace(backup, output)
                raise
            if backup.resolve().parent != output.parent or backup.name != output.name + ".previous":
                raise SoundExtractionError(f"unexpected backup path: {backup}")
            shutil.rmtree(backup)
        else:
            os.replace(partial, output)
        print(f"Extracted {len(records)} sounds ({total_size} bytes) into {output}")
        for item in builds:
            print(f"  build {item['build_id']}: {item['standalone_audio_count']} standalone files, scanned {item['archive_count']} archives")
        print(f"  index: {output / 'manifest.json'}")
        return 0
    except (OSError, KeyError, json.JSONDecodeError, SoundExtractionError) as exc:
        print(f"extract_all_sounds: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
