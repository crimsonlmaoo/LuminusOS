#!/usr/bin/env python3
"""Resolve the hollywood config against the real Kconfig tree without a compiler.

This runs the kernel's own Kconfig files through kconfiglib, with a stub toolchain that reports
the pinned clang version and accepts every compiler probe. It answers two questions before anyone
spends an hour on a build:

  1. do the discovered defconfigs reproduce the config embedded in the stock kernel? (--baseline)
  2. does every line of the HZOS fragment survive dependency resolution?

It needs a Linux host (Kconfig shells out to sh) and kconfiglib, which is not vendored here:
    pip install kconfiglib          # or --kconfiglib-dir DIR

The authoritative answer is still `check_config.py applied` on the .config of a real build.
"""
import argparse
import os
import pathlib
import re
import stat
import sys
import tempfile

# clang 14 only accepts zero-initialised autos behind the long opt-in flag, so the stub must too.
STUB = """#!/bin/sh
case "$*" in
  *--version*) echo "{banner}"; exit 0;;
  *-enable-trivial-auto-var-init-zero-knowing-it-will-be-removed-from-clang*) exit 0;;
  *-ftrivial-auto-var-init=zero*) exit 1;;
esac
for a in "$@"; do
  case "$a" in
    -v) echo "{banner}"; exit 0;;
    -E) sed -e 's/__clang_major__/{maj}/g' -e 's/__clang_minor__/{min}/g' \
            -e 's/__clang_patchlevel__/{pat}/g' -e 's/__GNUC_PATCHLEVEL__/1/g' \
            -e 's/__GNUC_MINOR__/2/g' -e 's/__GNUC__/4/g'; exit 0;;
  esac
done
exit 0
"""


def parse_config(path):
    out = {}
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"(CONFIG_\w+)=(.*)$", line)
        if m:
            out[m[1]] = m[2]
            continue
        m = re.match(r"# (CONFIG_\w+) is not set$", line)
        if m:
            out[m[1]] = "n"
    return out


def make_stub(directory, name, banner, version):
    major, minor, patch = version.split(".")
    stub = pathlib.Path(directory) / name
    stub.write_text(STUB.format(banner=banner, maj=major, min=minor, pat=patch), encoding="utf-8", newline="\n")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return str(stub)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", required=True, type=pathlib.Path, help="kernel tree with LF line endings")
    ap.add_argument("--defconfig", action="append", required=True, type=pathlib.Path, help="base defconfig, in merge order")
    ap.add_argument("--fragment", action="append", default=[], type=pathlib.Path)
    ap.add_argument("--baseline", type=pathlib.Path, help="stock .config to compare the base config with")
    ap.add_argument("--out", type=pathlib.Path, help="write the resolved .config here")
    ap.add_argument("--kconfiglib-dir", type=pathlib.Path)
    ap.add_argument("--clang-version", default="14.0.7")
    ap.add_argument("--clang-revision", default="r450784e")
    a = ap.parse_args()
    if a.kconfiglib_dir:
        sys.path.insert(0, str(a.kconfiglib_dir.resolve()))
    try:
        import kconfiglib
    except ImportError:
        print("resolve_kconfig: kconfiglib is not installed (pip install kconfiglib)", file=sys.stderr)
        return 2

    defconfigs = [p.resolve() for p in a.defconfig]
    fragments = [p.resolve() for p in a.fragment]
    baseline = parse_config(a.baseline) if a.baseline else None
    out = a.out.resolve() if a.out else None

    with tempfile.TemporaryDirectory(prefix="hzos-kconfig-") as tmp:
        cc = make_stub(tmp, "clang", f"Android (based on {a.clang_revision}) clang version {a.clang_version}",
                       a.clang_version)
        ld = make_stub(tmp, "ld.lld", f"LLD {a.clang_version} (compatible with GNU linkers)", a.clang_version)
        makefile = (a.tree / "Makefile").read_text(encoding="utf-8")
        version = ".".join(re.search(rf"^{k} = (\d+)$", makefile, re.M)[1]
                           for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL"))
        os.environ.update(srctree=str(a.tree.resolve()), ARCH="arm64", SRCARCH="arm64", KERNELVERSION=version,
                          CONFIG_="CONFIG_", CC=cc, LD=ld, NM=cc, OBJCOPY=cc, HOSTCC=cc, HOSTCXX=cc,
                          CC_VERSION_TEXT=f"clang version {a.clang_version}", CLANG_FLAGS="")
        os.chdir(a.tree)
        kconf = kconfiglib.Kconfig("Kconfig", warn=False)
        for i, path in enumerate(defconfigs):
            kconf.load_config(str(path), replace=(i == 0))
        base = os.path.join(tmp, "base.config")
        kconf.write_config(base)
        base_values = parse_config(base)
        for path in fragments:
            kconf.load_config(str(path), replace=False)
        final = os.path.join(tmp, "final.config")
        kconf.write_config(final)
        final_values = parse_config(final)
        if out:
            out.write_text(pathlib.Path(final).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")

    print(f"resolved {len(base_values)} symbols from {len(defconfigs)} defconfig(s)")
    if baseline is not None:
        diffs = sorted(k for k in base_values.keys() | baseline.keys()
                       if base_values.get(k, "n") != baseline.get(k, "n"))
        print(f"baseline differences: {len(diffs)}")
        for k in diffs:
            print(f"  {k}: resolved={base_values.get(k, 'n')} stock={baseline.get(k, 'n')}")

    failed = 0
    for path in fragments:
        for key, want in parse_config(path).items():
            got = final_values.get(key, "n")
            if got != want:
                failed += 1
                print(f"NOT APPLIED {key}: wanted {want}, resolved {got}")
    if fragments:
        changed = sorted(k for k in base_values.keys() | final_values.keys()
                         if base_values.get(k, "n") != final_values.get(k, "n"))
        print(f"fragment changes {len(changed)} symbol(s) relative to the base:")
        for k in changed:
            print(f"  {k}: {base_values.get(k, 'n')} -> {final_values.get(k, 'n')}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
