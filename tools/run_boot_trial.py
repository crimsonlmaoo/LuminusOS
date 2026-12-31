"""Reusable Quest 2 DSU and temporary fastboot RAM-boot trial helper.

This script touches a connected headset when explicitly run. It never flashes a partition.
Set ANDROID_SERIAL, ADB, FASTBOOT, and LUMINUS_KUGEL_BINARY before invoking it.
"""
from __future__ import annotations

import base64
import os
import pathlib
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from root4444 import ensure_forward, root_run

ADB = os.environ.get("ADB") or shutil.which("adb")
FASTBOOT = os.environ.get("FASTBOOT") or shutil.which("fastboot")
SERIAL = os.environ.get("ANDROID_SERIAL")
KUGEL = pathlib.Path(os.environ.get("LUMINUS_KUGEL_BINARY", ROOT / "artifacts" / "kugel_q2"))
EVIDENCE = ROOT / "artifacts" / "evidence"


def require_device_tools():
    if not ADB:
        raise SystemExit("adb not found; set ADB or add platform-tools to PATH")
    if not FASTBOOT:
        raise SystemExit("fastboot not found; set FASTBOOT or add platform-tools to PATH")
    if not SERIAL:
        raise SystemExit("set ANDROID_SERIAL to the intended headset from adb devices")
    if not KUGEL.is_file():
        raise SystemExit(f"Kugel binary not found: {KUGEL}")


def sh(args, timeout=20):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return ((result.stdout or "") + (result.stderr or "")).strip()
    except Exception as exc:
        return str(exc)


def enable_one_shot_dsu(kugel_path):
    for _ in range(8):
        sh([ADB, "-s", SERIAL, "push", str(kugel_path), "/data/local/tmp/kugel_q2"], 30)
        sh([ADB, "-s", SERIAL, "shell", "chmod 755 /data/local/tmp/kugel_q2"], 10)
        sh([ADB, "-s", SERIAL, "shell",
            "setsid /data/local/tmp/kugel_q2 -l /data/local/tmp/kg.log </dev/null >/dev/null 2>&1 &"], 10)
        time.sleep(5)
        ensure_forward()
        try:
            script = ("export PATH=/system/bin:$PATH; id; rm -f /metadata/gsi/dsu/booted; "
                      "gsi_tool enable -s 2>&1; gsi_tool status 2>&1")
            encoded = base64.b64encode(script.encode()).decode()
            output, _ = root_run("echo " + encoded + " | base64 -d | sh", timeout=40)
            if "uid=0" in output and "enabled" in output:
                return True
        except Exception:
            pass
    return False


def run(boot_img, tag="run"):
    require_device_tools()
    boot_img = pathlib.Path(boot_img)
    if not boot_img.is_file():
        raise SystemExit(f"boot image not found: {boot_img}")
    if not enable_one_shot_dsu(KUGEL):
        raise SystemExit("Failed to enable one-shot DSU on stock via Kugel")
    sh([ADB, "-s", SERIAL, "reboot", "bootloader"], 20)
    time.sleep(12)
    result = subprocess.run(
        [FASTBOOT, "-s", SERIAL, "boot", str(boot_img)],
        capture_output=True, text=True, timeout=150,
    )
    print("fastboot boot rc=", result.returncode, (result.stdout + result.stderr).strip(), flush=True)
    start = time.time()
    while time.time() - start < 170:
        devices = sh([ADB, "devices"], 8)
        if SERIAL + "\tdevice" in devices and "recovery" not in devices:
            boot_complete = sh([ADB, "-s", SERIAL, "shell", "getprop", "sys.boot_completed"], 6).strip()
            fingerprint = sh([ADB, "-s", SERIAL, "shell", "getprop", "ro.build.fingerprint"], 6)
            if boot_complete == "1" and fingerprint and not fingerprint.startswith("oculus/"):
                time.sleep(15)
                sh([ADB, "-s", SERIAL, "shell", "input", "keyevent", "224"], 10)
                sh([ADB, "-s", SERIAL, "shell", "wm", "dismiss-keyguard"], 10)
                sh([ADB, "-s", SERIAL, "shell", "am", "start", "-n",
                    "org.lineageos.setupwizard/.SetupWizardActivity"], 15)
                time.sleep(8)
                capture = subprocess.run(
                    [ADB, "-s", SERIAL, "exec-out", "screencap", "-p"],
                    capture_output=True, timeout=30,
                )
                EVIDENCE.mkdir(parents=True, exist_ok=True)
                output = EVIDENCE / f"gsi-setup-{tag}.png"
                output.write_bytes(capture.stdout)
                print("Saved screenshot:", output)
                return str(output)
        time.sleep(4)
    return None


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: run_boot_trial.py <temporary-boot-image> [tag]")
    run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "run")