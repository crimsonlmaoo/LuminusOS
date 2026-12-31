#!/usr/bin/env python3
"""Install an HZOS/GSI system image through one-shot DSU and temporarily boot it.

SAFETY: this never flashes a partition. It requires the headset to already be on clean
stock Meta Android (slot a, sys.boot_completed=1), installs the image into the DSU
system_gsi/userdata_gsi logical area via gsi_tool, enables one-shot DSU, reboots to the
bootloader and uses `fastboot boot <boot-image>` (RAM boot only). Rebooting from the
temporary GSI returns to stock Meta because one-shot DSU clears itself on first boot.

Use a locally staged diagnostic boot image that applies GSI compatibility binds and postboot helpers.
Keep all runtime and image inputs under ignored artifacts/; they are not committed.


Usage:
  python -u -X utf8 tools\\device\\install_gsi.py --image artifacts\\gsi\\hzos-gsi-test.img
  python ... --no-boot          # install + enable one-shot only
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import pathlib
import re
import socket
import struct
import subprocess
import sys
import os
import shutil
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
ADB = os.environ.get("ADB") or shutil.which("adb")
FASTBOOT = os.environ.get("FASTBOOT") or shutil.which("fastboot")
KUGEL_DEFAULT = pathlib.Path(os.environ.get("LUMINUS_KUGEL_BINARY", ROOT / "artifacts" / "kugel_q2"))
BOOT_DEFAULT = pathlib.Path(os.environ.get("LUMINUS_DIAGNOSTIC_BOOT_IMAGE", ROOT / "artifacts" / "boot" / "hzos-diagnostic-v137-apexflat.img"))
EXT4_MAGIC = 0xEF53
SPARSE_MAGIC = 0xED26FF3A


def run(args: list[str], timeout: int = 30, binary: bool = False):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
        if binary:
            return r.returncode, r.stdout, r.stderr
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
        return r.returncode, (out + ("\n" + err if err else "")).strip()
    except subprocess.TimeoutExpired:
        return -9, "TIMEOUT"
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def adb(serial: str, *args: str, timeout: int = 30, binary: bool = False):
    return run([ADB, "-s", serial, *args], timeout=timeout, binary=binary)


def root_run(cmd: str, timeout: int = 120) -> tuple[str, int]:
    """Run one command over Kugel's root TCP shell (one connection per command)."""
    s = socket.create_connection(("127.0.0.1", 4444), timeout=10)
    try:
        s.settimeout(timeout)
        s.sendall((cmd + '\necho __KR_"END"_${?}__\n').encode())
        data = bytearray()
        pat = re.compile(rb"__KR_END_(\d+)__")
        while not pat.search(data):
            chunk = s.recv(65536)
            if not chunk:
                break
            data.extend(chunk)
    finally:
        s.close()
    m = pat.search(bytes(data))
    body = bytes(data[: m.start()]) if m else bytes(data)
    rc = int(m.group(1)) if m else -1
    lines = body.decode("utf-8", "replace").splitlines()
    if lines and lines[0].strip() == cmd.strip():
        lines = lines[1:]
    return "\n".join(lines).strip(), rc


def ensure_kugel(serial: str, kugel: str, tries: int = 8) -> bool:
    for attempt in range(tries):
        adb(serial, "push", kugel, "/data/local/tmp/kugel_q2", timeout=30)
        adb(serial, "shell", "chmod 755 /data/local/tmp/kugel_q2", timeout=10)
        adb(serial, "shell",
            f"setsid /data/local/tmp/kugel_q2 -l /data/local/tmp/kg_hzos_{attempt}.log </dev/null >/dev/null 2>&1 &",
            timeout=10)
        time.sleep(5)
        adb(serial, "forward", "tcp:4444", "tcp:4444", timeout=10)
        for _ in range(3):
            try:
                out, rc = root_run("id", timeout=12)
                if "uid=0" in out:
                    print(f"Kugel root OK (attempt {attempt + 1})", flush=True)
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2)
    return False


def stock_state(serial: str) -> tuple[str, str, str]:
    rc, devs = run([ADB, "devices"], timeout=10)
    online = any(line.startswith(serial + "\tdevice") for line in devs.splitlines())
    if not online:
        return "offline", "", devs
    _, bc = adb(serial, "shell", "getprop sys.boot_completed", timeout=8)
    _, fp = adb(serial, "shell", "getprop ro.build.fingerprint", timeout=8)
    _, slot = adb(serial, "shell", "getprop ro.boot.slot_suffix", timeout=8)
    return "online", fp.strip(), f"bc={bc.strip()} slot={slot.strip()}"


def validate_image(image: pathlib.Path) -> None:
    data = image.read_bytes()[:4096]
    if len(data) < 2048:
        raise SystemExit(f"image too small: {image}")
    if struct.unpack_from("<I", data, 0)[0] == SPARSE_MAGIC:
        raise SystemExit("image is an Android sparse image; convert with simg2img first")
    if struct.unpack_from("<H", data, 1080)[0] != EXT4_MAGIC:
        raise SystemExit("image does not look like a raw ext4 system image")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image", type=pathlib.Path, required=True, help="raw ext4 GSI system image (inside repo artifacts/)")
    ap.add_argument("--boot-image", type=pathlib.Path, default=BOOT_DEFAULT, help="diagnostic boot image for temporary fastboot boot")
    ap.add_argument("--serial", required=True, help="explicit headset serial from adb devices")
    ap.add_argument("--kugel", type=pathlib.Path, default=KUGEL_DEFAULT)
    ap.add_argument("--gsi-size", type=int, help="gsi_tool --gsi-size (default: file size)")
    ap.add_argument("--userdata-size", type=int, default=4294967296)
    ap.add_argument("--sha256", help="optional expected SHA-256")
    ap.add_argument("--no-boot", action="store_true", help="install/enable one-shot DSU only; do not reboot/boot")
    ap.add_argument("--wait", type=int, default=140, help="seconds to wait for GSI boot_completed")
    args = ap.parse_args(argv)
    if not ADB:
        ap.error("adb not found on PATH; set ADB to its executable")
    if not args.no_boot and not FASTBOOT:
        ap.error("fastboot not found on PATH; set FASTBOOT to its executable")
    if not args.kugel.is_file():
        ap.error("Kugel binary is missing; pass --kugel or set LUMINUS_KUGEL_BINARY")
    if not args.no_boot and not args.boot_image.is_file():
        ap.error("diagnostic boot image is missing; pass --boot-image or set LUMINUS_DIAGNOSTIC_BOOT_IMAGE")

    image = args.image.resolve()
    if not image.is_file():
        print(f"ERROR: image not found: {image}", file=sys.stderr)
        return 2
    artifacts = (ROOT / "artifacts").resolve()
    if artifacts not in image.parents:
        print("WARNING: image is outside the repo's ignored artifacts/ directory", file=sys.stderr)
    validate_image(image)
    size = image.stat().st_size
    h = hashlib.sha256()
    with image.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
    print(f"Image: {image}\nsize={size} sha256={digest}", flush=True)
    if args.sha256 and digest.lower() != args.sha256.lower():
        print("ERROR: sha256 mismatch", file=sys.stderr)
        return 2
    boot_image = pathlib.Path(args.boot_image)
    if not args.no_boot and not boot_image.is_file():
        print(f"ERROR: boot image not found: {boot_image}", file=sys.stderr)
        return 2

    state, fp, extra = stock_state(args.serial)
    print(f"Headset before: state={state} fp={fp[:70]} {extra}", flush=True)
    if state != "online" or not fp.startswith("oculus/") or "bc=1" not in extra:
        print("ERROR: headset must be on clean stock Meta Android (bc=1, oculus/ fingerprint). "
              "If it is on a GSI, reboot it once to return to stock and re-run.", file=sys.stderr)
        return 3
    if "slot=_a" not in extra:
        print("ERROR: expected active slot _a", file=sys.stderr)
        return 3

    if not ensure_kugel(args.serial, args.kugel):
        print("ERROR: Kugel root failed", file=sys.stderr)
        return 4

    remote = "/data/local/tmp/hzos-gsi-system.img"
    print(f"Pushing {size / (1024**3):.2f} GiB to {remote} ...", flush=True)
    rc, out = adb(args.serial, "push", str(image), remote, timeout=1800)
    if rc != 0:
        print("ERROR push failed:", out[-500:], file=sys.stderr)
        return 5

    gsi_size = args.gsi_size or size
    script = (
        "export PATH=/system/bin:$PATH; rm -f /metadata/gsi/dsu/booted; gsi_tool disable; "
        f"gsi_tool install --no-reboot --gsi-size {gsi_size} --userdata-size {args.userdata_size} "
        f"< {remote} > /data/local/tmp/hzos-gsi-install.log 2>&1; echo INSTALL_EXIT=$?; "
        "tail -15 /data/local/tmp/hzos-gsi-install.log; gsi_tool status; "
        "rm -f /metadata/gsi/dsu/booted; gsi_tool enable -s 2>&1; gsi_tool status"
    )
    b64 = base64.b64encode(script.encode()).decode()
    try:
        out, rc = root_run(f"echo {b64} | base64 -d | sh", timeout=1800)
    except Exception as e:  # noqa: BLE001
        print("ERROR root install command failed:", e, file=sys.stderr)
        return 6
    print(out[-3000:], flush=True)
    if "INSTALL_EXIT=0" not in out or "enabled" not in out:
        print("ERROR: DSU install did not report success/enabled", file=sys.stderr)
        return 7
    # Clean up the multi-GB temp copy after a successful install.
    root_run(f"rm -f {remote} /data/local/tmp/hzos-gsi-install.log; sync", timeout=120)
    print("DSU image installed and one-shot enabled.", flush=True)
    if args.no_boot:
        return 0

    print("Rebooting to bootloader ...", flush=True)
    adb(args.serial, "reboot", "bootloader", timeout=20)
    fb_ok = False
    for _ in range(40):
        rc, devs = run([FASTBOOT, "devices"], timeout=10)
        if any(line.startswith(args.serial) for line in devs.splitlines()):
            fb_ok = True
            break
        time.sleep(2)
    if not fb_ok:
        print("ERROR: headset did not appear in fastboot", file=sys.stderr)
        return 8
    time.sleep(3)
    print(f"Temporary fastboot boot {boot_image.name} ...", flush=True)
    rc, out = run([FASTBOOT, "-s", args.serial, "boot", str(boot_image)], timeout=170)
    print("fastboot boot rc=", rc, out[-400:], flush=True)

    t0 = time.time()
    last = ""
    while time.time() - t0 < args.wait:
        rc, devs = run([ADB, "devices"], timeout=10)
        online = any(line.startswith(args.serial + "\tdevice") for line in devs.splitlines())
        if online:
            _, bc = adb(args.serial, "shell", "getprop sys.boot_completed", timeout=8)
            _, fp2 = adb(args.serial, "shell", "getprop ro.build.fingerprint", timeout=8)
            msg = f"t={int(time.time() - t0)}s bc={bc.strip()} fp={fp2[:75]}"
            if msg != last:
                print(msg, flush=True)
                last = msg
            if bc.strip() == "1":
                if fp2.startswith("oculus/"):
                    print("Returned to stock Meta instead of GSI (DSU did not attach).", flush=True)
                    return 9
                print("GSI BOOTED:", fp2, flush=True)
                return 0
        time.sleep(3)
    print("GSI did not reach bc=1 within wait window", file=sys.stderr)
    return 10


if __name__ == "__main__":
    raise SystemExit(main())
