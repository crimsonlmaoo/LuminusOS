#!/usr/bin/env python3
"""Compact view of `dexdump -d` output: calls, strings and branches for one class.

usage: dexview.py dump.txt 'Lcom/foo/Bar;' [method]   |   dexview.py dump.txt --classes REGEX
"""
import re
import sys

text = open(sys.argv[1], encoding="utf-8", errors="replace")
if sys.argv[2] == "--classes":
    for line in text:
        if "Class descriptor" in line and re.search(sys.argv[3], line):
            print(line.split("'")[1])
    raise SystemExit
want, method = sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None
on = show = False
for line in text:
    if "Class descriptor" in line:
        on = line.split("'")[1] == want
    if not on:
        continue
    m = re.match(r"^\s+name\s+: '(.*)'", line)
    if m:
        name = m.group(1)
        show = method in (None, name)
        pending = True
        continue
    if show and re.match(r"^\s+type\s+:", line) and pending:
        print(f"## {name} {line.split(chr(39))[1]}")
        pending = False
    m = re.search(r"\|([0-9a-f]{4}): (.*)", line)
    if show and m and re.match(r"invoke|const|if-|goto|return|sget|iget|throw|new-inst|check-cast|move-res|iput|sput|move-exc", m.group(2)):
        print(m.group(1), re.sub(r" // (method|field|string|type)@.*", "", m.group(2)))
    elif show and re.match(r"^\s+(0x[0-9a-f]+ - 0x[0-9a-f]+\s*$|\S+ -> 0x)", line):
        print("   catch", line.strip())
