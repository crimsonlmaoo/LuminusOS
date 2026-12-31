"""Build wrapper init + helpers and pack a temporary fastboot boot image.

Usage:
    python scripts/build_boot_image.py <out.img> --template <diagnostic-boot.img> --clang <ndk-clang>

The template can also come from LUMINUS_BOOT_TEMPLATE and clang from ANDROID_NDK_CLANG.
The Android NDK clang must be in its normal toolchains/llvm/prebuilt/<host>/bin directory.
"""
import argparse
import gzip
import hashlib
import os
import pathlib
import struct
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts' / 'dsu'))
import repack_diagnostic as rd  # noqa: E402
from build_metalogshim import BuildError as MetalogshimBuildError  # noqa: E402
from build_metalogshim import build_metalogshim  # noqa: E402


def patch_tls_align(data: bytes) -> bytes:
    b = bytearray(data)
    phoff = struct.unpack_from('<Q', b, 32)[0]
    phentsize, phnum = struct.unpack_from('<HH', b, 54)
    for i in range(phnum):
        p = phoff + i * phentsize
        if struct.unpack_from('<I', b, p)[0] == 7:
            struct.pack_into('<Q', b, p + 48, 64)
    return bytes(b)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('out', type=pathlib.Path, help='output temporary boot image path')
    parser.add_argument('--template', type=pathlib.Path, default=None,
                        help='read-only diagnostic boot template (or set LUMINUS_BOOT_TEMPLATE)')
    parser.add_argument('--clang', type=pathlib.Path, default=None,
                        help='Android NDK clang executable (or set ANDROID_NDK_CLANG)')
    args = parser.parse_args(argv)

    template_path = args.template
    if template_path is None:
        value = os.environ.get('LUMINUS_BOOT_TEMPLATE')
        template_path = pathlib.Path(value) if value else None
    clang = args.clang
    if clang is None:
        value = os.environ.get('ANDROID_NDK_CLANG')
        clang = pathlib.Path(value) if value else None
    if template_path is None:
        parser.error('pass --template or set LUMINUS_BOOT_TEMPLATE to a diagnostic boot image')
    if not template_path.is_file():
        parser.error(f'boot template not found: {template_path}')
    if clang is None:
        parser.error('pass --clang or set ANDROID_NDK_CLANG to the Android NDK clang executable')
    if not clang.is_file():
        parser.error(f'Android NDK clang not found: {clang}')

    vdir = ROOT / 'src' / 'wrapper'
    tmp_dir = ROOT / 'build_tmp'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    # Compile wrapper init with SENSORS_HAL_FIX_MODE=2 (zero-sensor HAL for first boot)
    init_raw = tmp_dir / 'init.raw'
    subprocess.run([str(clang), '--target=aarch64-linux-android28', '-static', '-O2', '-DSENSORS_HAL_FIX_MODE=2',
                    '-o', str(init_raw), str(vdir / 'claude-overlay-init.c')], check=True)
    init_bytes = patch_tls_align(init_raw.read_bytes())
    apex_c = ROOT / 'src' / 'apex-helper' / 'apex_setup.c'
    apex_raw = tmp_dir / 'apex.raw'
    subprocess.run([str(clang), '--target=aarch64-linux-android28', '-static', '-O2',
                    '-o', str(apex_raw), str(apex_c)], check=True)
    apex_bytes = patch_tls_align(apex_raw.read_bytes())

    apexd_rc = (ROOT / 'src' / 'assets' / 'claude-apexd.rc').read_text(encoding='utf-8')
    usb_sh = (ROOT / 'src' / 'assets' / 'claude-usb-up.sh').read_text(encoding='utf-8')
    try:
        metalog_path = build_metalogshim(clang, tmp_dir / 'libmetalogshim.so')
    except MetalogshimBuildError as exc:
        parser.error(str(exc))
    metalog_so = metalog_path.read_bytes()

    template = template_path.read_bytes()
    k, r_sz, s, rec, dt, ko, ro, so, reco, dto, end = rd.layout(template)
    raw = gzip.decompress(template[ro:ro + r_sz])
    entries = rd.unpack_entries(raw)
    updated = [(n, m, (init_bytes if n == 'init' else d), maj, mino) for (n, m, d, maj, mino) in entries]
    updated += [
        ('claude-apex-setup.elf', 0o100755, apex_bytes, 0, 0),
        ('claude-apexd-v114.rc', 0o100644, apexd_rc.encode(), 0, 0),
        ('claude-usb-up.sh', 0o100755, usb_sh.encode(), 0, 0),
        ('claude-libmetalogshim.so', 0o100755, metalog_so, 0, 0),
    ]
    ram = gzip.compress(rd.pack_entries(updated), compresslevel=9, mtime=0)
    image = bytearray(template[:ro])
    struct.pack_into('<I', image, 16, len(ram))
    image.extend(ram)
    image.extend(b'\0' * (-len(image) % 4096))
    image.extend(template[dto:end])
    newend = len(image)
    old_cmd = image[64:1152].split(b'\0')[0].decode()
    new_cmd = old_cmd if 'enforcing=' in old_cmd else old_cmd + ' enforcing=0 androidboot.selinux=permissive'
    if 'audit=0' not in new_cmd:
        new_cmd = new_cmd + ' audit=0'
    image[64:1152] = new_cmd.encode() + b'\0' * (1088 - len(new_cmd))
    image[576:608] = b'\0' * 32
    image[576:596] = rd.boot_id(image)
    vb = bytearray(template[end:end + 896])
    if vb[:4] == b'AVB0':
        auth = struct.unpack_from('>Q', vb, 12)[0]
        desc = struct.unpack_from('>Q', vb, 96)[0]
        p = 256 + auth + desc
        if struct.unpack_from('>Q', vb, p)[0] == 2:
            nlen, slen, dlen = struct.unpack_from('>III', vb, p + 56)
            saltpos = p + 132 + nlen
            salt = vb[saltpos:saltpos + slen]
            struct.pack_into('>Q', vb, p + 16, newend)
            vb[saltpos + slen:saltpos + slen + dlen] = hashlib.sha256(salt + image).digest()
            image.extend(vb)
            image.extend(b'\0' * (len(template) - len(image) - 64))
            footer = bytearray(template[-64:])
            struct.pack_into('>QQQ', footer, 12, newend, newend, len(vb))
            image.extend(footer)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(image)
    print('Wrote boot image:', args.out, len(image), 'bytes')


if __name__ == '__main__':
    raise SystemExit(main())
