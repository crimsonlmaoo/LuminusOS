"""Root shell over the local Kugel TCP forward. Requires explicit ANDROID_SERIAL."""
import os
import re
import shutil
import socket
import subprocess

ADB = os.environ.get("ADB") or shutil.which("adb")
SER = os.environ.get("ANDROID_SERIAL")


def ensure_forward():
    if not ADB:
        raise RuntimeError("adb was not found; set ADB or add platform-tools to PATH")
    if not SER:
        raise RuntimeError("set ANDROID_SERIAL to the intended headset from adb devices")
    result = subprocess.run(
        [ADB, "-s", SER, "forward", "tcp:4444", "tcp:4444"],
        capture_output=True, timeout=10,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"adb forward failed: {detail}")


def root_run(cmd, timeout=120):
    ensure_forward()
    s = socket.create_connection(("127.0.0.1", 4444), timeout=8)
    try:
        s.settimeout(timeout)
        payload = (cmd + '\necho __KR_"END"_$?__\n').encode()
        s.sendall(payload)
        data = bytearray()
        pat = re.compile(rb"__KR_END_(\d+)__")
        while not pat.search(data):
            chunk = s.recv(65536)
            if not chunk:
                break
            data.extend(chunk)
    finally:
        s.close()
    match = pat.search(bytes(data))
    body = bytes(data[:match.start()]) if match else bytes(data)
    rc = int(match.group(1)) if match else -1
    lines = body.decode("utf-8", errors="replace").splitlines()
    if lines and lines[0].strip() == cmd.strip():
        lines = lines[1:]
    return "\n".join(lines).strip(), rc