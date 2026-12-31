# Device tree for Meta Quest 2 (hollywood)

**Status: base scaffold. Never built or booted.** The makefiles, XML files and overlays have only
been checked offline. Building is described in [docs/ANDROID_BUILD.md](../../../docs/ANDROID_BUILD.md).

| | Value | Source |
|---|---|---|
| SoC | Qualcomm SM8250 (`kona`, sold as Snapdragon XR2) | kernel tree |
| Architecture | arm64, with 32-bit apps | legacy GSI boot |
| Display | 3664x1920, both eyes on one panel, up to 120 Hz | kernel tree |
| Wi-Fi, Bluetooth | QCA6390 | kernel tree |
| Kernel | 4.19.325, raw `Image` | stock `boot_a` |
| Boot image | header v2, 4096 byte pages, 80 MiB, DTB included | stock `boot_a` |
| Partitions | A/B, `system`, `system_ext`, `product`, `vendor`, `odm` in super, all ext4 | stock ramdisk |
| Data | f2fs, FBE `ice:aes-256-cts:v1` with metadata encryption | stock ramdisk |
| Stock build | `52371960014100150`, Android 14 | stock ramdisk |

**The SoC is not SM8150.** Older documents in this repository say so, but SM8150 is `msmnile`. Meta's
kernel builds `hollywood` from `oculus_kona_defconfig` with `qcom,kona` device trees.

## Products

| Product | Board | Result | Use |
|---|---|---|---|
| `hzos_hollywood_dsu` | `generic_arm64` | One GSI-shaped `system.img` with product and system_ext inside | Bring-up: one-shot DSU on the stock vendor and odm |
| `hzos_hollywood` | `hollywood` | All images, including boot and vbmeta | Target architecture, not installable yet |
| `lineage_hollywood` | `hollywood` | Same, without any HZOS component | Baseline for bisecting |

`hzos_*` products set `LINEAGE_BUILD` by themselves. `lunch` only does that for `lineage_*`, and without
it the build silently skips the Lineage kernel and Soong configuration.

## Layout

| File | Content |
|---|---|
| `device.mk`, `BoardConfig.mk` | The device itself |
| `stock_vendor_compat.mk` | What AOSP needs to boot on the stock vendor image |
| `hzos.mk` | HZOS components, shared by both `hzos_*` products |
| `rootdir/` | fstab, init and ueventd files |
| `sepolicy/private/` | system_ext policy for HorizonCompat |
| `sepolicy/vendor/` | Vendor policy, only for `HZOS_VENDOR_MODE=blobs` |
| `rro_overlays/` | Framework and SettingsProvider defaults for a headset |
| `vendorsetup.sh` | Adds `hzos_check`, which reports what is missing in the tree |

## Build options

Set these in the environment before `lunch`.

| Variable | Default | Effect |
|---|---|---|
| `HZOS_VENDOR_MODE` | `prebuilt` | `prebuilt` packages the unmodified stock `vendor.img` and `odm.img`. `blobs` assembles them from single files, which is experimental and known to be incomplete. |
| `HZOS_WITH_META_FRAMEWORK_BLOBS` | off | `true` adds the extracted system_ext blobs, such as `mrsystemservice`. |
| `HZOS_PREBUILT_KERNEL_DIR` | unset | Use a kernel built by the `kernel/` workstream. |
| `HZOS_SELINUX_PERMISSIVE` | `true` | `false` boots enforcing. Always enforcing on `user` builds. |
| `HZOS_LCD_DENSITY` | unset | Override the stock `ro.sf.lcd_density`. |
| `HZOS_SUPER_PARTITION_SIZE`, `HZOS_DYNAMIC_GROUP_SIZE` | unset | Generate super metadata. |

## Replaced legacy workarounds

`stock_vendor_compat.mk` moves these from runtime bind mounts to the build. Keep the boot shim options
that do the same until the new way has booted.

| Legacy bind mount | Now |
|---|---|
| `ro.zygote=zygote64_32` in `/odm/etc/build.prop` | Product property. init loads product after odm. |
| Strip `surfaceflinger` from `init.kona.rc` | system_ext init file that overrides it back |
| Wi-Fi feature in `android.hardware.bluetooth.xml` | `android.hardware.wifi.xml` in product |
| Remove `android.software.device_lock` from the APEX | `<unavailable-feature>` in system_ext |

Not replaced: the SELinux CIL changes for Linux 4.19, the APEX and linkerconfig helpers, the
unencrypted `/data` for DSU, and the USB gadget script. These still belong to the boot shim.

## Integration points

`hzos.mk` picks up a component once its `Android.bp` exists below `hzos/` in the build tree.

- **HorizonCompat:** wired up. The daemons, init file and alias config are installed to system_ext.
- **Identity:** `hzos-identity-auth` is a library that apps link statically, nothing is installed.
- **HZOS Shell:** placeholder. `ui/hzos-shell/` needs this `Android.bp`:

  ```
  android_app {
      name: "HzosShell",
      srcs: ["src/**/*.java"],
      resource_dirs: ["res"],
      sdk_version: "current",
      min_sdk_version: "29",
      system_ext_specific: true,
      certificate: "platform",
  }
  ```

  Trebuchet stays installed because it also provides Recents, so the user is asked to choose a home app
  until HZOS Shell is made the default.

## Open questions

Search for `UNVERIFIED` and `TODO` in this directory. The important ones:

- `PRODUCT_SHIPPING_API_LEVEL` (29) and VNDK version (34). `extract-files.py` prints the stock values.
- Size of super and dtbo. The dtbo size is measured by `extract-files.py`. Whether the device uses
  Virtual A/B is unknown as well.
- Rollback index locations of `vbmeta_system` and `vbmeta_vendor`.
- The `vendor.oculus.*` HALs are not in any framework compatibility matrix, so the VINTF check may fail
  when the stock vendor image is staged.
- Policy for HorizonCompat to reach the stock services.

There is no recovery: the stock boot ramdisk has none, and HZOS must never write a boot or recovery
partition. OTA packages are disabled for the same reason. LineageOS still includes its Updater app;
do not use it.
