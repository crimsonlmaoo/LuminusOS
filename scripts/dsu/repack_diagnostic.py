#!/usr/bin/env python3
"""Replace the init ramdisk in an existing temporary diagnostic boot image."""
import argparse, gzip, hashlib, pathlib, re, struct, subprocess

def align(n, page=4096):
    return (n + page - 1) // page * page

def layout(b):
    u=lambda p: struct.unpack_from("<I", b, p)[0]
    k,r,s,rec,dt=(u(p) for p in (8,16,24,1632,1648))
    assert b[:8]==b"ANDROID!" and u(36)==4096 and u(40)==2
    ko=4096; ro=ko+align(k); so=ro+align(r); reco=so+align(s); dto=reco+align(rec)
    return k,r,s,rec,dt,ko,ro,so,reco,dto,dto+align(dt)

def boot_id(b):
    k,r,s,rec,dt,ko,ro,so,reco,dto,_=layout(b)
    h=hashlib.sha1()
    for off,n in ((ko,k),(ro,r),(so,s),(reco,rec),(dto,dt)):
        h.update(b[off:off+n]); h.update(struct.pack("<I",n))
    return h.digest()

def unpack_entries(raw):
    out=[]; p=0
    while raw[p:p+6]==b"070701":
        field=lambda i:int(raw[p+6+8*i:p+14+8*i],16)
        mode,size,namesize,major,minor=(field(i) for i in (1,6,11,9,10))
        name=raw[p+110:p+110+namesize-1].decode(); start=align(p+110+namesize,4)
        if name=="TRAILER!!!": break
        out.append((name,mode,raw[start:start+size],major,minor)); p=align(start+size,4)
    return out

def pack_entries(entries):
    out=bytearray()
    for ino,(name,mode,data,major,minor) in enumerate(entries+[("TRAILER!!!",0,b"",0,0)],1):
        name=name.encode()+b"\0"; fields=(ino,mode,0,0,1,0,len(data),0,0,major,minor,len(name),0)
        out.extend(b"070701"+b"".join(f"{x:08x}".encode() for x in fields)); out.extend(name)
        out.extend(b"\0"*(-len(out)%4)); out.extend(data); out.extend(b"\0"*(-len(out)%4))
    out.extend(b"\0"*(-len(out)%512)); return bytes(out)

def compile_init(clang, source, output):
    subprocess.run([str(clang),"--target=aarch64-linux-android28","-static","-O2","-o",str(output),str(source)],check=True)
    b=bytearray(output.read_bytes()); phoff=struct.unpack_from("<Q",b,32)[0]; entsize,count=struct.unpack_from("<HH",b,54)
    for i in range(count):
        p=phoff+i*entsize
        if struct.unpack_from("<I",b,p)[0]==7: struct.pack_into("<Q",b,p+48,64)
    output.write_bytes(b)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--template",type=pathlib.Path,required=True); ap.add_argument("--clang",type=pathlib.Path,required=True); ap.add_argument("--source",type=pathlib.Path,required=True); ap.add_argument("--vendor-cil",type=pathlib.Path); ap.add_argument("--system-ext-cil",type=pathlib.Path); ap.add_argument("--patched-init-rc",type=pathlib.Path); ap.add_argument("--remove-claude-display",action="store_true"); ap.add_argument("--out",type=pathlib.Path,required=True); a=ap.parse_args()
    template=a.template.read_bytes(); k,r,s,rec,dt,ko,ro,so,reco,dto,end=layout(template)
    vendor=None
    system_ext=None
    patched_init_rc=a.patched_init_rc.read_bytes() if a.patched_init_rc else None
    if patched_init_rc is not None and b"reboot_on_failure reboot,boringssl-self-check-failed" in patched_init_rc:
        raise ValueError("patched init.rc still contains BoringSSL reboot actions")
    if a.vendor_cil:
        vendor=a.vendor_cil.read_bytes()
        assert hashlib.sha256(vendor).hexdigest()=="9f433d5913879b56c0904d0daecce36d7ff825c1ad5859453c7f3203b3ee5017"
        vendor,n=re.subn(rb"\bsysfs_devfreq\b",b"sysfs_devfreq_dir",vendor); assert n==30
        if a.system_ext_cil:
            system_ext=a.system_ext_cil.read_bytes()
            assert hashlib.sha256(system_ext).hexdigest()=="9ee254422f6262f9051c768314a313a2ba1232e31a9f86d561309072ad358fa9"
            gsi_types=set(re.findall(rb"\(type ([A-Za-z0-9_]+)\)",pathlib.Path("artifacts/gsi-selinux/selinux/plat_sepolicy.cil").read_bytes()+system_ext))
            def generic_sysfs(m):
                return m.group(1)+(m.group(2) if m.group(2) in gsi_types else b"sysfs")
            vendor,n=re.subn(rb"(?m)(\(genfscon sysfs [^\n]*?object_r )([A-Za-z0-9_]+)(?= \(\(s0\) \(s0\)\)\))",generic_sysfs,vendor)
            assert n>=60, f"expected broad sysfs compatibility mapping, found {n} contexts"
        else:
            vendor,n=re.subn(rb"(?<=object_r )sysfs_device_model(?= \(\(s0\) \(s0\)\))",b"sysfs",vendor); assert n==1
    raw=gzip.decompress(template[ro:ro+r]); entries=unpack_entries(raw)
    init=a.out.with_suffix(".init.tmp"); compile_init(a.clang,a.source,init)
    found=False; updated=[]
    for name,mode,data,major,minor in entries:
        if a.remove_claude_display and name=="bin/claude-display":
            continue
        if name=="init": data=init.read_bytes(); found=True
        if name=="claude-vendor-sepolicy.cil" and vendor is not None: data=vendor
        if name=="claude-gsi-system_ext.cil" and system_ext is not None: data=system_ext
        updated.append((name,mode,data,major,minor))
    if system_ext is not None and not any(e[0]=="claude-gsi-system_ext.cil" for e in updated):
        updated.append(("claude-gsi-system_ext.cil",0o100644,system_ext,0,0))
    if patched_init_rc is not None:
        updated.append(("claude-gsi-init.rc",0o100644,patched_init_rc,0,0))
    init.unlink(); assert found, "template ramdisk has no init"
    ram=gzip.compress(pack_entries(updated),compresslevel=9,mtime=0)
    image=bytearray(template[:ro]); struct.pack_into("<I",image,16,len(ram)); image.extend(ram); image.extend(b"\0"*(-len(image)%4096)); image.extend(template[dto:end])
    newend=len(image); image[576:608]=b"\0"*32; image[576:596]=boot_id(image)
    vb=bytearray(template[end:end+896]); assert vb[:4]==b"AVB0" and struct.unpack_from(">I",vb,28)[0]==0
    auth=struct.unpack_from(">Q",vb,12)[0]; desc=struct.unpack_from(">Q",vb,96)[0]; p=256+auth+desc
    assert struct.unpack_from(">Q",vb,p)[0]==2
    nlen,slen,dlen=struct.unpack_from(">III",vb,p+56); assert dlen==32 and vb[p+132:p+132+nlen]==b"boot"
    saltpos=p+132+nlen; salt=vb[saltpos:saltpos+slen]; struct.pack_into(">Q",vb,p+16,newend); vb[saltpos+slen:saltpos+slen+dlen]=hashlib.sha256(salt+image).digest()
    image.extend(vb); assert len(image)<len(template)-64; image.extend(b"\0"*(len(template)-len(image)-64))
    footer=bytearray(template[-64:]); assert footer[:4]==b"AVBf"; struct.pack_into(">QQQ",footer,12,newend,newend,len(vb)); image.extend(footer)
    assert len(image)==len(template) and boot_id(image)==image[576:596]
    a.out.parent.mkdir(parents=True,exist_ok=True); a.out.write_bytes(image); print(hashlib.sha256(image).hexdigest())

if __name__=="__main__": main()

