#!/usr/bin/env python3
"""HZOS v71 VrShell bytecode compatibility patches (Android 14 GSI).

The stock v71 VrShell targets Oculus OS (Android 12) and assumes platform
services that do not exist on the Android 14 HZOS GSI. Five tiny instruction
edits let ShellApplication / ShellService initialize far enough to reach the
native ShellAppBase constructor (the remaining blocker is the missing VR
runtime, tracked in docs/VRSHELL_RUNTIME.md):

  1. classes.dex  LX/0ZD;.A00(Object)V   non-null assertion helper -> accept null
  2. classes2.dex LX/0eD;.A00(Handler)V  SpatialInputHostManager listener setup -> no-op
  3. classes2.dex ShellService.onCreate  nop setGlobalInputFilter invoke (manager is null)
  4. classes2.dex ShellService.onDestroy nop setGlobalInputFilter invoke
  5. classes2.dex ShellService.AC8       skip injectInputEvent on the null manager

Each edit keeps the method's code_item size and instruction count intact, so
only instruction words (and the DEX checksum/signature) change.

Usage:
    patch_vrshell_v71ui.py INPUT.apk OUTPUT.apk

INPUT is expected to be a VrShell APK that already has the extra classes3-5.dex
and manifest patches (see build_vrshell_v71ui.py); applying the patches again to
an already patched APK fails the prologue assertions instead of corrupting it.
"""
from __future__ import annotations

import pathlib
import struct
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import dex_patch  # noqa: E402


def _find_one(dex: dex_patch.Dex, cls: str, name: str, proto: str) -> int:
    hits = dex.find_methods(cls, name, proto)
    if len(hits) != 1:
        raise SystemExit(f"expected exactly one {cls}.{name}{proto}, got {hits}")
    _kind, _name, real_proto, code_off = hits[0]
    if not code_off:
        raise SystemExit(f"{cls}.{name} has no code item")
    return code_off


def _code_start(code_off: int) -> int:
    # code_item: registers_size u16, ins_size u16, outs_size u16, tries_size u16, debug_info_off u32, insns_size u32
    return code_off + 16


def patch_dex_blobs(blobs: dict[str, bytearray]) -> None:
    """Apply the five instruction patches in place and refresh DEX headers."""
    d1 = dex_patch.Dex(bytes(blobs["classes.dex"]))
    d2 = dex_patch.Dex(bytes(blobs["classes2.dex"]))

    # 1. X.0ZD.A00(Object)V: `if-eqz v0, +3` -> `if-eqz v0, +2` so both branches fall into return-void.
    start = _code_start(_find_one(d1, "LX/0ZD;", "A00", "(Ljava/lang/Object;)V"))
    unit0, unit1 = struct.unpack_from("<HH", blobs["classes.dex"], start)
    if (unit0 & 0xFF) != 0x38 or unit1 != 3:
        raise SystemExit(f"unexpected X.0ZD.A00 prologue {unit0:#x} {unit1:#x} (already patched?)")
    struct.pack_into("<H", blobs["classes.dex"], start + 2, 2)
    print("patched classes.dex LX/0ZD;.A00")

    # 2. X.0eD.A00(Handler)V: replace the single first code unit with return-void.
    start = _code_start(_find_one(d2, "LX/0eD;", "A00", "(Landroid/os/Handler;)V"))
    struct.pack_into("<H", blobs["classes2.dex"], start, 0x000E)
    print("patched classes2.dex LX/0eD;.A00")

    # 3. ShellService.onCreate: nop the 3-unit invoke-virtual at pc 0xb9 (setGlobalInputFilter).
    off = _find_one(d2, "Lcom/oculus/vrshell/ShellService;", "onCreate", "()V")
    at = _code_start(off) + 0xB9 * 2
    if blobs["classes2.dex"][at] != 0x6E:
        raise SystemExit(f"ShellService.onCreate pc 0xb9 is not invoke-virtual: {blobs['classes2.dex'][at]:#x}")
    blobs["classes2.dex"][at:at + 6] = b"\x00" * 6
    print("patched classes2.dex ShellService.onCreate")

    # 4. ShellService.onDestroy: nop the same invoke at pc 0xd3.
    off = _find_one(d2, "Lcom/oculus/vrshell/ShellService;", "onDestroy", "()V")
    at = _code_start(off) + 0xD3 * 2
    if blobs["classes2.dex"][at] != 0x6E:
        raise SystemExit(f"ShellService.onDestroy pc 0xd3 is not invoke-virtual: {blobs['classes2.dex'][at]:#x}")
    blobs["classes2.dex"][at:at + 6] = b"\x00" * 6
    print("patched classes2.dex ShellService.onDestroy")

    # 5. ShellService.AC8(InputEvent;I)V: at pc 5 replace invoke-virtual injectInputEvent (3 units)
    #    with `const/4 v0, 0` + 2 nops, then nop the following `move-result v0` at pc 8 so the
    #    method reports "input not injected" instead of dereferencing the null manager.
    off = _find_one(d2, "Lcom/oculus/vrshell/ShellService;", "AC8", "(Landroid/view/InputEvent;I)V")
    base = _code_start(off)
    at = base + 5 * 2
    if blobs["classes2.dex"][at] != 0x6E:
        raise SystemExit(f"ShellService.AC8 pc 5 is not invoke-virtual: {blobs['classes2.dex'][at]:#x}")
    blobs["classes2.dex"][at:at + 8] = b"\x12\x00" + b"\x00" * 6
    print("patched classes2.dex ShellService.AC8")

    dex_patch.fix_dex_header(blobs["classes.dex"])
    dex_patch.fix_dex_header(blobs["classes2.dex"])


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        raise SystemExit(__doc__)
    src, dst = pathlib.Path(argv[0]), pathlib.Path(argv[1])
    with zipfile.ZipFile(src) as archive:
        blobs = {name: bytearray(archive.read(name)) for name in archive.namelist() if name.endswith(".dex")}
        for required in ("classes.dex", "classes2.dex"):
            if required not in blobs:
                raise SystemExit(f"{src} is missing {required}")
    patch_dex_blobs(blobs)
    count = dex_patch.rewrite_apk(src, dst, {name: bytes(data) for name, data in blobs.items()})
    print(f"wrote {dst} ({dst.stat().st_size} bytes, {count} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
