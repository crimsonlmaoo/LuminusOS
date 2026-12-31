#!/usr/bin/env python3
"""Offline checks for HZOS kernel config fragments (stdlib only).

  symbols   every symbol in the fragments is defined in the tree, with a value of the right type
  applied   every fragment line is present in a resolved .config
  kmi       which symbols that differ between two .configs are visible in kernel headers, i.e.
            could change a structure the prebuilt vendor modules were compiled against
"""
import argparse
import os
import pathlib
import re
import sys

LINE_SET = re.compile(r"(CONFIG_[A-Za-z0-9_]+)=(.*)$")
LINE_UNSET = re.compile(r"# (CONFIG_[A-Za-z0-9_]+) is not set$")
DEFINITION = re.compile(r"\s*(?:menu)?config\s+([A-Za-z0-9_]+)\s*(?:#.*)?$")
TYPE = re.compile(r"\s+(bool|tristate|string|int|hex|def_bool|def_tristate)\b")
VALUE = {
    "bool": re.compile(r"[yn]$"),
    "tristate": re.compile(r"[ymn]$"),
    "int": re.compile(r"-?\d+$"),
    "hex": re.compile(r"(0x)?[0-9A-Fa-f]+$"),
    "string": re.compile(r'".*"$'),
}
HEADER_DIRS = ("include", "arch/arm64/include")


class ConfigError(Exception):
    pass


def parse_fragment(path):
    """Return [(symbol, value)] in file order; an unset symbol has the value 'n'."""
    out = []
    for n, raw in enumerate(pathlib.Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        m = LINE_SET.match(line)
        if m:
            out.append((m[1], m[2]))
            continue
        m = LINE_UNSET.match(line)
        if m:
            out.append((m[1], "n"))
        elif line and not line.startswith("#"):
            raise ConfigError(f"{path}:{n}: not a config line: {line}")
        elif line.startswith("# CONFIG_"):
            raise ConfigError(f"{path}:{n}: malformed 'is not set' line: {line}")
    return out


def load_config(path):
    return dict(parse_fragment(path))


def scan_kconfig(tree):
    """Map symbol name -> set of declared types over every Kconfig file in the tree."""
    symbols = {}
    for base, dirs, files in os.walk(tree):
        dirs[:] = sorted(d for d in dirs if d != ".git")
        for name in files:
            if not name.startswith("Kconfig"):
                continue
            current = None
            text = pathlib.Path(base, name).read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                m = DEFINITION.match(line)
                if m:
                    current = symbols.setdefault(m[1], set())
                    continue
                m = TYPE.match(line)
                if m and current is not None:
                    current.add(m[1].replace("def_", ""))
    if not symbols:
        raise ConfigError(f"no Kconfig definitions under {tree}")
    return symbols


def check_symbols(symbols, fragments):
    problems = []
    for path in fragments:
        seen = set()
        for key, value in parse_fragment(path):
            name = key[len("CONFIG_"):]
            if key in seen:
                problems.append(f"{path}: {key} is listed twice")
            seen.add(key)
            if name not in symbols:
                problems.append(f"{path}: {key} is not defined in this kernel tree")
                continue
            types = symbols[name]
            if types and not any(VALUE[t].match(value) for t in types):
                problems.append(f"{path}: {key}={value} does not fit type {'/'.join(sorted(types))}")
    return problems


def check_applied(config, fragments):
    # Later fragments override earlier ones, as merge_config.sh does.
    wanted = {}
    for path in fragments:
        wanted.update(parse_fragment(path))
    return [f"{k}: wanted {v}, .config has {config.get(k, 'n')}"
            for k, v in wanted.items() if config.get(k, "n") != v]


def changed_symbols(base, new):
    return sorted(k for k in base.keys() | new.keys() if base.get(k, "n") != new.get(k, "n"))


def header_references(tree, symbols):
    wanted = set(symbols)
    token = re.compile(r"\bCONFIG_[A-Za-z0-9_]+")
    hits = {}
    for top in HEADER_DIRS:
        root = pathlib.Path(tree, top)
        if not root.is_dir():
            raise ConfigError(f"{root} is missing; kmi needs a full kernel tree")
        for path in sorted(root.rglob("*.h")):
            if not path.is_file():
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for name in token.findall(line):
                    # Headers also test CONFIG_X_MODULE for tristate symbols.
                    if name.endswith("_MODULE") and name not in wanted:
                        name = name[:-len("_MODULE")]
                    if name in wanted:
                        hits.setdefault(name, []).append(f"{path.relative_to(tree).as_posix()}:{n}")
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("symbols")
    p.add_argument("--tree", required=True, type=pathlib.Path)
    p.add_argument("fragments", nargs="+", type=pathlib.Path)
    p = sub.add_parser("applied")
    p.add_argument("--config", required=True, type=pathlib.Path)
    p.add_argument("fragments", nargs="+", type=pathlib.Path)
    p = sub.add_parser("kmi")
    p.add_argument("--tree", required=True, type=pathlib.Path)
    p.add_argument("--base", required=True, type=pathlib.Path)
    p.add_argument("--new", required=True, type=pathlib.Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "symbols":
            problems = check_symbols(scan_kconfig(a.tree), a.fragments)
        elif a.cmd == "applied":
            problems = check_applied(load_config(a.config), a.fragments)
        else:
            changed = changed_symbols(load_config(a.base), load_config(a.new))
            hits = header_references(a.tree, changed)
            print(f"{len(changed)} symbol(s) differ, {len(hits)} referenced in headers")
            for name in changed:
                print(f"  {'REVIEW' if name in hits else 'ok    '} {name} {' '.join(hits.get(name, []))}".rstrip())
            return 0
    except (ConfigError, OSError) as e:
        print(f"check_config: {e}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    print(f"{a.cmd}: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
