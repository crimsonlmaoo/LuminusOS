#!/usr/bin/env python3
"""Inventory Quest 2 stock kernel modules without mounting vendor.img.

Reads ELF .modinfo from the supplied vendor_ko directory and, optionally, the
module files in an ext4 vendor image. It emits metadata only: no module or
firmware payload is copied into the repository.

The ext4 reader is imported from the existing HZOS vendor extractor so the two
offline tools share the same Windows-friendly, read-only image implementation.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VENDOR_KO = Path(os.environ.get("LUMINUS_VENDOR_KO_DIR", ROOT / "artifacts" / "reference" / "vendor_ko"))
DEFAULT_VENDOR_IMAGE = Path(os.environ.get("LUMINUS_VENDOR_IMAGE", ROOT / "artifacts" / "reference" / "vendor.img"))
DEFAULT_KERNEL_TREE = Path(os.environ.get("LUMINUS_KERNEL_SOURCE", ROOT / "artifacts" / "kernel" / "source"))
DEFAULT_KONA_CONFIG = DEFAULT_KERNEL_TREE / "arch/arm64/configs/vendor/oculus_kona_defconfig"
DEFAULT_HOLLYWOOD_CONFIG = DEFAULT_KERNEL_TREE / "arch/arm64/configs/vendor/oculus_hollywood_defconfig"


def _module_meta(name: str, role: str, source: str | None, confidence: str,
                 loaded: bool | None = None) -> dict:
    return {"role": role, "likely_source_path": source,
            "source_path_confidence": confidence,
            "loaded_in_reference_snapshot": loaded}


MODULE_HINTS = {
    "wlan": _module_meta("wlan", "QCA6390 Wi-Fi; networking-critical once vendor WLAN is enabled",
                         "drivers/staging/qcacld-3.0/", "tree directory confirmed"),
    "adsp_loader_dlkm": _module_meta("adsp_loader_dlkm", "Qualcomm ADSP firmware/subsystem loader; internal audio dependency",
                                      "techpack/audio/dsp/adsp-loader.c", "source file confirmed", True),
    "apr_dlkm": _module_meta("apr_dlkm", "Qualcomm APR transport; internal audio dependency",
                              "techpack/audio/ipc/ (APR implementation)", "directory inferred", True),
    "q6_dlkm": _module_meta("q6_dlkm", "Qualcomm Q6 audio DSP core; internal audio dependency",
                             "techpack/audio/dsp/", "directory and Kbuild confirmed", True),
    "q6_notifier_dlkm": _module_meta("q6_notifier_dlkm", "Qualcomm audio subsystem notifier; internal audio dependency",
                                      "techpack/audio/dsp/audio_notifier.c", "source file confirmed", True),
    "q6_pdr_dlkm": _module_meta("q6_pdr_dlkm", "Qualcomm audio protection-domain restart; internal audio dependency",
                                 "techpack/audio/dsp/audio_pdr.c", "source file confirmed", True),
    "snd_event_dlkm": _module_meta("snd_event_dlkm", "Audio event bridge; internal audio dependency",
                                    "techpack/audio/soc/snd_event.c", "source file confirmed", True),
    "platform_dlkm": _module_meta("platform_dlkm", "Qualcomm audio platform/AFE component",
                                   "techpack/audio/asoc/", "directory and Kbuild confirmed", True),
    "machine_dlkm": _module_meta("machine_dlkm", "Hollywood audio machine/card component",
                                  "techpack/audio/asoc/kona.c", "source file confirmed", True),
    "audio_ext_clk_up_dlkm": _module_meta("audio_ext_clk_up_dlkm", "Audio external-clock component",
                                           "techpack/audio/asoc/", "directory inferred", True),
    "pinctrl_lpi_dlkm": _module_meta("pinctrl_lpi_dlkm", "Low-power audio pin control",
                                      "techpack/audio/soc/pinctrl-lpi.c", "source file confirmed", False),
    "powerstate_mgr": _module_meta("powerstate_mgr", "Meta power-state manager; relevant to tracking/power-gate coordination",
                                    "drivers/staging/oculus/powerstate_mgr.c", "source file confirmed", True),
    "hdmi_dlkm": _module_meta("hdmi_dlkm", "HDMI/external-display audio support; not the headset panel driver",
                               "techpack/audio/asoc/msm-dai-q6-hdmi-v2.c", "source file confirmed", False),
    "llcc_perfmon": _module_meta("llcc_perfmon", "LLCC performance monitor/debug support",
                                  "drivers/soc/qcom/", "directory inferred", False),
    "stub_dlkm": _module_meta("stub_dlkm", "Qualcomm stub audio component",
                               "techpack/audio/asoc/msm-dai-stub-v2.c", "source file confirmed", True),
    "snd_usb_audio": _module_meta("snd_usb_audio", "USB audio class support; optional USB/PCVR audio",
                                   "sound/usb/", "upstream source path confirmed", True),
    "snd_usbmidi_lib": _module_meta("snd_usbmidi_lib", "USB MIDI helper dependency",
                                     "sound/usb/", "upstream source path confirmed", True),
    "usbserial": _module_meta("usbserial", "USB serial core; optional accessory/debug devices",
                              "drivers/usb/serial/", "upstream source path confirmed", True),
    "cdc_acm": _module_meta("cdc_acm", "USB ACM serial; optional accessory/debug devices",
                            "drivers/usb/class/cdc-acm.c", "source path confirmed", True),
    "usbnet": _module_meta("usbnet", "USB Ethernet helper for optional tether/network adapters",
                           "drivers/net/usb/usbnet.c", "source path confirmed", False),
    "mii": _module_meta("mii", "MII helper dependency for USB Ethernet modules",
                        "drivers/net/phy/", "directory inferred", True),
    "cdc_ether": _module_meta("cdc_ether", "CDC Ethernet USB adapter driver",
                              "drivers/net/usb/", "directory confirmed", False),
    "cdc_ncm": _module_meta("cdc_ncm", "CDC NCM USB adapter driver",
                            "drivers/net/usb/", "directory confirmed", False),
    "cdc_subset": _module_meta("cdc_subset", "CDC subset USB adapter driver",
                               "drivers/net/usb/", "directory confirmed", False),
    "rndis_host": _module_meta("rndis_host", "RNDIS USB host adapter driver",
                               "drivers/net/usb/", "directory confirmed", False),
    "r8152": _module_meta("r8152", "Realtek RTL8152/RTL8153 USB Ethernet adapter",
                          "drivers/net/usb/r8152.c", "source path confirmed", False),
    "rtl8150": _module_meta("rtl8150", "Realtek RTL8150 USB Ethernet adapter",
                            "drivers/net/usb/rtl8150.c", "source path confirmed", False),
}

STOCK_CONFIG_SYMBOLS = (
    "CONFIG_LOCALVERSION_AUTO", "CONFIG_MODULES", "CONFIG_MODVERSIONS", "CONFIG_MODULE_SIG",
    "CONFIG_QCA_CLD_WLAN", "CONFIG_QCA_CLD_WLAN_PROFILE", "CONFIG_SND_USB_AUDIO",
    "CONFIG_USB_ACM", "CONFIG_USB_USBNET", "CONFIG_USB_NET_CDC_SUBSET_ENABLE",
    "CONFIG_USB_RTL8150", "CONFIG_USB_RTL8152",
    "CONFIG_USB_NET_CDCETHER", "CONFIG_USB_NET_CDC_NCM", "CONFIG_USB_NET_RNDIS_HOST",
    "CONFIG_USB_SERIAL", "CONFIG_NUM_ATTACHED_CAMERAS", "CONFIG_SPECTRA_CAMERA",
    "CONFIG_META_USBVDM", "CONFIG_META_USBVDM_QTIPD", "CONFIG_VIRTUAL_SENSOR",
    "CONFIG_SYNCBOSS_SPI", "CONFIG_SYNCBOSS_NSYNC", "CONFIG_SYNCBOSS_POWERSTATE",
    "CONFIG_SYNCBOSS_TIMESYNC", "CONFIG_TYPEC", "CONFIG_USB_PD_POLICY",
    "CONFIG_QPNP_USB_PDPHY", "CONFIG_USB_CONFIGFS_F_FS", "CONFIG_SECURITY_SELINUX",
    "CONFIG_ANDROID_BINDERFS", "CONFIG_ASHMEM", "CONFIG_DM_VERITY", "CONFIG_DM_SNAPSHOT",
    "CONFIG_DM_USER", "CONFIG_DM_DEFAULT_KEY", "CONFIG_OVERLAY_FS", "CONFIG_INCREMENTAL_FS",
    "CONFIG_FS_VERITY", "CONFIG_BUILD_ARM64_DT_OVERLAY", "CONFIG_QCOM_KGSL",
    "CONFIG_BT_SLIM_QCA6390", "CONFIG_CNSS_QCA6390", "CONFIG_CHARGING_THERMAL_CONTROLLER",
    "CONFIG_OCULUS_EXTERNAL_BATTERY", "CONFIG_OCULUS_CHARGING_DOCK",
)

BUILT_IN_GROUPS = [
    {"area": "boot/storage/verity", "config_symbols": ["CONFIG_DM_VERITY", "CONFIG_DM_SNAPSHOT",
        "CONFIG_DM_USER", "CONFIG_DM_DEFAULT_KEY", "CONFIG_SECURITY_SELINUX"],
     "importance": "boot-critical", "note": "Built into the kernel; no vendor .ko in the inventory supplies first-stage storage or verity."},
    {"area": "display/GPU", "config_symbols": ["CONFIG_QCOM_KGSL"],
     "importance": "display-critical", "note": "KGSL and the platform display path are built in. The module named hdmi_dlkm is external-display audio support, not the Quest panel driver."},
    {"area": "touch/input", "config_symbols": ["CONFIG_USB_HIDDEV"],
     "importance": "no dedicated touch module found", "note": "No touchscreen-specific module is in vendor_ko or vendor.img. Quest controller/hand tracking is not a touchscreen driver path."},
    {"area": "USB gadget/charging/USB-PD", "config_symbols": ["CONFIG_USB_DWC3", "CONFIG_USB_DWC3_MSM",
        "CONFIG_USB_GADGET", "CONFIG_USB_CONFIGFS_F_FS", "CONFIG_TYPEC", "CONFIG_USB_PD_POLICY",
        "CONFIG_QPNP_USB_PDPHY", "CONFIG_META_USBVDM", "CONFIG_META_USBVDM_QTIPD"],
     "importance": "USB and charging critical", "note": "Controller, gadget, type-C/PD and Meta vendor extensions are built in; optional USB class/ethernet drivers are modules."},
    {"area": "Wi-Fi/Bluetooth", "config_symbols": ["CONFIG_QCA_CLD_WLAN", "CONFIG_CNSS_QCA6390",
        "CONFIG_BT_SLIM_QCA6390"],
     "importance": "network-critical", "note": "wlan.ko is the QCA WLAN module; CNSS/QCA6390 Bluetooth support is built in. No separate Bluetooth .ko was found."},
    {"area": "camera/sensors/tracking", "config_symbols": ["CONFIG_SPECTRA_CAMERA",
        "CONFIG_NUM_ATTACHED_CAMERAS", "CONFIG_VIRTUAL_SENSOR", "CONFIG_SYNCBOSS_SPI",
        "CONFIG_SYNCBOSS_NSYNC", "CONFIG_SYNCBOSS_POWERSTATE", "CONFIG_SYNCBOSS_TIMESYNC"],
     "importance": "tracking/camera critical", "note": "Camera/Spectra, virtual sensor and SyncBoss drivers are built in; there is no syncboss.ko. Meta tracking HAL/service and firmware remain separate vendor userspace dependencies."},
    {"area": "internal audio/power-state", "config_symbols": ["CONFIG_SND_SOC", "CONFIG_VIRTUAL_SENSOR"],
     "importance": "audio/power-state critical", "note": "Internal audio uses the Q6/ASoC module family; powerstate_mgr.ko is present and observed loaded."},
]


def parse_elf_modinfo(data: bytes) -> dict[str, list[str]]:
    """Read .modinfo from an ELF64 little-endian module without external tools."""
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise ValueError("not an ELF file")
    if data[4] != 2 or data[5] != 1:
        raise ValueError("expected ELF64 little-endian module")
    fields = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
    machine, shoff, shentsize, shnum, shstrndx = fields[1], fields[5], fields[10], fields[11], fields[12]
    if machine != 183:
        raise ValueError(f"expected AArch64 ELF machine 183, found {machine}")
    if shentsize < 64 or shnum == 0 or shstrndx >= shnum:
        raise ValueError("invalid ELF section table")
    sections = []
    for index in range(shnum):
        offset = shoff + index * shentsize
        if offset + 64 > len(data):
            raise ValueError("truncated ELF section table")
        sections.append(struct.unpack_from("<IIQQQQIIQQ", data, offset))
    names_sec = sections[shstrndx]
    name_blob = data[names_sec[4]:names_sec[4] + names_sec[5]]
    modinfo = None
    for section in sections:
        name_off = section[0]
        end = name_blob.find(b"\0", name_off)
        name = name_blob[name_off:end if end >= 0 else len(name_blob)].decode("ascii", "replace")
        if name == ".modinfo":
            start, size = section[4], section[5]
            if start + size > len(data):
                raise ValueError("truncated .modinfo section")
            modinfo = data[start:start + size]
            break
    if modinfo is None:
        raise ValueError("ELF has no .modinfo section")
    parsed: dict[str, list[str]] = {}
    for raw in modinfo.split(b"\0"):
        if not raw or b"=" not in raw:
            continue
        key, value = raw.split(b"=", 1)
        parsed.setdefault(key.decode("ascii", "replace"), []).append(value.decode("utf-8", "replace"))
    return parsed


def read_config(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
        elif line.startswith("# CONFIG_") and line.endswith(" is not set"):
            values[line[2:-len(" is not set")]] = "n"
    return values


def load_ext4_reader(repo_root: Path):
    extractor = repo_root / "vendor/meta/hollywood/extract-files.py"
    spec = importlib.util.spec_from_file_location("hzos_vendor_extractor", extractor)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load ext4 reader from {extractor}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    base = module.Ext4Image

    class InventoryExt4Image(base):
        """Handle the ext4 htree root block used by indexed Android directories."""

        EXT4_INDEX_FL = 0x1000

        def _entries(self, number: int):
            mode, size, flags, _ = self._inode(number)
            data = b"".join(self._data(number))
            indexed = bool(flags & self.EXT4_INDEX_FL)
            for block_start in range(0, len(data), self._block_size):
                block_end = min(block_start + self._block_size, len(data))
                offset = block_start
                entries_seen = 0
                while offset + 8 <= block_end:
                    inode, length, name_length, file_type = struct.unpack_from("<IHBB", data, offset)
                    if length == 0 and not any(data[offset:block_end]):
                        break
                    if length < 8 or offset + length > block_end:
                        # Indexed directory block zero contains dx_root metadata after . and ..;
                        # those bytes are hash-tree entries, not ext4 directory records.
                        if indexed and block_start == 0 and entries_seen >= 2:
                            break
                        raise ValueError(f"{self.description}: malformed ext4 directory inode {number} at {offset}")
                    if inode and name_length <= length - 8:
                        raw_name = data[offset + 8:offset + 8 + name_length]
                        if raw_name not in (b".", b".."):
                            yield raw_name.decode("utf-8", "surrogateescape"), inode
                    offset += length
                    entries_seen += 1
                    # For an indexed directory, skip htree root info/entries after dot and dotdot.
                    if indexed and block_start == 0 and entries_seen >= 2:
                        break

    return InventoryExt4Image


def payload_bytes(source, path: str) -> bytes:
    return b"".join(source.chunks(path))


def decode_module(data: bytes, name: str) -> tuple[bytes, str | None]:
    if name.endswith(".gz"):
        return gzip.decompress(data), "gzip"
    return data, None


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def firmware_string_candidates(data: bytes) -> list[str]:
    """Return conservative printable filename/path candidates from a module."""
    candidates = set()
    for raw in re.findall(rb"[\x20-\x7e]{4,}", data):
        value = raw.decode("ascii", "ignore").strip()
        lower = value.lower()
        looks_like_file = lower.endswith((".bin", ".mbn", ".mdt", ".elf", ".m3", ".b00", ".b01", ".b02", ".b03"))
        looks_like_firmware_path = "/" in value and any(word in lower for word in ("firmware", "wlan", "bluetooth", "adsp", "cdsp"))
        if looks_like_file or looks_like_firmware_path:
            if len(value) <= 240:
                candidates.add(value)
    return sorted(candidates)


def parse_dep_file(text: str) -> dict[str, list[str]]:
    result = {}
    for line in text.splitlines():
        lhs, sep, rhs = line.partition(":")
        if not sep:
            continue
        name = PurePosixPath(lhs.strip()).name
        result[name] = [PurePosixPath(item).name for item in rhs.split()]
    return result


def parse_proc_modules(text: str) -> set[str]:
    loaded = set()
    for line in text.splitlines():
        fields = line.split()
        if fields:
            loaded.add(fields[0].replace("-", "_"))
    return loaded


def parse_modules_load(text: str) -> list[str]:
    return [PurePosixPath(line.strip()).name for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def module_record(filename: str, raw: bytes, origin: str, image_path: str | None,
                  dep_map: dict[str, list[str]], loaded: set[str], load_order: list[str]) -> dict:
    uncompressed, compression = decode_module(raw, filename)
    info = parse_elf_modinfo(uncompressed)
    module_name = info.get("name", [filename.removesuffix(".ko").removesuffix(".gz")])[0]
    source_hint = MODULE_HINTS.get(module_name, _module_meta(module_name, "unclassified; inspect module aliases and source",
                                                              None, "unmapped"))
    depends = info.get("depends", [""])[0]
    modinfo_dependencies = [item for item in depends.split(",") if item]
    modules_dep_dependencies = [item.removesuffix(".ko") for item in dep_map.get(filename, [])]
    dependencies = sorted(set(modinfo_dependencies) | set(modules_dep_dependencies))
    load_position = load_order.index(filename) if filename in load_order else None
    return {
        "name": module_name,
        "file": filename,
        "origin": origin,
        "image_path": image_path,
        "size_bytes": len(raw),
        "sha256": digest(raw),
        "compressed": compression,
        "vermagic": info.get("vermagic", [None])[0],
        "depends": dependencies,
        "modinfo_depends": modinfo_dependencies,
        "modules_dep_depends": modules_dep_dependencies,
        "aliases": sorted(set(info.get("alias", []))),
        "firmware_references": sorted(set(info.get("firmware", []))),
        "firmware_string_candidates": firmware_string_candidates(uncompressed),
        "srcversion": info.get("srcversion", [None])[0],
        "role": source_hint["role"],
        "likely_source_path": source_hint["likely_source_path"],
        "source_path_confidence": source_hint["source_path_confidence"],
        "loaded_in_reference_snapshot": module_name in loaded if loaded else source_hint["loaded_in_reference_snapshot"],
        "modules_load_position": load_position,
    }


def firmware_paths(image_paths: list[str]) -> list[str]:
    prefixes = ("vendor/firmware/", "vendor/firmware_mnt/", "vendor/etc/firmware/",
                "firmware/", "firmware_mnt/", "etc/firmware/")
    return [path for path in image_paths if path.startswith(prefixes)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor-ko", type=Path, default=DEFAULT_VENDOR_KO)
    parser.add_argument("--vendor-image", type=Path, default=DEFAULT_VENDOR_IMAGE)
    parser.add_argument("--kernel-tree", type=Path, default=DEFAULT_KERNEL_TREE)
    parser.add_argument("--kona-defconfig", type=Path, default=DEFAULT_KONA_CONFIG)
    parser.add_argument("--hollywood-defconfig", type=Path, default=DEFAULT_HOLLYWOOD_CONFIG)
    parser.add_argument("--hzos-config", type=Path, default=ROOT / "kernel/configs/hzos.config")
    parser.add_argument("--output", type=Path, default=ROOT / "drivers/inventory/stock-module-inventory.json")
    parser.add_argument("--manifest-output", type=Path, default=ROOT / "drivers/vendor-modules.json")
    args = parser.parse_args(argv)

    if not args.vendor_ko.is_dir():
        parser.error(f"vendor module directory not found: {args.vendor_ko}")
    if not args.kernel_tree.is_dir():
        parser.error(f"kernel source tree not found: {args.kernel_tree}")

    ko_records = []
    for path in sorted(args.vendor_ko.glob("*.ko*")):
        if path.name.endswith((".ko", ".ko.gz")):
            ko_records.append((path.name, path.read_bytes(), "vendor_ko", None))
    if not ko_records:
        parser.error(f"no .ko or .ko.gz files found in {args.vendor_ko}")

    source_to_dep = {}
    image_paths: list[str] = []
    image_module_data: dict[str, tuple[str, bytes]] = {}
    image_load_order: list[str] = []
    image_loaded: set[str] = set()
    if args.vendor_image.is_file():
        Ext4Image = load_ext4_reader(ROOT)
        image = Ext4Image(args.vendor_image)
        try:
            image_paths = image.paths()
            dep_path = next((p for p in image_paths if p.endswith("/modules.dep")), None)
            if dep_path:
                source_to_dep = parse_dep_file(payload_bytes(image, dep_path).decode("utf-8", "replace"))
            load_path = next((p for p in image_paths if p.endswith("/modules.load")), None)
            if load_path:
                image_load_order = parse_modules_load(payload_bytes(image, load_path).decode("utf-8", "replace"))
            proc_snapshot = args.vendor_ko / "proc_modules_and_secontext.txt"
            if proc_snapshot.is_file():
                image_loaded = parse_proc_modules(proc_snapshot.read_text(encoding="utf-8", errors="replace"))
            for path in image_paths:
                if "/lib/modules/" not in f"/{path}" or not path.endswith((".ko", ".ko.gz")):
                    continue
                filename = PurePosixPath(path).name
                image_module_data[filename] = (path, payload_bytes(image, path))
        finally:
            image.close()

    modules = []
    for filename, raw, origin, image_path in ko_records:
        module = module_record(filename, raw, origin, image_path, source_to_dep,
                               image_loaded, image_load_order)
        image_item = image_module_data.get(filename)
        if image_item:
            image_path, image_raw = image_item
            image_info = module_record(filename, image_raw, "vendor_image", image_path,
                                       source_to_dep, image_loaded, image_load_order)
            module["also_in_vendor_image"] = True
            module["vendor_image_path"] = image_path
            module["vendor_image_size_bytes"] = len(image_raw)
            module["vendor_image_sha256"] = digest(image_raw)
            module["vendor_image_vermagic"] = image_info["vermagic"]
            module["vendor_image_aliases"] = image_info["aliases"]
            module["vendor_image_firmware_references"] = image_info["firmware_references"]
        else:
            module["also_in_vendor_image"] = False
        modules.append(module)

    image_only = []
    ko_names = {item[0] for item in ko_records}
    for filename, (image_path, raw) in sorted(image_module_data.items()):
        if filename in ko_names:
            continue
        try:
            image_only.append(module_record(filename, raw, "vendor_image", image_path,
                                             source_to_dep, image_loaded, image_load_order))
        except ValueError as exc:
            image_only.append({"file": filename, "image_path": image_path,
                               "size_bytes": len(raw), "sha256": digest(raw),
                               "parse_error": str(exc)})

    config_kona = read_config(args.kona_defconfig)
    config_hollywood = read_config(args.hollywood_defconfig)
    config_hzos = read_config(args.hzos_config)
    config_comparison = []
    for symbol in STOCK_CONFIG_SYMBOLS:
        kona = config_kona.get(symbol, "n")
        hollywood = config_hollywood.get(symbol, "<not in hollywood fragment>")
        hzos = config_hzos.get(symbol, "<not set by HZOS fragment; inherits base>")
        config_comparison.append({"symbol": symbol, "kona_defconfig": kona,
                                  "hollywood_defconfig": hollywood, "hzos_fragment": hzos})
    explicit_hzos_deltas = [
        {"symbol": key, "value": value,
         "stock_kona_value": config_kona.get(key, "n"),
         "stock_hollywood_value": config_hollywood.get(key, "<not set>")}
        for key, value in sorted(config_hzos.items())
        if config_kona.get(key, "n") != value or config_hollywood.get(key, "<not set>") not in (value, "<not set>")
    ]

    stock_vermagic_values = sorted({m.get("vermagic") for m in modules if m.get("vermagic")})
    image_firmware = firmware_paths(image_paths)
    referenced = sorted({fw for mod in modules for fw in mod.get("firmware_references", [])})
    firmware_matches = []
    for reference in referenced:
        base = PurePosixPath(reference).name
        matches = [path for path in image_firmware if path == reference.lstrip("/") or PurePosixPath(path).name == base]
        firmware_matches.append({"reference": reference, "vendor_image_matches": matches,
                                 "found_in_vendor_image": bool(matches)})
    firmware_string_matches = []
    for module in modules:
        for candidate in module.get("firmware_string_candidates", []):
            base = PurePosixPath(candidate).name.lower()
            matches = [path for path in image_firmware if PurePosixPath(path).name.lower() == base]
            if matches:
                firmware_string_matches.append({"module": module["name"], "candidate": candidate,
                                                "vendor_image_matches": matches})

    inventory = {
        "schema_version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inputs": {"vendor_ko": str(args.vendor_ko.resolve()),
                   "vendor_image": str(args.vendor_image.resolve()) if args.vendor_image.is_file() else None,
                   "kernel_tree": str(args.kernel_tree.resolve()),
                   "kona_defconfig": str(args.kona_defconfig.resolve()),
                   "hollywood_defconfig": str(args.hollywood_defconfig.resolve()),
                   "hzos_config_read_only_reference": str(args.hzos_config.resolve())},
        "stock_module_vermagic_values": stock_vermagic_values,
        "module_count_vendor_ko": len(modules),
        "module_count_vendor_image": len(image_module_data),
        "modules_missing_from_vendor_image": sorted(m["file"] for m in modules if not m["also_in_vendor_image"]),
        "modules_only_in_vendor_image": image_only,
        "modules": modules,
        "modules_load_order_from_vendor_image": image_load_order,
        "reference_proc_modules_snapshot": sorted(image_loaded),
        "module_dependencies_from_vendor_image_modules_dep": source_to_dep,
        "firmware_references_from_modinfo": firmware_matches,
        "firmware_candidate_strings_from_module_elf": firmware_string_matches,
        "vendor_image_firmware_file_count": len(image_firmware),
        "vendor_image_firmware_files": image_firmware,
        "built_in_driver_groups": BUILT_IN_GROUPS,
        "config_comparison": config_comparison,
        "explicit_hzos_config_deltas_vs_stock_inputs": explicit_hzos_deltas,
        "analysis_notes": [
            "The defconfig comparison is a textual baseline comparison; Kconfig defaults are resolved only by the kernel build's merge_config/make step.",
            "Modules absent from the explicit HZOS fragment inherit the two stock defconfigs; absence here is not a missing effective kernel option.",
            "Firmware references list ELF .modinfo firmware= fields only; drivers can also construct request_firmware() names dynamically.",
            "ELF string candidates are heuristic; a matching filename is not proof that the driver requests it on hollywood.",
            "Likely source paths are hints from Meta source layout and are not proof that the binary was built from this checkout.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    manifest_modules = []
    for module in modules:
        manifest_modules.append({
            "name": module["name"], "filename": module["file"],
            "destination": f"/vendor/lib/modules/{module['file']}",
            "source_hint": module["vendor_image_path"] if module["also_in_vendor_image"] else "local authorized vendor_ko staging source",
            "sha256": module.get("vendor_image_sha256", module["sha256"]),
            "size_bytes": module.get("vendor_image_size_bytes", module["size_bytes"]),
            "depends": module["depends"], "role": module["role"],
            "modinfo_depends": module["modinfo_depends"],
            "modules_dep_depends": module["modules_dep_depends"],
            "load_observed": module["loaded_in_reference_snapshot"],
            "load_policy": ("replicate stock modules.load/init policy" if module["modules_load_position"] is not None
                            else "retain for stock demand/explicit init; do not eagerly load without a stock rule"),
            "modules_load_position": module["modules_load_position"],
            "firmware_references": module["firmware_references"],
            "firmware_string_candidates": module["firmware_string_candidates"],
        })
    manifest = {
        "schema_version": 1,
        "description": "Metadata-only staging/load manifest for authorized stock Quest 2 vendor modules; no module payloads are stored here.",
        "target": "hollywood / SM8250 kona / Linux 4.19.325",
        "destination_directory": "/vendor/lib/modules",
        "source_policy": "Copy exact files from the authorized vendor.img or local vendor_ko source into ignored local staging. Never add .ko payloads to git.",
        "stock_vermagic": stock_vermagic_values,
        "modules": manifest_modules,
    }
    args.manifest_output.parent.mkdir(parents=True, exist_ok=True)
    args.manifest_output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"inventory: {args.output} ({len(modules)} vendor_ko modules, {len(image_module_data)} image modules)")
    print(f"manifest: {args.manifest_output}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, struct.error) as exc:
        print(f"inventory_modules: {exc}", file=sys.stderr)
        raise SystemExit(2)

