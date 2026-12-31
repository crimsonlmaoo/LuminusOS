#!/usr/bin/env python3
"""Assemble a temporary HZOS boot image from a stock boot image and a profile.

    python -u -X utf8 boot/assemble.py --profile gsi  --template STOCK.img --donor V134.img
    python -u -X utf8 boot/assemble.py --profile hzos --template STOCK.img --donor V134.img \\
        --kernel-dir artifacts/kernel/hollywood --set sensors=shim --set tracking=1

The result goes to artifacts/boot/ (ignored by git: it contains Meta's kernel and init) together
with a .json file that records every input. Nothing here talks to a device.

--template  image that provides the kernel, DTBs, stock init and AVB data. It is only read.
--donor     image whose ramdisk holds the files that profiles call "donor:", which is
            quest2android-diagnostic-v134.img. They are derived from Meta's vendor image, so they
            are not in the repository.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

import bootimg
from bootimg import BootImage, BootImageError, Entry

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
PROFILES = HERE / "profiles"
OUT = REPO / "artifacts" / "boot"
sys.path.insert(0, str(HERE / "init"))
import build as init_build  # noqa: E402
sys.path.insert(0, str(REPO / "scripts"))
from build_metalogshim import BuildError as MetalogshimBuildError  # noqa: E402
from build_metalogshim import build_metalogshim  # noqa: E402

TEXT_SUFFIXES = {".cfg", ".cil", ".rc", ".sh", ".xml"}
DIR, FILE, EXEC = 0o040755, 0o100644, 0o100750
# operation -> least number of arguments; keep in step with overlay.c
VERBS = {"stage": 3, "bind": 2, "bind-dir": 2, "drop-service": 2, "service-option": 3, "drop-lines": 2,
         "replace": 3, "insert-after": 4}


def unix_text(name, data):
    # Git may check these files out with CRLF on Windows; init and sh would choke on it.
    return data.replace(b"\r\n", b"\n") if pathlib.PurePosixPath(name).suffix in TEXT_SUFFIXES else data


def known_settings():
    """The settings table of the shim: {key: choices}, where choices is None for free text."""
    source = (HERE / "init" / "src" / "config.c").read_text(encoding="utf-8")
    rows = re.findall(r'^\s*\{"(\w+)", (NULL|"[^"]*"), "[^"]*"\},', source, re.M)
    if not rows:
        raise BootImageError("cannot find the settings table in config.c")
    return {key: None if choices == "NULL" else choices.strip('"') for key, choices in rows}


def check_setting(settings, key, value):
    if key not in settings:
        raise BootImageError(f"unknown setting {key}")
    choices = settings[key]
    ok = bool(value) if choices is None else value.isdigit() if choices == "#" else value in choices.split("|")
    if not ok:
        raise BootImageError(f"{key}={value} is not valid (choices: {choices or 'text'})")


def make_config(text, overrides, settings):
    lines, seen = [], set()
    for line in text.splitlines():
        key, eq, value = line.partition("=")
        if line.startswith("#") or not line.strip():
            lines.append(line)
            continue
        if not eq:
            raise BootImageError(f"boot.cfg: bad line {line!r}")
        key = key.strip()
        value = overrides.get(key, value.strip())
        check_setting(settings, key, value)
        seen.add(key)
        lines.append(f"{key}={value}")
    for key in overrides.keys() - seen:
        check_setting(settings, key, overrides[key])
        lines.append(f"{key}={overrides[key]}")
    return "\n".join(lines) + "\n"


def check_overlay(text, payload, settings):
    used = set()
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            if not line.endswith("]"):
                raise BootImageError(f"overlay line {n}: unterminated section")
            for condition in line[1:-1].split():
                key, _, value = condition.partition("=")
                check_setting(settings, key, value)
            continue
        verb, *args = line.lstrip("?").split()
        if verb not in VERBS or len(args) < VERBS[verb]:
            raise BootImageError(f"overlay line {n}: bad operation {line!r}")
        if verb in ("stage", "bind"):
            if args[0] not in payload:
                raise BootImageError(f"overlay line {n}: no payload {args[0]}")
            used.add(args[0])
    if payload - used:
        raise BootImageError(f"payload never used: {', '.join(sorted(payload - used))}")


def load_payload(spec, donor, ndk, clang=None):
    result, donor_files = {}, None
    for name, source in spec.items():
        kind, _, where = source.partition(":")
        if kind == "profile":
            data = (PROFILES / where).read_bytes()
        elif kind == "repo":
            data = (REPO / where).read_bytes()
        elif kind == "build" and where == "apex-setup":
            data = init_build.build_legacy_helper(OUT / "init" / "apex-setup", ndk).read_bytes()
        elif kind == "build" and where == "libmetalogshim":
            clang = clang or os.environ.get("ANDROID_NDK_CLANG")
            if clang is None:
                raise BootImageError("payload libmetalogshim.so needs --clang or ANDROID_NDK_CLANG")
            data = build_metalogshim(clang, OUT / "metalogshim" / "libmetalogshim.so").read_bytes()
        elif kind == "donor":
            if donor is None:
                raise BootImageError(f"payload {name} needs --donor")
            if donor_files is None:
                image = BootImage.parse(pathlib.Path(donor).read_bytes())
                donor_files = {e.name: e.data for e in bootimg.read_cpio(bootimg.unzip_ramdisk(image.ramdisk))}
            if where not in donor_files:
                raise BootImageError(f"{donor} has no {where}")
            data = donor_files[where]
        else:
            raise BootImageError(f"unknown payload source {source}")
        result[name] = unix_text(name, data)
    return result


def install_shim(entries, init, config, overlay, payload):
    """Return the ramdisk with our init in front of the stock one."""
    names = {e.name for e in entries}
    if "init" not in names or "init.real" in names:
        raise BootImageError("the template must be a stock image: /init present and no /init.real")
    out = []
    for e in entries:
        if e.name == "init":
            e = bootimg.replace(e, name="init.real")
        out.append(e)
    files = {"etc/hzos/boot.cfg": config.encode(), "etc/hzos/overlay.cfg": overlay.encode()}
    files.update({f"etc/hzos/payload/{n}": d for n, d in sorted(payload.items())})
    out += [Entry(d, DIR) for d in ("etc", "etc/hzos", "etc/hzos/payload") if d not in names]
    out += [Entry(n, FILE, d) for n, d in files.items()]
    out.append(Entry("init", EXEC, init))
    return out


def assemble(profile, template, donor=None, init=None, kernel_dir=None, overrides=None, cmdline_add=(),
             cmdline_remove=(), ndk=None, clang=None):
    """Return (image bytes, manifest dict)."""
    settings = known_settings()
    directory = PROFILES / profile
    spec = json.loads((directory / "profile.json").read_text(encoding="utf-8"))
    config = make_config((directory / "boot.cfg").read_text(encoding="utf-8"), overrides or {}, settings)
    # "[]" ends the last section of one file so that it does not leak into the next.
    overlay = "\n[]\n".join((PROFILES / p).read_text(encoding="utf-8") for p in spec["overlay"])
    check_overlay(overlay, set(spec["payload"]), settings)
    payload = load_payload(spec["payload"], donor, ndk, clang)
    init = pathlib.Path(init) if init else init_build.build_init("arm64", ndk=ndk)
    init_build.check_elf(init, init_build.ABIS["arm64"][1])
    init_data = init.read_bytes()

    kernel = dtbs = None
    if kernel_dir:
        kernel_dir = pathlib.Path(kernel_dir)
        kernel = (kernel_dir / "Image").read_bytes()
        files = sorted((kernel_dir / "dtbs").glob("*.dtb"))
        if not files:
            raise BootImageError(f"no DTBs in {kernel_dir / 'dtbs'}")
        dtbs = b"".join(f.read_bytes() for f in files)

    template_data = pathlib.Path(template).read_bytes()
    image = bootimg.repack(
        template_data, kernel=kernel, dtbs=dtbs,
        edit_ramdisk=lambda entries: install_shim(entries, init_data, config, overlay, payload),
        cmdline_add=[*spec["cmdline_add"], *cmdline_add], cmdline_remove=cmdline_remove)
    sha = lambda data: hashlib.sha256(data).hexdigest()
    manifest = {
        "profile": profile,
        "image_sha256": sha(image),
        "template_sha256": sha(template_data),
        "init_sha256": sha(init_data),
        "kernel": "from template" if kernel is None else sha(kernel),
        "dtbs": "from template" if dtbs is None else sha(dtbs),
        "cmdline": BootImage.parse(image).cmdline,
        "config": dict(l.split("=", 1) for l in config.splitlines() if l and not l.startswith("#")),
        "payload_sha256": {n: sha(d) for n, d in sorted(payload.items())},
    }
    return image, manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", required=True, choices=sorted(p.parent.name for p in PROFILES.glob("*/profile.json")))
    ap.add_argument("--template", required=True, type=pathlib.Path)
    ap.add_argument("--donor", type=pathlib.Path)
    ap.add_argument("--init", type=pathlib.Path, help="use this shim binary instead of building it")
    ap.add_argument("--kernel-dir", type=pathlib.Path, help="output of kernel/scripts/build.sh")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override a boot.cfg setting")
    ap.add_argument("--cmdline-add", action="append", default=[], metavar="TOKEN")
    ap.add_argument("--cmdline-remove", action="append", default=[], metavar="KEY")
    ap.add_argument("--ndk", type=pathlib.Path)
    ap.add_argument("--clang", type=pathlib.Path,
                    help="Android NDK clang used to source-build libmetalogshim.so (or set ANDROID_NDK_CLANG)")
    ap.add_argument("--out", type=pathlib.Path)
    a = ap.parse_args(argv)
    try:
        overrides = {}
        for item in a.set:
            key, eq, value = item.partition("=")
            if not eq:
                raise BootImageError(f"--set {item}: expected KEY=VALUE")
            overrides[key] = value
        image, manifest = assemble(a.profile, a.template, a.donor, a.init, a.kernel_dir, overrides,
                                   a.cmdline_add, a.cmdline_remove, a.ndk, a.clang)
        out = a.out or OUT / f"hzos-boot-{a.profile}.img"
        path = bootimg.write_new(out, image, filter(None, [a.template, a.donor]))
        bootimg.write_new(path.with_suffix(".json"), json.dumps(manifest, indent=2).encode() + b"\n")
    except (BootImageError, init_build.BuildError, MetalogshimBuildError, OSError) as e:
        print(f"assemble: {e}", file=sys.stderr)
        return 1
    print(f"{path} ({len(image)} bytes) sha256={manifest['image_sha256']}")
    print(f"cmdline ({len(manifest['cmdline'])} of {bootimg.CMDLINE_FIELD - 1} bytes): {manifest['cmdline']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
