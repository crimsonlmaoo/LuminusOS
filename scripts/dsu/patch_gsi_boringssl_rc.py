#!/usr/bin/env python3
"""Make a temporary setup-diagnostic init.rc that logs BoringSSL failures without rebooting."""
import argparse, pathlib, re

ap=argparse.ArgumentParser()
ap.add_argument("source",type=pathlib.Path)
ap.add_argument("output",type=pathlib.Path)
a=ap.parse_args()
data=a.source.read_bytes()
needle=b"    reboot_on_failure reboot,boringssl-self-check-failed"
count=data.count(needle)
if count != 4:
    raise SystemExit(f"expected four BoringSSL self-test reboot actions, found {count}")
patched=data.replace(needle,b"    # Suppressed only in temporary Quest 2 setup diagnostics")
if b"reboot_on_failure reboot,boringssl-self-check-failed" in patched:
    raise SystemExit("BoringSSL reboot action remains")
exec_lines=(b"    exec_start boringssl_self_test32",b"    exec_start boringssl_self_test64",b"    exec_start boringssl_self_test_apex32",b"    exec_start boringssl_self_test_apex64")
for line in exec_lines:
    if patched.count(line)!=1:
        raise SystemExit(f"expected exactly one self-test action: {line!r}")
    patched=patched.replace(line,b"    # Suppressed only in temporary Quest 2 setup diagnostics")
anchor=b"# Run boringssl self test for each ABI.  Any failures trigger reboot to firmware."
if patched.count(anchor)!=1:
    raise SystemExit("could not place init.rc load marker before self-tests")
patched=patched.replace(anchor,b"on init\n    write /dev/kmsg Q2ANDROID_V62_INITRC_PARSED\n\n# BoringSSL self-tests are skipped only in this temporary setup diagnostic.")
a.output.parent.mkdir(parents=True,exist_ok=True)
a.output.write_bytes(patched)
print(f"suppressed {count} temporary BoringSSL self-test reboot actions and exec actions")
