#!/usr/bin/env python3
"""Extract Android OTA partition images without contacting a device.

payload.bin is delegated to a local payload-dumper-go executable. A pure-Python
fallback handles OTA zips that already contain standalone partition .img files.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

DEFAULT_DUMPER = Path(r"payload-dumper-go.exe on PATH")
PARTITION_RE = __import__("re").compile(
    r"^(?:boot|init_boot|vendor_boot|dtbo|vbmeta|vbmeta_system|system|system_ext|product|vendor|odm|vendor_dlkm|odm_dlkm)(?:_[ab])?\.img$",
    __import__("re").IGNORECASE,
)


class ExtractError(RuntimeError):
    pass


def read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < len(data) and shift < 70:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ExtractError("malformed protobuf varint in payload manifest")


def protobuf_fields(data: bytes):
    pos = 0
    while pos < len(data):
        tag, pos = read_varint(data, pos)
        field_number, wire_type = tag >> 3, tag & 7
        if field_number == 0:
            raise ExtractError("invalid protobuf field zero in payload manifest")
        if wire_type == 0:
            value, pos = read_varint(data, pos)
        elif wire_type == 1:
            if pos + 8 > len(data):
                raise ExtractError("truncated fixed64 protobuf field")
            value = data[pos:pos + 8]
            pos += 8
        elif wire_type == 2:
            length, pos = read_varint(data, pos)
            if length > len(data) - pos:
                raise ExtractError("truncated length-delimited protobuf field")
            value = data[pos:pos + length]
            pos += length
        elif wire_type == 5:
            if pos + 4 > len(data):
                raise ExtractError("truncated fixed32 protobuf field")
            value = data[pos:pos + 4]
            pos += 4
        else:
            raise ExtractError(f"unsupported protobuf wire type {wire_type}")
        yield field_number, wire_type, value


def inspect_payload(payload_path: Path) -> dict:
    """Read CrAU header and enough protobuf fields to detect old-partition data."""
    with payload_path.open("rb") as stream:
        header = stream.read(24)
        if len(header) < 20 or header[:4] != b"CrAU":
            raise ExtractError(f"not an Android payload.bin: {payload_path}")
        version = struct.unpack(">Q", header[4:12])[0]
        manifest_size = struct.unpack(">Q", header[12:20])[0]
        header_size = 20
        metadata_signature_size = 0
        if version >= 2:
            if len(header) < 24:
                raise ExtractError("truncated version 2+ payload header")
            metadata_signature_size = struct.unpack(">I", header[20:24])[0]
            header_size = 24
        if manifest_size > 128 * 1024 * 1024:
            raise ExtractError(f"payload manifest size is unreasonable: {manifest_size}")
        stream.seek(header_size)
        manifest = stream.read(manifest_size)
        if len(manifest) != manifest_size:
            raise ExtractError("payload manifest is truncated")

    partitions = []
    incremental = False
    # DeltaArchiveManifest.partitions is field 13. Each PartitionUpdate has
    # name=1 and old_partition_info=2; any old info means this is incremental.
    for number, wire, value in protobuf_fields(manifest):
        if number != 13 or wire != 2:
            continue
        name = None
        has_old_partition = False
        for child_number, child_wire, child_value in protobuf_fields(value):
            if child_number == 1 and child_wire == 2:
                try:
                    name = child_value.decode("utf-8")
                except UnicodeDecodeError:
                    name = None
            elif child_number == 2 and child_wire == 2:
                has_old_partition = True
        if name:
            partitions.append(name)
        incremental = incremental or has_old_partition
    return {
        "format": "android-payload",
        "version": version,
        "manifest_size": manifest_size,
        "metadata_signature_size": metadata_signature_size,
        "incremental": incremental,
        "partitions": sorted(set(partitions)),
    }


def parse_partitions(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    result = []
    for value in values:
        result.extend(part.strip() for part in value.split(",") if part.strip())
    if not result:
        raise ExtractError("--partitions was supplied without a partition name")
    return sorted(set(result))


def is_requested(name: str, selected: list[str] | None) -> bool:
    return selected is None or name in selected


def standalone_image_names(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    result = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        base = PurePosixPath(info.filename.replace("\\", "/")).name
        if PARTITION_RE.match(base):
            result.append((info.filename, base))
    return result


def extract_standalone_images(archive: zipfile.ZipFile, matches: list[tuple[str, str]], out_dir: Path, selected: list[str] | None) -> list[Path]:
    extracted = []
    for member, base in matches:
        partition = base[:-4].removesuffix("_a").removesuffix("_b")
        if not is_requested(partition, selected):
            continue
        target = out_dir / base
        if target.exists():
            raise ExtractError(f"refusing to overwrite existing image: {target}")
        with archive.open(member, "r") as source, target.open("xb") as destination:
            shutil.copyfileobj(source, destination, 1024 * 1024)
        extracted.append(target)
    return extracted


def run_payload_dumper(executable: Path, payload_path: Path, out_dir: Path, selected: list[str] | None, old_images: Path | None = None) -> None:
    command = [str(executable), "-o", str(out_dir)]
    if old_images is not None:
        command += ["-old", str(old_images)]
    if selected:
        command += ["-p", ",".join(selected)]
    command.append(str(payload_path))
    print("Running local payload dumper:", json.dumps(command))
    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        raise ExtractError(f"payload-dumper-go exited with status {completed.returncode}")


def safe_output_dir(path: Path, repo_root: Path) -> Path:
    resolved = path.expanduser().resolve()
    try:
        relative = resolved.relative_to(repo_root.resolve())
    except ValueError:
        return resolved
    if not relative.parts or relative.parts[0].lower() != "artifacts":
        raise ExtractError(f"output inside the repository must be under artifacts/: {resolved}")
    return resolved


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent
    repo_root = script_dir.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ota_zip", type=Path, help="locally available OTA zip")
    parser.add_argument(
        "--out-dir",
        type=Path,
        help="output directory (default: <repo>/artifacts/ota/extracted/<zip-name>)",
    )
    parser.add_argument(
        "--partitions",
        nargs="+",
        help="partition names to extract, as names or comma-separated values",
    )
    parser.add_argument(
        "--payload-dumper",
        type=Path,
        default=DEFAULT_DUMPER,
        help=f"local payload-dumper-go executable (default: {DEFAULT_DUMPER})",
    )
    parser.add_argument(
        "--old-images",
        type=Path,
        help="directory of matching <partition>.img base images required by an incremental payload",
    )
    args = parser.parse_args(argv)
    try:
        ota_path = args.ota_zip.expanduser().resolve()
        if not ota_path.is_file():
            raise ExtractError(f"OTA file does not exist: {ota_path}")
        selected = parse_partitions(args.partitions)
        out_dir = safe_output_dir(args.out_dir or (repo_root / "artifacts" / "ota" / "extracted" / ota_path.stem), repo_root)
        if out_dir.exists() and any(out_dir.iterdir()):
            raise ExtractError(f"output directory is not empty: {out_dir}")
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            archive = zipfile.ZipFile(ota_path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise ExtractError(f"cannot open OTA zip: {exc}") from exc
        with archive:
            payload_member = next((i for i in archive.infolist() if PurePosixPath(i.filename).name == "payload.bin"), None)
            direct_images = standalone_image_names(archive)
            if payload_member:
                with tempfile.TemporaryDirectory(prefix="hzos-ota-") as temp_name:
                    payload_path = Path(temp_name) / "payload.bin"
                    with archive.open(payload_member, "r") as source, payload_path.open("wb") as destination:
                        shutil.copyfileobj(source, destination, 1024 * 1024)
                    info = inspect_payload(payload_path)
                    print(json.dumps(info, indent=2))
                    old_images = None
                    if info["incremental"]:
                        names = info["partitions"]
                        if args.old_images is None:
                            joined = ", ".join(names) or "unknown partitions"
                            raise ExtractError(
                                f"incremental OTA detected ({joined}); matching old partition images are required. "
                                "Pass --old-images <directory> containing <partition>.img files."
                            )
                        old_images = args.old_images.expanduser().resolve()
                        if not old_images.is_dir():
                            raise ExtractError(f"old image directory does not exist: {old_images}")
                        missing = [name for name in names if not (old_images / f"{name}.img").is_file()]
                        if missing:
                            raise ExtractError(
                                "incremental OTA is missing matching base images: " + ", ".join(missing)
                            )
                    if not args.payload_dumper.is_file():
                        raise ExtractError(
                            "OTA contains payload.bin, but payload-dumper-go is unavailable at "
                            f"{args.payload_dumper}. Pure Python can only copy standalone .img entries "
                            "already present in an OTA zip; it cannot reconstruct payload operations."
                        )
                    run_payload_dumper(args.payload_dumper.resolve(), payload_path, out_dir, selected, old_images)
            elif direct_images:
                written = extract_standalone_images(archive, direct_images, out_dir, selected)
                if not written:
                    raise ExtractError("no requested standalone partition images were found in the OTA")
                for path in written:
                    print(f"Extracted {path.name} ({path.stat().st_size} bytes)")
            else:
                raise ExtractError("OTA zip contains neither payload.bin nor standalone partition .img entries")
        return 0
    except (ExtractError, OSError, zipfile.BadZipFile) as exc:
        print(f"extract_ota: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())