# HZOS device tools (parent-run only)

These scripts are for the one authorized operator session; never run `adb`, `fastboot` or Kugel
from subagents or two processes at once. All device work uses **temporary `fastboot boot`** and
**one-shot DSU** only. Never flash `boot_a`, `boot_b`, `super`, `misc` or any other partition.

## `install_gsi.py`

Installs a raw ext4 GSI/HZOS system image through the stock DSU tool and optionally boots it
temporarily:

```powershell
# Headset must already be on clean stock Meta (bc=1, oculus/ fingerprint, slot _a).
python -u -X utf8 tools\device\install_gsi.py --image artifacts\gsi\hzos-gsi-test.img

# Install/enable one-shot DSU only:
python -u -X utf8 tools\device\install_gsi.py --image artifacts\gsi\hzos-gsi-test.img --no-boot
```

What it does:

1. Validates the image is raw ext4 (not sparse) and prints its size/SHA-256.
2. On stock, starts Kugel root (TCP 4444 via `adb forward`), pushes the image to
   `/data/local/tmp/hzos-gsi-system.img`, runs
   `gsi_tool install --no-reboot --gsi-size <size> --userdata-size 4294967296`, then
   `gsi_tool enable -s` for one-shot boot.
3. Reboots to the bootloader, runs `fastboot boot <diagnostic boot image>` (default
   `the diagnostic boot image selected with LUMINUS_DIAGNOSTIC_BOOT_IMAGE`) and waits for the GSI to reach
   `sys.boot_completed=1` with a non-`oculus/` fingerprint.

If the headset is currently running a GSI, reboot it once (`adb reboot`) so one-shot DSU returns
to stock Meta, then re-run. Rebooting from the temporary GSI always returns to stock Meta.
