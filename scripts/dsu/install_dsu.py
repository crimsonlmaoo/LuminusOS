#!/usr/bin/env python3
"""Install this repo's GSI candidate through Android DSU; never flashes partitions."""
from __future__ import annotations
import hashlib
import re
import socket
import subprocess
import argparse
from pathlib import Path
import os
import shutil

SERIAL = "<REDACTED_DEVICE_SERIAL>"
ADB = os.environ.get("ADB") or shutil.which("adb")
LOCAL = Path(__file__).resolve().parents[2] / "artifacts" / "quest2android-a14-bpf-compat.img"
REMOTE_ROOT = "/data/local/tmp"
SIZE = 2_591_535_104
EXPECTED_SHA256 = "dae8aac3b4dfe21bd58f3474c58179f8d13c353cd6f03fa528e6c663b6bd084b"
PORT = 4444


def adb(*args: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run([str(ADB), "-s", SERIAL, *args], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"adb {' '.join(args)} failed ({result.returncode}): {result.stderr or result.stdout}")
    return result


def root_command(command: str) -> str:
    with socket.create_connection(("127.0.0.1", PORT), timeout=10) as conn:
        conn.settimeout(1200)
        conn.sendall((f"echo __BEGIN__; {command}; echo __END__\n").encode())
        data = bytearray()
        while b"__END__" not in data:
            part = conn.recv(65536)
            if not part:
                raise RuntimeError("Kugel root socket closed before command completed")
            data.extend(part)
    return data.decode(errors="replace")


def main() -> None:
    ap=argparse.ArgumentParser()
    ap.add_argument("--image",type=Path,default=LOCAL,help="GSI image to install through DSU")
    ap.add_argument("--sha256",help="Optional expected SHA-256 for the selected image")
    args=ap.parse_args()
    if not ADB:
        ap.error("adb not found on PATH; set ADB to its executable")
    local=args.image.resolve()
    artifacts=Path(__file__).resolve().parents[1]/"artifacts"
    if not local.is_relative_to(artifacts.resolve()):
        raise SystemExit("image must be inside this repository's artifacts directory")
    if not local.is_file() or local.stat().st_size < SIZE:
        raise SystemExit("ADB or GSI image is missing, or image is unexpectedly small")
    digest = hashlib.sha256()
    with local.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    if args.sha256 and digest.hexdigest().lower() != args.sha256.lower():
        raise SystemExit("GSI image hash does not match --sha256")
    if local==LOCAL.resolve() and digest.hexdigest() != EXPECTED_SHA256:
        raise SystemExit("candidate image hash does not match the manifest")
    size=local.stat().st_size
    remote=f"{REMOTE_ROOT}/{local.name}"
    print(f"Installing DSU image {local.name}, size={size}, sha256={digest.hexdigest()}",flush=True)
    devices = adb("devices", "-l").stdout
    if not re.search(rf"^{SERIAL}\s+device\s", devices, re.M):
        raise SystemExit(f"expected stock ADB device before DSU install; got:\n{devices}")
    print(adb("push", str(local), remote).stdout, end="", flush=True)
    adb("forward", f"tcp:{PORT}", f"tcp:{PORT}")
    command = (
        f"gsi_tool disable; gsi_tool install --no-reboot --gsi-size {size} --userdata-size 4294967296 "
        f"< {remote} > /data/local/tmp/quest2android-gsi-install.log 2>&1; "
        "echo INSTALL_EXIT=$?; gsi_tool status"
    )
    result = root_command(command)
    evidence = Path(__file__).resolve().parents[1] / "evidence" / "dsu-install.txt"
    evidence.write_text(result, encoding="utf-8")
    print(result, end="", flush=True)
    if "INSTALL_EXIT=0" not in result or "enabled" not in result:
        raise SystemExit("DSU installation did not report success and enabled state")

if __name__ == "__main__":
    main()
