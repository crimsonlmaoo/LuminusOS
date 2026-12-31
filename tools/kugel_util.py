"""Helper for starting Kugel on an explicitly selected Quest 2."""
import os
import pathlib
import subprocess
import time

from root4444 import ADB, SER, ensure_forward, root_run

ROOT = pathlib.Path(__file__).resolve().parents[1]
KUGEL = pathlib.Path(os.environ.get("LUMINUS_KUGEL_BINARY", ROOT / "artifacts" / "kugel_q2"))


def ensure_kugel_root(max_tries=8):
    if not ADB:
        raise RuntimeError("adb was not found; set ADB or add platform-tools to PATH")
    if not SER:
        raise RuntimeError("set ANDROID_SERIAL to the intended headset from adb devices")
    if not KUGEL.is_file():
        raise FileNotFoundError(f"Kugel binary not found: {KUGEL}")

    for i in range(max_tries):
        subprocess.run([ADB, "-s", SER, "push", str(KUGEL), "/data/local/tmp/kugel_q2"],
                       capture_output=True, timeout=30)
        subprocess.run([ADB, "-s", SER, "shell", "chmod 755 /data/local/tmp/kugel_q2"],
                       capture_output=True, timeout=10)
        subprocess.run(
            [ADB, "-s", SER, "shell",
             "setsid /data/local/tmp/kugel_q2 -l /data/local/tmp/kg_l.log </dev/null >/dev/null 2>&1 &"],
            capture_output=True, timeout=10,
        )
        time.sleep(4)
        ensure_forward()
        for _ in range(3):
            try:
                out, _ = root_run("id", timeout=10)
                if "uid=0" in out:
                    return True
            except Exception:
                pass
            time.sleep(2)
    return False