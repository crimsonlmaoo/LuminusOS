#!/usr/bin/env python3
"""Fetch a catalogued Quest 2 OTA to a local artifacts directory.

The default mode is a metadata-only preflight. A full download requires --download.
Only Python's standard library is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

CHUNK_SIZE = 1024 * 1024
USER_AGENT = "HZOS-OTA-fetch/1.0 (metadata preflight and local research)"


class FetchError(RuntimeError):
    pass


def load_catalog(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, json.JSONDecodeError) as exc:
        raise FetchError(f"cannot read catalog {path}: {exc}") from exc


def get_entry(catalog: dict, entry_id: str) -> dict:
    for entry in catalog.get("entries", []):
        if entry.get("id") == entry_id:
            return entry
    raise FetchError(f"catalog has no entry id {entry_id!r}")


def parse_content_range(value: str | None) -> tuple[int, int, int] | None:
    if not value:
        return None
    # Expected form: bytes START-END/TOTAL (or bytes START-END/*).
    try:
        unit, rest = value.strip().split(None, 1)
        span, total_text = rest.split("/", 1)
        start_text, end_text = span.split("-", 1)
        if unit.lower() != "bytes" or total_text == "*":
            return None
        return int(start_text), int(end_text), int(total_text)
    except (ValueError, TypeError):
        return None


def preflight(url: str, timeout: float = 30.0) -> dict:
    """Issue HEAD followed by a one-byte Range request; never read an OTA body."""
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise FetchError(f"unsupported OTA URL scheme: {url!r}")

    headers: dict[str, str] = {}
    head_status: int | None = None
    head_error: str | None = None
    request = Request(url, headers={"User-Agent": USER_AGENT}, method="HEAD")
    try:
        with urlopen(request, timeout=timeout) as response:
            head_status = response.status
            headers = dict(response.headers.items())
    except (HTTPError, URLError, OSError) as exc:
        head_error = str(exc)

    content_length: int | None = None
    for key, value in headers.items():
        if key.lower() == "content-length":
            try:
                content_length = int(value)
            except ValueError:
                pass
    range_total: int | None = None
    range_status: int | None = None
    range_supported = False
    range_error: str | None = None
    range_request = Request(
        url,
        headers={"User-Agent": USER_AGENT, "Range": "bytes=0-0"},
        method="GET",
    )
    try:
        with urlopen(range_request, timeout=timeout) as response:
            range_status = response.status
            if response.status == 206:
                range_supported = True
                parsed_range = parse_content_range(response.headers.get("Content-Range"))
                if parsed_range:
                    range_total = parsed_range[2]
                # Consume at most the requested byte. Closing the response discards the rest.
                response.read(1)
            # A server that ignores Range may return 200. Do not read its body.
    except (HTTPError, URLError, OSError) as exc:
        range_error = str(exc)

    size = range_total if range_total is not None else content_length
    return {
        "url": url,
        "head_status": head_status,
        "head_error": head_error,
        "content_length": content_length,
        "range_status": range_status,
        "range_supported": range_supported,
        "range_total": range_total,
        "range_error": range_error,
        "size_bytes": size,
    }


def sha256_file(path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            data = stream.read(chunk_size)
            if not data:
                break
            digest.update(data)
    return digest.hexdigest()


def safe_output_dir(path: Path, repo_root: Path) -> Path:
    resolved = path.expanduser().resolve()
    root = repo_root.resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        return resolved
    if not relative.parts or relative.parts[0].lower() != "artifacts":
        raise FetchError(
            f"output inside the repository must be under artifacts/: {resolved}"
        )
    return resolved


def download(entry: dict, output_dir: Path, timeout: float, chunk_size: int) -> Path:
    url = entry.get("url")
    expected_hash = entry.get("sha256")
    if not url or not expected_hash:
        raise FetchError("entry does not have a verified URL and SHA-256; refusing download")
    pre = preflight(url, timeout)
    if pre["head_status"] is None and pre["range_status"] is None:
        raise FetchError(
            "OTA preflight failed: " + str(pre["head_error"] or pre["range_error"])
        )
    expected_size = entry.get("size_bytes") or pre.get("size_bytes")
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = entry.get("file_name") or Path(urlparse(url).path).name
    if not filename or filename in (".", "..") or "/" in filename or chr(92) in filename:
        raise FetchError("catalog filename must be a single safe path component")
    final_path = output_dir / filename
    partial_path = output_dir / (filename + ".part")

    if final_path.exists():
        actual_hash = sha256_file(final_path, chunk_size)
        actual_size = final_path.stat().st_size
        if actual_hash.lower() == expected_hash.lower() and (
            expected_size is None or actual_size == expected_size
        ):
            print(f"Already present and verified: {final_path} ({actual_size} bytes)")
            return final_path
        raise FetchError(
            f"destination exists but does not match catalog: {final_path}; "
            "move it aside before retrying"
        )

    offset = partial_path.stat().st_size if partial_path.exists() else 0
    if expected_size is not None and offset > expected_size:
        partial_path.unlink()
        offset = 0
    if expected_size is not None and offset == expected_size:
        if sha256_file(partial_path, chunk_size).lower() == expected_hash.lower():
            os.replace(partial_path, final_path)
            print(f"Resumed file already complete and verified: {final_path}")
            return final_path
        partial_path.unlink()
        offset = 0

    headers = {"User-Agent": USER_AGENT}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = Request(url, headers=headers, method="GET")
    digest = hashlib.sha256()
    if offset:
        with partial_path.open("rb") as existing:
            while True:
                data = existing.read(chunk_size)
                if not data:
                    break
                digest.update(data)
    try:
        response = urlopen(request, timeout=timeout)
    except (HTTPError, URLError, OSError) as exc:
        raise FetchError(f"download request failed: {exc}") from exc

    with response:
        status = response.status
        if offset and status == 206:
            span = parse_content_range(response.headers.get("Content-Range"))
            if not span or span[0] != offset:
                raise FetchError(
                    f"server returned an invalid resume range at offset {offset}: "
                    f"{response.headers.get('Content-Range')!r}"
                )
            mode = "ab"
        elif offset and status == 200:
            # Range was ignored; safely restart from byte zero.
            offset = 0
            digest = hashlib.sha256()
            mode = "wb"
        elif not offset and status in (200, 206):
            if status == 206:
                span = parse_content_range(response.headers.get("Content-Range"))
                if not span or span[0] != 0:
                    raise FetchError("server returned an invalid initial range")
            mode = "wb"
        else:
            raise FetchError(f"unexpected HTTP status {status}")

        written = offset
        with partial_path.open(mode) as output:
            while True:
                block = response.read(chunk_size)
                if not block:
                    break
                output.write(block)
                digest.update(block)
                written += len(block)
                if expected_size is not None and written > expected_size:
                    raise FetchError(
                        f"download exceeded expected size ({written} > {expected_size})"
                    )

    if expected_size is not None and written != expected_size:
        raise FetchError(
            f"download incomplete: got {written} bytes, expected {expected_size}; "
            f"partial file kept at {partial_path}"
        )
    actual_hash = digest.hexdigest()
    if actual_hash.lower() != expected_hash.lower():
        try:
            partial_path.unlink()
        except OSError:
            pass
        raise FetchError(
            f"SHA-256 mismatch for {filename}: got {actual_hash}, expected {expected_hash}; "
            "the rejected partial file was removed"
        )
    os.replace(partial_path, final_path)
    print(f"Downloaded and verified: {final_path} ({written} bytes; sha256 {actual_hash})")
    return final_path


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent
    repo_root = script_dir.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True, help="catalog entry id")
    parser.add_argument("--catalog", type=Path, default=script_dir / "catalog.json")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true", help="metadata preflight only (default)")
    action.add_argument("--download", action="store_true", help="download, resume, and verify the OTA")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=repo_root / "artifacts" / "ota",
        help="local output directory (default: <repo>/artifacts/ota)",
    )
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--chunk-size", type=int, default=CHUNK_SIZE)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.chunk_size <= 0:
        parser.error("--chunk-size must be positive")
    try:
        catalog = load_catalog(args.catalog)
        entry = get_entry(catalog, args.id)
        if not entry.get("url") or not entry.get("sha256"):
            raise FetchError(
                f"{args.id}: no verified download URL/hash is catalogued; see entry notes"
            )
        if args.download:
            output_dir = safe_output_dir(args.output_dir, repo_root)
            download(entry, output_dir, args.timeout, args.chunk_size)
            return 0
        try:
            result = preflight(entry["url"], args.timeout)
            if result.get("head_status") is None and result.get("range_status") is None:
                result["preflight_error"] = result.get("head_error") or result.get("range_error") or "no HTTP response"
        except FetchError as exc:
            result = {"url": entry["url"], "preflight_error": str(exc)}
        print(json.dumps({"entry": entry, "preflight": result, "mode": "dry-run"}, indent=2))
        if result.get("preflight_error"):
            print("Warning: network metadata preflight was unavailable; no file was downloaded.", file=sys.stderr)
        return 0
    except FetchError as exc:
        print(f"fetch_ota: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
