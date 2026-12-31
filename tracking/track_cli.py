#!/usr/bin/env python3
"""Small host-side adb wrapper for stock Quest 2 tracking diagnostics.

The official trackinginterface_cli remains the data decoder. This wrapper adds
a stable JSON envelope and an intentionally non-decoding hand-stream probe.
It never wakes or restarts services.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any


SCHEMA = "hzos.tracking-cli.v1"
LIB_PATH = "/system_ext/lib64:/odm/lib64:/vendor/lib64"
CLI = "/system_ext/bin/trackinginterface_cli"


def resolve_adb(value: str | None) -> str:
    candidate = value or os.environ.get("ADB") or shutil.which("adb")
    if not candidate:
        raise FileNotFoundError("adb was not found; pass --adb or add platform-tools to PATH")
    return candidate


def adb_shell(adb: str, serial: str, command: str, timeout: float) -> tuple[int, str, str]:
    completed = subprocess.run(
        [adb, "-s", serial, "shell", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    return completed.returncode, completed.stdout.strip(), completed.stderr.strip()


def parse_json_output(raw: str) -> Any | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        values: list[Any] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                values.append(json.loads(line))
            except json.JSONDecodeError:
                return None
        if len(values) == 1:
            return values[0]
        return values or None


def has_payload(value: Any | None) -> bool:
    if value is None:
        return False
    if isinstance(value, (bool, int, float)):
        return bool(value)
    if isinstance(value, (dict, list, str)):
        return bool(value)
    return False


def emit(result: dict[str, Any], exit_code: int = 0) -> int:
    print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))
    return exit_code


def named_region_probe(kind: str, serial: str, adb: str, timeout: float) -> dict[str, Any]:
    if kind == "controller":
        service = "oculus.internal.tracking.IControllerTrackingService/default"
        pattern = "TS_CONTROLLER_TRACKING_RIGHT|TS_CONTROLLER_TRACKING_LEFT|TS_CONTROLLER_TRACKING_COBALT0|TS_CONTROLLER_TRACKING_COBALT1|TS_CONTROLLER_TRACKING_STYLUS"
    else:
        service = "oculus.internal.tracking.IHandTrackingService/default"
        pattern = "HandTrackingStream|handtracking"
    remote = f'''svc='{service}'
printf '__SERVICE__'
service check "$svc" 2>&1
pid="$(pidof trackingservice 2>/dev/null)"
printf '__PID__%s\\n' "$pid"
if [ -n "$pid" ]; then
  printf '__MAPS_BEGIN__\\n'
  grep -E '{pattern}' "/proc/$pid/maps" 2>&1 || true
  printf '__MAPS_END__\\n'
fi'''
    try:
        rc, raw, stderr = adb_shell(adb, serial, remote, timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": str(exc), "raw_probe": ""}

    service_line = next((line for line in raw.splitlines() if line.startswith("__SERVICE__")), "")
    service_text = service_line.removeprefix("__SERVICE__").strip()
    service_present = "found" in service_text.lower()
    pid_line = next((line for line in raw.splitlines() if line.startswith("__PID__")), "__PID__")
    pid = pid_line.removeprefix("__PID__").strip()
    in_maps = False
    map_lines: list[str] = []
    for line in raw.splitlines():
        if line == "__MAPS_BEGIN__":
            in_maps = True
        elif line == "__MAPS_END__":
            in_maps = False
        elif in_maps and line.strip():
            map_lines.append(line.strip())

    regions: list[dict[str, Any]] = []
    for line in map_lines:
        match = re.match(r"^([0-9a-fA-F]+)-([0-9a-fA-F]+)\s+(.+)$", line)
        region: dict[str, Any] = {"mapping": line}
        if match:
            region["size_bytes"] = int(match.group(2), 16) - int(match.group(1), 16)
            region["permissions"] = match.group(3).split()[0]
        regions.append(region)

    result: dict[str, Any] = {
        "ok": rc == 0,
        "service": service,
        "service_present": service_present,
        "trackingservice_pid": pid or None,
        "regions": regions,
        "stream_mapped": bool(regions),
        "raw_probe": raw,
    }
    if any("permission denied" in line.lower() for line in map_lines):
        result["region_error"] = "trackingservice maps access was denied"
    elif not service_present:
        result["region_error"] = "Binder service was not found"
    elif not pid:
        result["region_error"] = "trackingservice process was not found"
    elif not regions:
        result["region_error"] = "no named stream mapping was observed"
    if stderr:
        result["stderr"] = stderr
    return result


def cli_query(kind: str, serial: str, adb: str, duration_ms: int, timeout: float) -> int:
    method = "getcontrollertrackingdata" if kind == "controller" else "getHeadTrackingData"
    command = f"LD_LIBRARY_PATH={LIB_PATH} {CLI} {method} {duration_ms} json"
    try:
        rc, raw, stderr = adb_shell(adb, serial, command, timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return emit({
            "schema": SCHEMA,
            "kind": kind,
            "ok": False,
            "data_available": False,
            "source": "trackinginterface_cli",
            "error": str(exc),
        }, 2)

    data = parse_json_output(raw)
    available = has_payload(data)
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "kind": kind,
        "ok": rc == 0,
        "data_available": available,
        "source": f"{CLI} {method}",
        "exit_code": rc,
        "data": data,
        "raw": raw,
    }
    if stderr:
        result["stderr"] = stderr
    if rc != 0:
        result["error"] = "trackinginterface_cli failed; see raw/stderr"
    elif not available:
        result["error"] = "query returned no decodable tracking payload; inspect raw output"
    if kind == "controller":
        probe = named_region_probe(kind, serial, adb, timeout)
        for key in ("service", "service_present", "trackingservice_pid", "regions", "stream_mapped", "region_error", "raw_probe"):
            if key in probe:
                result[key] = probe[key]
    return emit(result, 0 if rc == 0 else rc)


def hand_probe(serial: str, adb: str, timeout: float) -> int:
    probe = named_region_probe("hand", serial, adb, timeout)
    result = {
        "schema": SCHEMA,
        "kind": "hand",
        "ok": probe["ok"] and probe.get("service_present", False),
        "service": probe.get("service"),
        "service_present": probe.get("service_present", False),
        "trackingservice_pid": probe.get("trackingservice_pid"),
        "regions": probe.get("regions", []),
        "stream_mapped": probe.get("stream_mapped", False),
        "data_available": False,
        "decoder": "unavailable: hand record layout/stride not established",
        "raw_probe": probe.get("raw_probe", ""),
    }
    if probe.get("region_error"):
        result["error"] = probe["region_error"]
    if probe.get("stderr"):
        result["stderr"] = probe["stderr"]
    return emit(result, 0 if probe["ok"] else 2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("head", "controller", "hand"))
    parser.add_argument("--serial", required=True, help="explicit adb serial; no automatic device selection")
    parser.add_argument("--adb", help="adb executable (default: ADB env var or PATH)")
    parser.add_argument("--duration-ms", type=int, default=20, help="trackinginterface_cli query interval")
    parser.add_argument("--timeout", type=float, default=15.0, help="host-side adb command timeout in seconds")
    args = parser.parse_args()
    if args.duration_ms < 1 or args.duration_ms > 60000:
        parser.error("--duration-ms must be in 1..60000")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        adb = resolve_adb(args.adb)
    except FileNotFoundError as exc:
        return emit({"schema": SCHEMA, "kind": args.kind, "ok": False, "error": str(exc)}, 2)
    if args.kind == "hand":
        return hand_probe(args.serial, adb, args.timeout)
    return cli_query(args.kind, args.serial, adb, args.duration_ms, args.timeout)


if __name__ == "__main__":
    sys.exit(main())
