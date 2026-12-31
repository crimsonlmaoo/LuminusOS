# Quest 2 driver and module inventory

Status: **offline source/image inventory only**. No headset, ADB, fastboot, USB, or Kugel work was performed.
Inventory inputs are represented by the stock vendor image and Meta Quest 2 kernel source.
No vendor image, extracted module, OTA, or kernel clone is included in this repository.

## Reproduce the inventory

From `$env:LUMINUSOS_ROOT`:

```powershell
python -u -X utf8 drivers\inventory_modules.py
```

The script reads ELF `.modinfo` directly and uses the existing read-only ext4 reader to scan
`vendor.img`. It writes metadata only:

- `drivers/inventory/stock-module-inventory.json`: names, sizes, SHA-256, vermagic, aliases,
  `.modinfo` and `modules.dep` dependencies, firmware references/candidates, source-path hints,
  and config comparisons.
- `drivers/vendor-modules.json`: destination and load-policy manifest for staging. It contains no
  `.ko` or firmware payloads.

Override the default workstation inputs with `--vendor-ko`, `--vendor-image`, `--kernel-tree`,
`--kona-defconfig`, `--hollywood-defconfig`, and `--hzos-config` when reproducing elsewhere.

## Verified module findings

The supplied module directory has **27 `.ko` files**. The stock vendor image has the same 27
filenames. Every vendor_ko file has the same byte size and SHA-256 as its vendor image counterpart;
there are no image-only or vendor_ko-only modules. Their combined file size is 12,326,400 bytes.
All 27 report this exact vermagic:

```text
4.19.325-cip132-st16-g023a62479ec4 SMP preempt mod_unload modversions aarch64
```

`vendor/lib/modules/modules.load` contains 27 entries. The supplied proc-module snapshot shows 17
modules loaded at that capture point; the JSON records the observed loaded set separately from the
staging set. Follow stock `modules.load`, `modules.dep`, and init policy rather than assuming every
staged module should be eagerly inserted by a new init script.

| Function | Modules / finding |
|---|---|
| Wi-Fi | `wlan.ko` is the QCA6390 WLAN module. It has no ELF dependency entry and is present in the sample loaded set. |
| Internal audio | `adsp_loader_dlkm`, `apr_dlkm`, `q6_dlkm`, `q6_notifier_dlkm`, `q6_pdr_dlkm`, `snd_event_dlkm`, `platform_dlkm`, `machine_dlkm`, `audio_ext_clk_up_dlkm`, `pinctrl_lpi_dlkm`, `stub_dlkm`, and `hdmi_dlkm`. `hdmi_dlkm` is external-display audio support, not the headset panel driver. |
| USB serial/audio | `cdc-acm.ko`, `usbserial.ko`, `snd-usb-audio.ko`, and `snd-usbmidi-lib.ko`. USB class audio is an accessory/PCVR path, not the internal speaker path. |
| Optional USB Ethernet | `usbnet`, `mii`, `cdc_ether`, `cdc_ncm`, `cdc_subset`, `rndis_host`, `r8152`, and `rtl8150`. |
| Power state / monitoring | `powerstate_mgr.ko` and `llcc_perfmon.ko`. `powerstate_mgr.ko` is loaded in the supplied sample; confirm its userspace contract during later bring-up. |

The `depends` field in the inventory is the union of ELF `.modinfo` dependencies and the stock
`modules.dep` edges. Representative dependency groups:

- USB Ethernet: `cdc_ether`, `cdc_ncm`, and `cdc_subset` depend on `usbnet`/`mii`; `rndis_host`
  also depends on `cdc_ether`; `r8152` depends on `mii`.
- Audio: `machine_dlkm`, `platform_dlkm`, `q6_dlkm`, and `audio_ext_clk_up_dlkm` pull in the APR,
  Q6-notifier/PDR, and sound-event modules recorded in `modules.dep`. `adsp_loader_dlkm` depends on
  the APR/audio notifier group. `snd-usb-audio` depends on `snd-usbmidi-lib`.
- `wlan.ko` and `powerstate_mgr.ko` declare no module dependency in the captured metadata.

Full aliases and exact dependency lists are kept in the JSON so later module-loader work can use
the stock values.

## Firmware and built-in hardware drivers

No module in the image declares a `.modinfo firmware=` value. The image scan did find 17 files
under `firmware/`, including `CAMERA_ICP.elf`, `CM710X.bin`, `a650_gmu.bin`, `a650_sqe.fw`,
`a650_zap.elf`, QCA6390 `bdwlan.elf`, WLAN `WCNSS_qcom_cfg.ini` and `wlan_mac.bin`, and five
`blu_*.efm8` blobs. WLAN module strings match the last two WLAN files. These are path/string
observations, not proof that each blob is requested at runtime; camera, audio DSP, Bluetooth and
GPU firmware loads may be performed by other kernel drivers or userspace. All 17 paths and the
ELF string matches are recorded in the inventory. Firmware payloads remain outside this repository.

Several hardware-critical paths are **built into the kernel**, so their absence from the `.ko`
list is expected:

| Area | Stock config evidence | Finding |
|---|---|---|
| Boot/storage/security | `DM_VERITY`, `DM_SNAPSHOT`, `DM_USER`, `DM_DEFAULT_KEY`, SELinux | Boot and root-device dependencies are built in; no vendor module provides first-stage storage or verity. |
| Display/GPU | `QCOM_KGSL=y`; `DRM_MSM` is explicitly off in the Kona config | Keep the Meta display/GPU path from the stock configs. No headset-panel module is in the vendor module set. |
| Touch/input | No touch-specific module or firmware reference found | Quest tracking/controller input is a sensor/tracking path, not a touchscreen driver. |
| USB/charging | DWC3, gadget/configfs, Type-C, USB-PD, QPNP USB-PD PHY and Meta USB VDM options are built in | `cdc-acm`, USB serial and USB Ethernet modules are optional functions around the built-in controller. |
| Wi-Fi/Bluetooth | `QCA_CLD_WLAN=m`, `CNSS_QCA6390=y`, `BT_SLIM_QCA6390=y` | Keep WLAN modular and QCA6390 CNSS/BT built in. No separate Bluetooth `.ko` was found. |
| Camera | `SPECTRA_CAMERA=y`, `NUM_ATTACHED_CAMERAS=4`; `drivers/media/platform/msm/` | Spectra/camera kernel support is built in; no camera `.ko` was found. |
| Tracking/sensors | `SYNCBOSS_SPI`, `SYNCBOSS_NSYNC`, `SYNCBOSS_POWERSTATE`, `SYNCBOSS_TIMESYNC`, `VIRTUAL_SENSOR` are enabled | SyncBoss and virtual-sensor code are built in; there is no `syncboss.ko`. Meta tracking HALs/services remain userspace dependencies. |
| Charging | `CHARGING_THERMAL_CONTROLLER`, `META_USBVDM`, `META_USBVDM_QTIPD`, `OCULUS_EXTERNAL_BATTERY`, `OCULUS_CHARGING_DOCK` | Hollywood charging and dock paths are built in by the Hollywood defconfig. |

## Kernel config recommendation

Meta's `README.meta.md` builds the kernel from both `vendor/oculus_kona_defconfig` and
`vendor/oculus_hollywood_defconfig`. The proposed focused overlay is
[`hzos-drivers.config`](../drivers/hzos-drivers.config). It pins the vendor module choices,
Hollywood camera/tracking/charging/BT options, and important built-in boot/display/USB dependencies.
`cdc_subset.ko` maps to `CONFIG_USB_NET_CDC_SUBSET_ENABLE=m` in the source Kbuild, which is not
spelled out in the stock Kona defconfig text but is present in the shipped module set.

At inventory time `kernel/configs/hzos.config` set `CONFIG_LOCALVERSION="-hzos"`, which would
produce a different vermagic from the 27 stock modules. Follow-up kernel build showed that the
source tree already appends `-cip132-st16` via its `localversion-*` files, that
`CONFIG_LOCALVERSION="-g023a62479ec4"` with `LOCALVERSION_AUTO` off produces the exact stock
release `4.19.325-cip132-st16-g023a62479ec4`, and that with `MODVERSIONS` the module loader
compares symbol CRCs/flags rather than blocking on a different suffix alone. Both
`kernel/configs/hzos.config` and `drivers/hzos-drivers.config` now pin the corrected
`-g023a62479ec4` value, and all 27 built modules match the stock symbols and vermagic. If the kernel release cannot be made exact,
do not stage the stock modules; rebuild the matching modules from the exact source instead.

The textual defconfig comparison in the JSON is not a resolved Kconfig result: values omitted from
a defconfig may be defaults, and the two files are merged. The authoritative config check is the
final `.config` after `merge_config.sh` and `olddefconfig`. The HZOS fragment also adds BBR and FQ
scheduler options; review those separately for KMI impact before using prebuilt vendor modules.
The broad `check_config.py symbols` tree walk did not finish in a practical time on this Windows
source path. The new `USB_NET_CDC_SUBSET_ENABLE` symbol was checked directly in the Meta tree's
`drivers/net/usb/Kconfig`/Makefile; the remaining fragment symbols are present in the stock
defconfigs. Rerun the full symbol and resolved-config checks from the kernel build environment.

## Compatibility risks and kernel-workstream steps

1. **Vermagic and module CRCs.** The 27 stock `.ko` files all have the exact release string above
   and were built with `modversions`. Matching the release string is necessary, not sufficient:
   build from the pinned Meta commit `dba8278b20c9b22d8e90db5ce03825fb6238e4d2`, preserve the
   Kona/Hollywood defconfig baseline, then compare the built `Module.symvers` exported CRCs against
   `vendor_ko/crcs.json`. Run the kernel workstream's KMI check after the final fragment is merged.
2. **Signatures.** The stock Kona defconfig has `CONFIG_MODULE_SIG` unset. Kernel module signature
   enforcement is therefore not the stock blocker; vermagic and symbol CRC compatibility are.
   Do not infer that AVB/SELinux/fs-verity checks are disabled by this setting.
3. **Vendor source.** `techpack/audio`, `drivers/staging/qcacld-3.0`, and Meta's Oculus staging
   drivers are vendor-specific interfaces. Their source paths are listed as hints in the inventory;
   some mappings are inferred from Kbuild/module naming and should be checked against the exact
   pinned source build before rebuilding individual modules.
4. **Firmware.** A module's missing `.modinfo firmware=` tag does not prove it has no firmware
   dependency. Preserve the stock vendor firmware image and init/permissions while identifying
   runtime `request_firmware()` paths.
5. **Module load policy.** Keep the stock module files, `modules.dep`, `modules.load`, and vendor
   init policy together. Do not replace the dependency resolver with a hand-written `insmod` list.

Recommended kernel handoff steps:

1. Merge `drivers/hzos-drivers.config` last and verify every requested symbol survives Kconfig.
2. Confirm the built release is `4.19.325-cip132-st16-g023a62479ec4` and compare all module
   vermagics before considering stock module staging.
3. Compare module CRCs with the supplied `crcs.json`; run `kernel/scripts/check_config.py kmi` on
   the final config changes. Keep any unresolved CRC/KMI mismatch as a blocker for stock modules.
4. Package only metadata-approved module paths into ignored local vendor staging. Never add `.ko`,
   firmware, OTA or extracted vendor payloads to git.

## Later device validation checklist

This checklist is for a separately approved device phase. It was not run here.

- Confirm boot, root mounts, verified/unencrypted DSU expectations, and SELinux state.
- Confirm the module release and `modversions` match before checking the module load log and
  `/proc/modules`; resolve any missing dependency or symbol CRC error.
- Check QCA6390 Wi-Fi and Bluetooth initialization, interface enumeration, firmware load and
  reconnect/resume behavior.
- Check internal audio playback/capture, microphone routing, Q6/ADSP restart recovery and USB audio.
- Check panel refresh/display modes and KGSL stability; verify no assumption that `hdmi_dlkm` drives
  the headset panel.
- Check all camera streams and calibration consumers, sensor HAL enumeration, SyncBoss time sync,
  tracking service startup/recovery, and power-state transitions.
- Check USB gadget modes, accessory serial, USB Ethernet adapters, charging/USB-PD negotiation,
  thermal limits, dock/external-battery paths and suspend/resume.
- Capture logs and exact build/config/module hashes for every pass or regression.
