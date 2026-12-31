#!/usr/bin/env python3
"""Put the HZOS-built kernel into the working GSI diagnostic boot image (offline).

The v137 diagnostic image boots the HZOS GSI with Meta's kernel. This replaces only its kernel section, so
a test of the result has a single variable. Ramdisk, base DTBs, command line, load addresses and AVB salt
and properties stay as they are; boot id, AVB digest and sizes are recomputed by boot/bootimg.py.

Before writing, it checks that the kernel is the one recorded in build-info.txt, that the DTBs of the
template are the ones the kernel build produced, and that the template is a permissive diagnostic image.
A .json file with every hash is written next to the image.

SAFETY: offline only; no adb/fastboot/device access. Boot the output only via `fastboot boot` (temporary RAM
boot) with the one-shot DSU image. See docs/KERNEL_BOOT.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "boot"))
import bootimg  # type: ignore  # noqa: E402
from bootimg import BootImage, BootImageError  # type: ignore  # noqa: E402

DEFAULT_TEMPLATE = REPO / "artifacts" / "boot" / "hzos-diagnostic-v137-apexflat.img"
DEFAULT_KERNEL_DIR = REPO / "artifacts" / "kernel" / "hollywood"
DEFAULT_OUTPUT = REPO / "artifacts" / "boot" / "hzos-kernel-diagnostic-gsi.img"

# The image that booted the GSI on 2026-12-30. A rebuilt template may differ, so this is only reported.
TESTED_TEMPLATE = "ad4ffbbfb2f56dfa0bd8a4919ccc3139bf5912954214359105e0cefac713dbb2"
DIAGNOSTIC_CMDLINE = ("enforcing=0", "androidboot.selinux=permissive", "audit=0")
DIAGNOSTIC_ENTRIES = ("init", "init.real", "claude-apex-setup.elf", "claude-apexd-v114.rc")
KEPT = ("ramdisk", "second", "recovery_dtbo", "dtb", "cmdline", "name", "os_version", "kernel_addr",
        "ramdisk_addr", "second_addr", "tags_addr", "dtb_addr")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def kernel_version(kernel: bytes) -> str:
    match = re.search(rb"Linux version \d[^\n\0]*", kernel)
    if not match:
        raise BootImageError("kernel has no version string")
    return match.group().decode("ascii", "replace")


def recorded_hashes(build_info: pathlib.Path) -> dict:
    """Return {relative path: sha256} from the file kernel/scripts/build.sh writes."""
    lines = re.findall(r"^([0-9a-f]{64})\s+\*?\./(\S+)$", build_info.read_text(encoding="utf-8"), re.M)
    return {name: digest for digest, name in lines}


def check_template(image: BootImage) -> None:
    missing = [t for t in DIAGNOSTIC_CMDLINE if t not in image.cmdline.split()]
    names = {e.name for e in bootimg.read_cpio(bootimg.unzip_ramdisk(image.ramdisk))}
    missing += [n for n in DIAGNOSTIC_ENTRIES if n not in names]
    if missing:
        raise BootImageError(f"template is not a GSI diagnostic image, missing: {', '.join(missing)}")


def check_build(kernel: bytes, dtbs: dict, recorded: dict) -> None:
    for name, data in {"Image": kernel, **dtbs}.items():
        if recorded.get(name) != sha256(data):
            raise BootImageError(f"{name} does not match build-info.txt")


def check_only_kernel_changed(old: BootImage, new: BootImage, kernel: bytes) -> None:
    if new.kernel != kernel:
        raise BootImageError("output does not contain the requested kernel")
    changed = [n for n in KEPT if getattr(old, n) != getattr(new, n)]
    changed += [n for n in ("salt", "partition", "properties") if getattr(old.avb, n) != getattr(new.avb, n)]
    if changed:
        raise BootImageError(f"more than the kernel changed: {', '.join(changed)}")


def build(template_data: bytes, kernel_dir: pathlib.Path) -> tuple[bytes, dict]:
    """Return (image bytes, manifest dict)."""
    problems = bootimg.verify(template_data)
    if problems:
        raise BootImageError("template is not usable: " + "; ".join(problems))
    template = BootImage.parse(template_data)
    check_template(template)

    kernel = (kernel_dir / "Image").read_bytes()
    dtbs = {f"dtbs/{p.name}": p.read_bytes() for p in sorted((kernel_dir / "dtbs").glob("*.dtb"))}
    check_build(kernel, dtbs, recorded_hashes(kernel_dir / "build-info.txt"))
    # The order differs (ABL selects by msm-id), so compare the sets.
    if sorted(bootimg.split_dtbs(template.dtb)) != sorted(dtbs.values()):
        raise BootImageError("the DTBs of the template are not the ones built with this kernel")

    data = bootimg.repack(template_data, kernel=kernel)  # verifies its output
    image = BootImage.parse(data)
    check_only_kernel_changed(template, image, kernel)
    summary = bootimg.summary(data)
    manifest = {
        "image_sha256": summary["sha256"],
        "template_sha256": sha256(template_data),
        "template_is_tested_v137": sha256(template_data) == TESTED_TEMPLATE,
        "kernel": {"sha256": sha256(kernel), "version": kernel_version(kernel)},
        "replaced_kernel": {"sha256": sha256(template.kernel), "version": kernel_version(template.kernel)},
        "ramdisk_sha256": sha256(image.ramdisk),
        "dtb_sha256": sha256(image.dtb),
        "built_dtbs": {name: sha256(d) for name, d in dtbs.items()},
        **{k: summary[k] for k in ("file_size", "payload_size", "sections", "header", "boot_id", "cmdline", "avb")},
    }
    return data, manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", type=pathlib.Path, default=DEFAULT_TEMPLATE,
                    help="GSI diagnostic boot image (read-only input)")
    ap.add_argument("--kernel-dir", type=pathlib.Path, default=DEFAULT_KERNEL_DIR,
                    help="output of kernel/scripts/build.sh")
    ap.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    args = ap.parse_args(argv)
    try:
        # write_new() refuses to replace any of these.
        inputs = [args.template, *(p for p in args.kernel_dir.rglob("*") if p.is_file())]
        data, manifest = build(args.template.read_bytes(), args.kernel_dir)
        path = bootimg.write_new(args.output, data, inputs)
        bootimg.write_new(path.with_suffix(".json"), json.dumps(manifest, indent=2).encode() + b"\n", inputs)
        problems = bootimg.verify(path.read_bytes())
        if problems:
            raise BootImageError(f"{path} does not verify after writing: " + "; ".join(problems))
    except (BootImageError, OSError) as e:
        print(f"build_hzos_kernel_gsi_boot: {e}", file=sys.stderr)
        return 1
    if not manifest["template_is_tested_v137"]:
        print("note: the template is not the v137 image that was tested on the headset")
    print(f"{path} ({len(data)} bytes) sha256={manifest['image_sha256']}")
    print(f"kernel: {manifest['kernel']['version']}")
    print(f"replaces: {manifest['replaced_kernel']['version']}")
    print(f"boot id: {manifest['boot_id']}")
    print(f"cmdline: {manifest['cmdline']}")
    print("bootimg verify: ok, only the kernel differs from the template")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
