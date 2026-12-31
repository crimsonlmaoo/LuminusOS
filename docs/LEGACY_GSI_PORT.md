# LineageOSPort — Quest 2 LineageOS 21 GSI Boot Port

> **HZOS correction:** Quest 2 `hollywood` is **SM8250 `kona` (Snapdragon XR2)**, not SM8250 `kona`
> (`msmnile`). The upstream text below originally said SM8250 `kona`; the SoC references here have been
> corrected, with everything else preserved from the upstream README.

Private work-in-progress port that boots a **LineageOS 21 (Android 14, SDK 34)** GSI on **Meta Quest 2 (`hollywood`, SM8250 `kona`, stock 4.19 kernel)** via **DSU + temporary `fastboot boot` diagnostic ramdisk**, reaching **`sys.boot_completed=1` on the GSI** and a **readable LineageSetupWizard setup screen**.

![Welcome to LineageOS setup screen on Quest 2 GSI](evidence/gsi-setup-v130-screenshot.png)

Verified milestone (trial `v130`):
- `sys.boot_completed=1` with GSI fingerprint `google/lineage_arm64_bvN/tdgsi_arm64_ab:14/UQ1A.240205.004/...` (non-oculus fingerprint, normal `device` ADB, not stock fallback and not recovery).
- `mCurrentFocus` on `org.lineageos.setupwizard/org.lineageos.setupwizard.WelcomeActivity` with crisp rendered "Welcome to LineageOS" setup UI (`Start` button, accessibility settings, etc.).
- Display sleep requested afterwards (`input keyevent 223`) and device interaction stopped.

## Safety invariants (must never be broken)

- **Never flash `boot_b`.** Slot `a` remains the active slot (`current-slot: a`).
- **Never flash GSI or test boot images to permanent partitions.** GSI is only booted via **DSU**; diagnostic boot images are only booted temporarily via **`fastboot boot`**.
- Meta's `super` logical system partitions (`system_a`, `system_ext_a`, `product_a`, `vendor_a`, `odm_a`) stay untouched. `boot_a` holds original stock Meta boot (or original stock backup image restored for clean stock recovery).
- Never relock the bootloader. Never write RPMB. Meta stock software remains recoverable (`fastboot` to bootloader and normal stock boot once DSU is disabled).

## Architecture

1. **Ramdisk PID 1 wrapper** (`src/wrapper/claude-overlay-init.c`):
   - Opens raw block logger device (`sdd`, major 8 minor 48) and `/dev/kmsg` before fork.
   - Forks a logger child that writes **only to unallocated raw space on `sdd`** (offset 3 MiB onward, 1200-block ring + cursor header — never touches an ext4 journal, never wraps away the tail) and after timeout calls `reboot()` directly so one-shot DSU returns the headset to clean Meta stock.
   - Parent (PID 1) launches `prepare_gsi_policy_for(1)` from `src/wrapper/compat.c` and **`execv("/init.real", ...)`** so real Android init runs as PID 1 (`SetupCgroups` and PID-1 checks pass).
2. **`compat.c` chroot helper**: waits for first-stage switch root, chroots into target root, and bind-mounts:
   - Patched SELinux CIL/policy files (removing unsupported Linux 5.8 `bpf` references cleanly via compatibility policy inputs — policy compiles via `secilc` with only non-fatal `bpf` warnings and loads).
   - Custom `apexd.rc` (`claude-apexd-v114.rc`) with real `/system/bin/apexd` main service (provides `apexservice` AIDL so `SystemServer` `ApexManager` does not block), plus Agent B's `claude-usb.rc` ADB override.
   - `ro.zygote=zygote64_32` in `/odm/etc/build.prop` (provides `zygote_secondary` socket required by `ActivityManagerService.finishBooting` -> `ZygoteProcess.bootCompleted`).
   - Patches `/vendor/etc/init/hw/init.kona.rc` to strip its `override` `surfaceflinger` block so GSI's `surfaceflinger.rc` is used, and patches `init.usb.rc`/`adbd.rc` adbd paths.
   - Stages `claude-apex-setup`, `claude-usb-up.sh`, dual-eye `bootanimation-fit.zip` and binds our bootanimation zip over `/product/media/bootanimation.zip`.
3. **Static APEX & data helper** (`src/apex-helper/apex_setup.c`, run for `apexd-bootstrap`):
   - Bind-mounts all 39 flattened APEX directories from `/system/system_ext/apex/<dir>` to `/apex/<pkg>` and `/apex/<manifest package>` (including `com.android.vndk.v34` from `com.android.vndk.current`) plus `@version` paths, writes `apex-info-list.xml` (with explicit `chmod 0644` so `servicemanager` VINTF parsing succeeds).
   - Writes Agent C's validated fallback `ld.config.txt` (`src/ldconfig/`) so `linkerconfig` failures never leave broken linker namespaces.
   - Formats DSU `userdata_gsi` (`dm-*`) as plain unencrypted ext4 and binds an unencrypted ext4 `/data` entry into `/vendor/etc/fstab.hollywood` (bypasses `vold`/`vdc` `encryptFstab` deadlock and `cannot wipe within GSI`).
   - Strips `<feature name="android.software.device_lock" />` from `com.android.devicelock` APEX `privapp_allowlist_...xml` (which bundled that feature declaration) so `DeviceLockService` doesn't crash `SystemServer` when PMS hasn't scanned the APEX controller APK.
4. **Kernel cmdline on temporary boot image**:
   - Appends `enforcing=0 androidboot.selinux=permissive audit=0` (permissive during bring-up, and disables SELinux AVC audit floods that otherwise drown kmsg and logcat).
5. **USB ADB bring-up** (`src/assets/claude-usb-up.sh` + `claude-usb.rc`):
   - Builds a configfs gadget using Meta's USB IDs `2833:0086` (already bound to WINUSB on Windows), mounts FunctionFS `adb`, starts APEX `adbd` (`/apex/com.android.adbd/bin/adbd`), and binds `ffs.adb` to UDC with a watchdog.
6. **Framework unblockers used to reach setup cleanly**:
   - **Sensors**: `SENSORS_HAL_FIX_MODE=2` at wrapper compile time hides the `sensors@2.0` VINTF fragment and strips the ODM sensors HAL rc block so native `SensorService` (in-process in `system_server`) registers zero-sensor `sensorservice` immediately (bypassing ODM prebuilt HAL linker symbols `__android_log_buf_assert` / `EventFlag` which belong to Meta's custom `liblog` and VNDK `libfmq.so`).
   - **Wi-Fi service**: binds an XML into `/system/etc/permissions` adding `<feature name="android.hardware.wifi" />` so `SystemServer` starts Java `WifiService` and publishes `wifi` (`WifiManager` non-null). Without this, `LineageSetupWizard` crash-looped with `NullPointerException` on `WifiManager.setWifiEnabled`.

## Prerequisites & Setup (from scratch)

### Hardware & host prerequisites
1. **Meta Quest 2 (`hollywood`, SM8250 `kona`)** with:
   - Unlocked bootloader, active slot **`a`** (`fastboot getvar current-slot` -> `a`).
   - Stock Meta software intact on `boot_a` and Meta's `super` partitions. Keep a clean stock `boot_a` backup image on your PC (e.g. `stock-boot-original-backup.img`) and a clean stock-recovery boot image that only clears the BCB (`misc[0:832]`) + disables persistent DSU (`quest2-boot-bcbfix4.img` equivalent).
2. **Windows / Linux PC** with:
   - **Platform-tools** (`adb.exe`, `fastboot.exe` — verified path `<LOCAL_USER_PROFILE>\Documents\platform-tools`). Always pass `-s <REDACTED_DEVICE_SERIAL>` (serial) and ignore mDNS `adb-..._tcp` entries.
   - **Android NDK r26+** (`clang.exe`, `llvm-readelf.exe` under `ndk/<ver>/toolchains/llvm/prebuilt/windows-x86_64/bin/` — default script path `26.1.10909125`, edit `CLANG` in `scripts/build_boot_image.py` if yours differs).
   - **Python 3** with stdlib only (scripts use `subprocess`, `struct`, `zlib`/`gzip`, `hashlib`, `socket`, `base64`).
   - **Git** (only needed if you plan to commit/push your fork).
   - `libext2fs` tools or pure-Python ext4 helpers — `scripts/dsu/patch_ext4_init_rc.py` patches the `init` entry inside the DSU system image / template without mounting.

### Files you must supply outside the repo (not redistributed)
- **DSU GSI system image** (`quest2android-a14-gilla-v67.img` or LineageOS 21 `tdgsi_arm64_ab` system image unpacked to a raw `.img` / sparse-unpacked ext4 image that fits DSU `userdata_gsi` / DSU super size).
- **Diagnostic boot template** (`quest2android-diagnostic-v67.img`) — stock Meta boot ramdisk skeleton with `/init.real` (original stock `init`) and `/init` replaced by our wrapper, `claude-apexd-v114.rc` service hook, etc. Used read-only as a template by `scripts/build_boot_image.py` (AVB hash descriptor + footer offsets and kernel cmdline are recomputed).
- **Kugel root binary** (`kugel_q2`) for temporary root on stock Meta Android to run `gsi_tool enable -s` and read `/metadata/gsi/dsu` state (staged to `/data/local/tmp/kugel_q2` — never flashed).

### Initial DSU / device setup on clean stock Meta
1. Boot into **clean stock Meta Android** (`sys.boot_completed=1`, fingerprint starts with `oculus/`).
   - If the headset is stuck in a `boot-recovery` loop or persistent DSU install: `adb -s <REDACTED_DEVICE_SERIAL> reboot bootloader` then `fastboot -s <REDACTED_DEVICE_SERIAL> boot <clean-bcbfix-stock-boot.img>`. Do NOT run `adb shell` inside recovery (adbd aborts on `selinux_android_setcon`); only run `adb reboot bootloader` from recovery.
2. Push and start **Kugel root listener** on stock (TCP 4444):
   ```powershell
   adb -s <REDACTED_DEVICE_SERIAL> push kugel_q2 /data/local/tmp/kugel_q2
   adb -s <REDACTED_DEVICE_SERIAL> shell chmod 755 /data/local/tmp/kugel_q2
   adb -s <REDACTED_DEVICE_SERIAL> shell "setsid /data/local/tmp/kugel_q2 -l /data/local/tmp/kg.log </dev/null >/dev/null 2>&1 &"
   ```
   `tools/root4444.py` (`ensure_forward()` + `root_run(cmd)`) sets up `adb forward tcp:4444 tcp:4444` and executes base64-decoded root scripts safely.
3. Install / enable the GSI in **DSU one-shot mode**:
   - One-shot DSU writes `one_shot_boot` so first-stage init automatically sets `install_status=disabled` when GSI boots. That means **any later reboot from GSI (or logger timeout reboot) returns straight to clean Meta stock** — no recovery loop.
   - Our runner runs `gsi_tool enable -s` from Kugel root (`rm -f /metadata/gsi/dsu/booted; gsi_tool enable -s`).
   - **Never rename `/metadata/gsi/dsu` directory** (breaks `gsi_tool` and causes nested `dsu/dsu_off` loops), and **never flash `misc`** — if BCB `boot-recovery` needs clearing, only zero `misc[0:832]` (first 832 bytes).

## Building and running

1. Configure paths at top of `scripts/build_boot_image.py` and `tools/run_boot_trial.py` if your drive layout differs (`TEMPLATE`, `CLANG`, `ADB`, `FASTBOOT`, `SERIAL`, Kugel path).
2. Build the diagnostic boot image (compiles C sources with NDK clang and patches `PT_TLS` `p_align` from `0x8` to `0x40` so bionic 64-bit does not abort with `TLS segment is underaligned`):
   ```powershell
   python scripts/build_boot_image.py <QUEST2_ANDROID_ROOT>\artifacts\my-test-boot.img
   ```
   - Repacks template ramdisk (`init` replaced by wrapper, adds `claude-apex-setup.elf`, `claude-apexd-v114.rc`, `claude-usb-up.sh`, `claude-libmetalogshim.so`, `claude-bootanim-fit.zip`).
   - Updates `boot_id` and AVB v2 hash descriptor (offset `256 + auth + desc` in vbmeta struct, salt + `sha256(salt + image)`) and footer sizes so bootloader accepts temporary boot.
   - Kernel cmdline includes `enforcing=0 androidboot.selinux=permissive audit=0` (cmdline stored contiguously at offset `64`, max `1088` bytes before AVB block).
3. With stock Meta booted to `bc=1` and Kugel running, execute a one-shot GSI trial:
   ```powershell
   python tools/run_boot_trial.py <QUEST2_ANDROID_ROOT>\artifacts\my-test-boot.img
   ```
   - Enables one-shot DSU (`gsi_tool enable -s`), reboots to bootloader, runs `fastboot boot <image>` (temporary RAM boot only — nothing flashed to `boot_a`/`boot_b`).
   - Waits for `<REDACTED_DEVICE_SERIAL>\tdevice` with `sys.boot_completed=1` and non-oculus `ro.build.fingerprint` (~21–35 s once `compat.c` binds are in place).
   - Wakes display (`input keyevent 224`), dismisses keyguard, starts `org.lineageos.setupwizard/.SetupWizardActivity` and saves screenshot to `<QUEST2_ANDROID_ROOT>\evidence\gsi-setup-<tag>.png`.
   - `Status read failed (Too many links)` from `fastboot boot` frequently means the USB boot handoff already succeeded — wait 60–120 s passively before retrying.

## Troubleshooting / Recovery

- **Returns to stock or bootloops after 2–4 minutes**: that's usually the wrapper logger child's safety timeout calling `reboot()` (intended failsafe so one-shot DSU always recovers to stock). Read the `sdd` raw log ring (or kmsg) to see why `sys.boot_completed` wasn't reached.
- **Stuck in `boot-recovery` loop**: clear only `misc[0:832]` (BCB command buffer) from root on stock, disable DSU (`gsi_tool disable` or set `/metadata/gsi/dsu/dsu` `install_status` to `disabled`), and boot clean stock via `fastboot boot`.
- **SELinux policy load fails / crashes**: keep `enforcing=0 androidboot.selinux=permissive audit=0` on cmdline during bring-up. The policy `bpf` rules removal + `compat.c` bind must run before `init.real` loads policy.
- **Native helper dies immediately with `TLS segment is underaligned`**: `PT_TLS` `p_align` wasn't patched to `64` (`0x40`) post-link. Always run the patch step (already built into `scripts/build_boot_image.py` and sub-agent `build.py` scripts).
- **Want to inspect device state during a GSI boot?** ADB comes up as normal `device` (via `claude-usb-up.sh` configfs `2833:0086` + FunctionFS `adb`). Run `adb -s <REDACTED_DEVICE_SERIAL> shell` as usual.

## Known current state, tracking bring-up and next steps

- Currently configured for **first-boot setup milestone** (zero-sensor `sensorservice` mode 2; ODM `trackingservice`, sensors HAL, and ODM Wi-Fi HAL disabled via temporary rc binds in `compat.c`). Lines 671–681 of `src/wrapper/compat.c` unconditionally strip `trackingservice` and ODM Wi-Fi HAL service blocks — remove/parameterize those to bring up tracking.
- `libmetalogshim.so` (`src/metalogshim/`) already solves Meta's missing `__android_log_buf_assert@@LIBLOG` via `LD_PRELOAD` (must be bind-mounted over an unused file under `/odm` or `/vendor`, e.g. `/odm/bin/vrsensorsctl`, so the vendor linker namespace `permitted.paths` accepts it — `/dev` paths are rejected).
- `EventFlag` symbols missing on GSI (`createEventFlagEilPPS1_` etc.) are exported by **stock VNDK v34 `libfmq.so`** (verified all `EventFlag` symbols: `createEventFlagEilPPS1_`, `waitHelper`, `createEventFlagE...`, etc.). Its NEEDED deps are only `libbase`, `liblog`, `libcutils`, `libutils`, `libc++`, `libc`, `libm`, `libdl`. Stage it via `LD_PRELOAD` as `/odm/<bound-path1> /odm/<bound-path2>` (space-separated two-file preload list in `odm.trackingservice.rc` and `vendor.oculus.hardware.sensors@1.0-service.rc`).
- `trackingservice` needs ODM sensors HAL (`vendor.oculus.sensors-hal-1-0`, interfaces `ISensors@2.0`, `vendor.oculus.hardware.sensors@1.0::*`) and camera frames from `cameraserver` / vendor camera HAL to reach healthy 6DoF (`VioInitialization` needs camera features + motion; static headset runs 3DoF gyro orientation cleanly).
- **How to wake head tracking to RUNNING without an XR app** (verified live on stock Meta):
  ```sh
  DESC="oculus.internal.power.IDomainPowerGate"
  SVC="oculus.internal.power.IDomainPowerGate/trackingserver"
  service call $SVC 2 s16 $DESC   # standby gate
  service call $SVC 1 s16 $DESC   # running gate (idempotent to re-assert)
  ```
  After this `dumpsys tracking` reports `Engine State: Running`, `Power state: RUNNING`, and `/system_ext/bin/trackinginterface_cli getHeadTrackingData 300 json` returns live pose JSON (`LD_LIBRARY_PATH=/system_ext/lib64:/odm/lib64:/vendor/lib64`).
- **Direct memory head-pose reader (root, no binder/FMQ ABI needed)** — verified live on stock:
  - `trackingservice` maps `/dev/ashmem/TS_HEAD_TRACKER_DEFAULT` (`rw-s`, 8192 bytes; find base/end dynamically in `/proc/<pid>/maps`).
  - It is a ring of `HeadTrackingStateV5` structs (`sizeof = 0xa0` = 160 bytes):
    - `+0x00 u32 valid` (== 1), `+0x10 float quat[4]` `(x,y,z,w)` unit norm, `+0x20 float pos[3]` (m), `+0x2c float ang_vel[3]`, `+0x38 float lin_vel[3]`, `+0x60 int64 time_ns` (`CLOCK_MONOTONIC` ns, extrapolated ~2–70 ms ahead of now), `+0x80 float ref_quat[4]`.
  - Read the 8 KB region via one `pread()` on `/proc/<pid>/mem`, filter valid records (`unitq` norm 0.97..1.03, sane floats, timestamp within ±15 s of monotonic now), pick the record with **maximum `time_ns`**. Yields ~3 ms-fresh pose at 90–200 Hz.
  - Note: `trackingservice` crashed with `SIGPIPE` once when an external `libheadtracker` probe exited uncleanly — direct `/proc/<pid>/mem` reading is read-only and does not touch its binder sockets.
- **Input & click injection (built, ready to integrate on device)**:
  - `/dev/input/event0` `"qpnp_pon"`: `KEY_VOLUMEDOWN` (114) + `KEY_POWER` (116). `/dev/input/event1` `"gpio-keys"`: `KEY_VOLUMEUP` (115). `/dev/uinput` present.
  - Companion daemon `q2volclick` (root C static binary) `EVIOCGRAB`s `qpnp_pon` and uses two `uinput` devices (virtual keyboard + type-B multi-touchscreen) to implement: **Volume Down tap (<350 ms) = touchscreen click at current gaze dot `(x, y)` read fresh from `/data/local/tmp/q2gaze_xy`** (default `(1832, 960)`, max `3663x1919`), **hold >=350 ms = forward `KEY_VOLUMEDOWN`** normally; `KEY_POWER` and other keys pass straight through.
- **HZOS fork / handoff brief**: a local-only context brief for other LLMs doing HZOS experiments (`src/fork.md`) is maintained on disk and git-ignored (never pushed to GitHub, since it lists local backup paths and device/root details).
- Meta `boot_b` and Meta system partitions are untouched. SteamOS backups from prior work are outside this repo.

## Repository layout

- `src/fork.md` — self-contained context & safety brief for forking this port for HZOS experiments (for another LLM)
- `src/wrapper/` — ramdisk `init` wrapper and `compat.c` bind/compat helper
- `src/apex-helper/` — static APEX bind + ext4 data helper
- `src/metalogshim/` — Meta `__android_log_buf_assert` LD_PRELOAD shim
- `src/ldconfig/` — validated fallback `ld.config.txt` helper + config
- `src/assets/` — `claude-apexd.rc`, `claude-usb.rc`, `claude-usb-up.sh`, dual-eye `bootanimation-fit.zip`
- `scripts/` — `build_boot_image.py` and GPT-6's DSU/ext4 patch scripts
- `tools/` — packer, Kugel root TCP helpers, DSU trial runner
- `evidence/` — verified GSI setup screen screenshot
