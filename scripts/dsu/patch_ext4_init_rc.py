#!/usr/bin/env python3
"""Patch an ext4 GSI image's init.rc through WSL debugfs, preserving its source."""
import argparse, hashlib, os, pathlib, re, shutil, subprocess, tempfile

ap=argparse.ArgumentParser()
ap.add_argument("--image",type=pathlib.Path,required=True)
ap.add_argument("--init-rc",type=pathlib.Path,required=True)
ap.add_argument("--output",type=pathlib.Path,required=True)
a=ap.parse_args()
for p in (a.image,a.init_rc):
    if not p.is_file(): raise SystemExit(f"missing input: {p}")
if a.output.resolve()==a.image.resolve(): raise SystemExit("output must preserve the original image")
fd,name=tempfile.mkstemp(prefix="quest2android-gsi-",suffix=".img"); os.close(fd)
scratch=pathlib.Path(name)
verified=scratch.with_suffix(".rc")
def debugfs(command):
    subprocess.run(["/usr/sbin/debugfs","-w","-R",command,str(scratch)],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
try:
    shutil.copyfile(a.image,scratch)
    debugfs("rm /system/etc/init/hw/init.rc")
    debugfs(f"write {a.init_rc} /system/etc/init/hw/init.rc")
    debugfs("set_inode_field /system/etc/init/hw/init.rc mode 0100644")
    debugfs("set_inode_field /system/etc/init/hw/init.rc uid 0")
    debugfs("set_inode_field /system/etc/init/hw/init.rc gid 2000")
    debugfs("ea_set /system/etc/init/hw/init.rc security.selinux u:object_r:system_file:s0")
    subprocess.run(["/usr/sbin/debugfs","-R",f"dump /system/etc/init/hw/init.rc {verified}",str(scratch)],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    if verified.read_bytes()!=a.init_rc.read_bytes(): raise SystemExit("ext4 verification failed: init.rc differs")
    stat=subprocess.run(["/usr/sbin/debugfs","-R","stat /system/etc/init/hw/init.rc",str(scratch)],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True).stdout
    if not re.search(r"Mode:\s+0644",stat) or not re.search(r"User:\s+0\s+Group:\s+2000",stat) or 'security.selinux' not in stat or 'u:object_r:system_file:s0' not in stat:
        raise SystemExit("ext4 verification failed: init.rc metadata was not preserved")
    a.output.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(scratch,a.output)
    digest=hashlib.sha256()
    with a.output.open("rb") as f:
        for chunk in iter(lambda:f.read(8*1024*1024),b""): digest.update(chunk)
    print(f"patched {a.output} size={a.output.stat().st_size} sha256={digest.hexdigest()}")
finally:
    scratch.unlink(missing_ok=True); verified.unlink(missing_ok=True)
