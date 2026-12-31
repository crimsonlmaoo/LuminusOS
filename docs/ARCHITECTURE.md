# HZOS Architecture

Status: **design + base-scaffold (P0/P1)**. This document describes the target architecture of
HZOS on Meta Quest 2 (`hollywood`, SM8250 `kona` / Snapdragon XR2) and how it evolves from the known-good LineageOS 21
GSI boot port that this repository was forked from. Nothing here has been validated on hardware
from this fork yet. Facts marked *verified* come from the upstream port's live work documented in
[src/fork.md](../src/fork.md) and [docs/LEGACY_GSI_PORT.md](LEGACY_GSI_PORT.md).

---

## 1. Design goals and constraints

1. **Boot reliably first, then replace pieces.** Keep the proven boot mechanics (unlocked
   bootloader, slot `a`, one-shot DSU + temporary `fastboot boot`) during bring-up. Do not
   destabilise the boot chain while adding kernel, system, compatibility and UI layers.
2. **Stay safe on a daily-driver headset.** No persistent test flashes, no `boot_b` writes, no
   relocking, no touching Meta's `super` partitions until a later phase has backups and an
   explicit go-ahead.
3. **Reuse the hardware vendor stack.** The Snapdragon XR2 (SM8250/kona) cameras/sensors/IMU/display/audio and
   Meta's tracking stack are only available as vendor/ODM binaries and a 4.19.325 kernel. HZOS
   runs on that kernel (built from Meta's published source) and exposes those HALs to a
   mostly-AOSP framework through a controlled compatibility layer.
4. **AOSP/LineageOS foundation.** HZOS is a system image built from source (LineageOS 21 /
   Android 14 first, aligned with the verified GSI), with HZOS-specific apps/services/overlays.
5. **Authentic identity only.** "Working attestation and auth" means real hardware-backed
   Keystore/KeyMint through the device TEE, Gatekeeper, and normal user sign-in. HZOS does not
   forge attestation certificates, spoof verified-boot state, bypass authentication/DRM, or
   exfiltrate tokens.
6. **Local-only proprietary artifacts.** OTAs, extracted partitions, blobs and APKs from the
   headset live under ignored `artifacts/` paths and are never committed or uploaded.

---

## 2. System layers

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ HZOS user experience                                                         │
│  HZOS Shell (native home/panels/environment)   ported/overlayed V70-era UI    │
│  HZOS apps + selected current-headset apps (local-only blobs)                │
├──────────────────────────────────────────────────────────────────────────────┤
│ HZOS framework services                                                      │
│  identity: Keystore/KeyMint · Gatekeeper · account OAuth · secure storage    │
│  horizoncompat: power gate client · service aliases · telemetry stub ·        │
│                  tracking/sensors orchestration · health/watchdog            │
│  standard AOSP services: SystemServer, SurfaceFlinger, AudioFlinger, ...      │
├──────────────────────────────────────────────────────────────────────────────┤
│ Android runtime + APEX + linker namespaces + Bionic                         │
├──────────────────────────────────────────────────────────────────────────────┤
│ HZOS system image (system / system_ext / product)  ── built from AOSP/Lineage│
│  + system_ext HZOS services, overlays, permissions, sepolicy                 │
│  (during DSU bring-up this is a single GSI-style system image)               │
├──────────────────────────────────────────────────────────────────────────────┤
│ Stock Meta vendor stack (vendor / odm) on super, read-only during bring-up   │
│  sensors@2.0/1.0 HAL · cameraserver/camera HAL · Wi-Fi/BT · audio · graphics  │
│  /odm/bin/trackingservice · calibration_svr · mrsystemservice · vendor libs   │
│  + stock kernel modules (vendor_ko)                                          │
├──────────────────────────────────────────────────────────────────────────────┤
│ Linux kernel 4.19.325 (built from Meta source)                               │
│  SM8250/kona (XR2) drivers · camera/sensor/syncboss · binder · dm-verity · SELinux │
├──────────────────────────────────────────────────────────────────────────────┤
│ Boot chain                                                                    │
│  Meta ABL bootloader (unlocked, slot a) → boot.img (kernel + HZOS ramdisk)    │
│  → Android init / first-stage → system + vendor mount → zygote → SystemServer│
└──────────────────────────────────────────────────────────────────────────────┘
```

### 2.0 Verified platform facts (stock boot/vendor images + Meta kernel tree)

These supersede older notes in the local-only brief (notably the brief's "SM8150" SoC label):

| Property | Verified value | Source |
|---|---|---|
| SoC | Qualcomm **SM8250 `kona`** (Snapdragon XR2), not SM8150/msmnile | Meta kernel `oculus_kona_defconfig`, `qcom,kona` DTBs |
| CPU / apps | arm64 with 32-bit app support (`ro.zygote=zygote64_32`) | legacy port + kernel tree |
| Display | 3664x1920 single panel shared by both eyes, up to 120 Hz | kernel tree |
| Wi-Fi / Bluetooth | QCA6390 | kernel tree |
| Kernel | 4.19.325 built from Meta source; commit `dba8278b20c9` matches stock build `52371960014100150` (`5237196.1410.150`) | Meta kernel git log + manifests |
| Boot image | header v2, 4096-byte pages, 80 MiB slot, raw `Image` + DTB in boot ramdisk (no vendor_boot) | stock `boot_a` backup |
| Logical partitions | `system`, `system_ext`, `product`, `vendor`, `odm` in `super`, A/B, ext4 (kernel has no EROFS) | stock ramdisk |
| Stock user data | f2fs with FBE `ice:aes-256-cts:v1` + metadata encryption | stock ramdisk |
| Stock build | `52371960014100150` (Android 14, Horizon OS v2.10.0), active slot `a` | device + OTA archive |

### 2.1 Boot chain: verified legacy flow vs target HZOS flow

**Legacy (verified upstream, still the reference implementation under `src/`, `scripts/`, `tools/`):**

1. Headset is on clean stock Meta Android 14, slot `a`. Kugel gives temporary root.
2. `gsi_tool enable -s` enables one-shot DSU; one-shot mode auto-disables on next boot so any
   failure returns to stock Meta without a recovery loop.
3. Reboot to bootloader; `fastboot boot quest2android-diagnostic-v*.img` boots a boot image in RAM
   only (nothing written to partitions). DSU is already configured to attach the GSI system image.
4. Ramdisk `/init` is the static `claude-overlay-init` wrapper:
   - opens raw block device `sdd` (8:48) and `/dev/kmsg`, forks a logger child that writes kernel
     logs to unallocated raw space on `sdd` starting at 3 MiB and reboots after a safety timeout
     (110 s in v130) so a failed trial always returns to stock cleanly;
   - calls `prepare_gsi_policy_for(1)` (inlined `compat.c`), then `execv("/init.real")` so the
     stock Android init runs as PID 1.
5. `compat.c` waits for first-stage init's switch-root, joins PID 1's mount namespace, chroots
   into the target root, and bind-mounts compatibility patches:
   - patched SELinux CIL files for Linux 4.19 (removing 5.8-era `bpf` references);
   - custom `apexd.rc` launching the real `apexd`, and USB `adbd` overrides;
   - `ro.zygote=zygote64_32` in `/odm/etc/build.prop`;
   - strips the vendor `surfaceflinger` override so the GSI's rc wins;
   - stages `claude-apex-setup`, `claude-usb-up.sh`, boot animation, Metalog shim, and
     optionally strips stock ODM services in quiet mode.
6. `claude-apex-setup` (called from the custom `apexd.rc`):
   - bind-mounts flattened APEX directories from the GSI to `/apex/*` and writes
     `apex-info-list.xml`;
   - writes a validated fallback `/linkerconfig/ld.config.txt`;
   - formats DSU `userdata_gsi` as unencrypted ext4 and bind-mounts an `/data` entry into
     `/vendor/etc/fstab.hollywood`;
   - masks the `android.software.device_lock` feature XML to avoid a DeviceLockService crash.
7. `claude-usb-up.sh` builds a configfs gadget with Meta's USB IDs (`2833:0086`) and starts
   `adbd` from the APEX for ADB access.
8. Zygote and `system_server` start; in the verified v130 configuration the sensors HAL fix mode
   is 2 (native zero-sensor `sensorservice`, ODM tracking/Wi-Fi HAL rc blocks stripped) so the
   system reaches `sys.boot_completed=1` and the Lineage setup wizard renders.

**Target HZOS flow (to be built in phases):**

```
stock boot (DSU enabled one-shot)          [unchanged for bring-up]
   │ reboot bootloader
   ▼
HZOS boot.img (temporary fastboot boot only; built from Meta 4.19.325 source)
   ├─ kernel Image + DTBO/DTB        ← kernel/ workstream
   └─ ramdisk:
        /init          HZOS boot shim (productionised from boot/init/, config-driven)
        /init.real     stock/AOSP first-stage init (fallback until native mode works)
        HZOS config    e.g. /etc/hzos/boot.cfg (sensors mode, logging, watchdog, binds)
   │ exec /init.real
   ▼
first-stage init → mounts DSU system + stock vendor/odm (+ metadata/userdata_gsi)
   │
   ▼
HZOS system image (GSI-style for DSU, later full system/system_ext/product)
   ├─ minimal compatibility overlay (legacy-compatible mode)  ← horizon/ + boot/init/
   │    · only what AOSP/Lineage still lacks on this stock vendor stack
   ├─ AOSP/Lineage framework + APEX + linkerconfig
   ├─ HZOS Core services (horizoncompat, identity, HZOS Shell)
   └─ HZOS branding/overlays/permissions/sepolicy
   │
   ▼
zygote → system_server → HZOS Shell + HorizonCompat → target apps
```

Key architecture decisions to validate in later phases (recorded as open questions):

- **System packaging:** DSU + single GSI-style HZOS system image initially; later a proper
  AOSP/Lineage product (`hzos_hollywood`) built from `device/meta/hollywood` + `vendor/meta/hollywood`.
  Keeping the system image GSI-shaped lets us test on stock vendor/odm without touching `super`.
- **First-stage init:** reuse stock `/init.real` with the overlay shim while bringing up new
  system images; move to native AOSP first-stage init only when HZOS owns its fstab/AVB/APEX
  setup and can still fall back to the proven path.
- **Kernel:** Meta publishes its device kernels at
  [facebookincubator/oculus-linux-kernel](https://github.com/facebookincubator/oculus-linux-kernel)
  (Quest 2 = branch `oculus-quest2-kernel-master`, plus Quest 3/3S/Pro/Quest 1 branches and
  `README.meta.md` build instructions). Local clone on this host:
  `<QUEST2_KERNEL_ROOT>\oculus-linux-kernel` (4.19.325, origin `facebookincubator/oculus-linux-kernel`).
  Build from it, pick the commit matching the stock build under test, and diff against the stock
  backup's kernel version string. Never modify the reference clone in place.
- **Horizon integration:** now that a full Android framework runs, prefer *real* vendor HALs and
  services (sensors, tracking, camera, power gates) behind `horizoncompat`, rather than the
  legacy quiet mode. Keep the legacy fallback switches until each service is proven.
- **V70 UI base version:** Meta skipped v70 for Quest 2 (v70 shipped to Quest 3/3S; Quest 2
  went v69 -> v71). The nearest archived Quest 2 release is **v71** (Android 12, build
  `51203760112800150`), and the headset's current stock **v2.10.0** (Android 14, build
  `52371960014100150`) carries a newer UI. Porting Android 12 UI components onto an Android 14
  base requires either framework/binary compatibility shims or reimplementation in HZOS Shell.
  The component map (`ui/port/`) decides per component, with v71 as default fallback and the
  current build's UI as the alternate source.

### 2.2 Partition and storage model (verified layout)

| Partition / device | Role | HZOS handling |
|---|---|---|
| `boot_a` | Stock Meta boot image (kernel + ramdisk) | Untouched. Backup at `<QUEST2_ANDROID_ROOT>\work\stock-boot-original-backup.img`. |
| `boot_b` | Stock backup boot image | **Never flash.** |
| `super` → `system_a`, `system_ext_a`, `product_a`, `vendor_a`, `odm_a` (and `_b`) | Meta's logical partitions | Untouched during DSU phase. `vendor_a`/`odm_a` consumed read-only; OTA extraction gives build-time vendor blobs. |
| `userdata` | Meta `/data`, FBE encrypted | Untouched. |
| `userdata_gsi` (DSU) | DSU data block device (`dm-*` named `userdata_gsi`) | Legacy formats plain ext4 for bring-up. HZOS keeps test data isolated; FBE is a later hardening item. |
| `metadata` (`/metadata/gsi/dsu`) | DSU state (`install_status`, `booted`, `one_shot_boot`) | Managed only via `gsi_tool`; never rename the directory. |
| `misc` | Bootloader control block (first 832 bytes) + slot metadata | Never flash/erase whole partition. Only zero `misc[0:832]` with the proven BCB-fix boot image if stuck. |
| `sdd` (8:48, 8 MiB) | Unallocated raw space used by legacy diagnostic logger | Legacy diagnostic only. The HZOS boot shim drops raw-disk logging; kernel logs go to `ramoops` instead (survival across reset unverified). |

### 2.3 Legacy shims → HZOS replacements

| Legacy mechanism (`src/`) | Why it exists | HZOS direction |
|---|---|---|
| `claude-overlay-init.c` + `compat.c` | Run GSI over stock vendor boot by patching rc/props/policy at runtime | `boot/init/` HZOS boot shim: config-driven, parameterised sensor/tracking/wifi modes, structured logging, same AVB-safe boot image packing. |
| Flattened APEX helper (`apex_setup.c`) | GSI ships unflattened APEX directories; stock `apexd` needs `/apex` bind mounts | Keep for GSI-style DSU bring-up; a native AOSP build uses normal APEX flow. |
| Static `ld.config.txt` fallback | `linkerconfig` failures on mismatched vendor/GSI | Keep as safety net only; proper VNDK/LLNDK config from HZOS build. |
| Unencrypted ext4 `userdata_gsi` + fstab bind | DSU `vold`/`vdc` encryption deadlock in bring-up | Test-only data mode; design FBE with hardware-backed keys later. |
| `ro.zygote=zygote64_32` prop bind | Stock ODM prop lacks secondary zygote expected by GSI | Set in HZOS device product properties. |
| SurfaceFlinger `override` strip | Vendor rc overrides GSI service | Correct init rc in device tree once HZOS owns vendor/init integration. |
| Sensors HAL mode 2 (hide HAL, zero sensors) | ODM sensors HAL needs Meta `liblog` extension + VNDK `libfmq` ABI | HorizonCompat: preload `libmetalogshim.so` + stock `libfmq.so` and run the real sensors HAL; legacy mode stays as fallback. |
| Tracking/Wi-Fi HAL rc strips | Same ABI/linker issues; tracking needs sensors + camera | Re-enable via HorizonCompat once HALs are healthy; `vrpower` gate helper wakes tracking. |
| Fake Wi-Fi feature XML | SetupWizard needs a non-null `WifiManager` | Proper device feature declarations; real ODM Wi-Fi HAL bring-up separately. |
| DeviceLock feature mask | Devicelock APEX crash-loop | Fixed in HZOS product config/build rules. |
| ADB gadget script + apexd.rc override | GSI adbd path differs from stock | Native AOSP `adbd`/USB init config in HZOS image; legacy script only in GSI mode. |
| `sdd` raw kernel log ring | Post-mortem kernel logs on stock with no serial | Dropped in the HZOS boot shim (fixed-offset raw disk writes are too risky); `ramoops` handles kernel logs. Forced reboot timer is off by default and only useful when `boot/init/hzos-boot-ok.rc` is in the system image. |

---

## 3. Component responsibilities and interfaces

### 3.1 OTA pipeline (`ota/`)

- **Inputs:** curated Quest 2 OTA catalog (`ota/catalog.json`), network only when explicitly
  asked, local archive if present.
- **Outputs:** verified OTA zip → extracted partition images → inventory JSON (APK/UI assets,
  vendor blob candidates, build props) in ignored `artifacts/`.
- **Consumers:** `vendor/meta/hollywood/extract-files.py` (blobs), `ui/tools/` (UI assets),
  identity workstream (firmware/keymaster/TEE blobs mapping), parent docs.
- **Rules:** SHA-256 verified downloads, stdlib-only where possible, no multi-GB downloads
  without explicit instruction, no proprietary files in git.

### 3.2 Device & vendor trees (`device/meta/hollywood`, `vendor/meta/hollywood`, `manifests/`)

- Standard AOSP/LineageOS product for `hzos_hollywood`: board config (SM8250/kona,
  arm64, A/B, dynamic partitions, system-as-root), product packages, fstab/init/sepolicy
  placeholders, overlays, vendor module definitions, blob extraction.
- **Interfaces:** consumes OTA-extracted blobs; kernel/boot workstream supplies kernel image/DTBO
  and boot tooling; horizon/identity/UI workstreams supply Android.bp/soong modules or APKs to
  include in the product (via documented prebuilt hooks until merged).

### 3.3 Kernel & boot (`kernel/`, `boot/`)

- Build scripts/config fragment for Meta's 4.19.325 source pinned to commit `dba8278b20c9`
  (matching stock build `52371960014100150`). The stock `oculus_kona_defconfig` +
  `oculus_hollywood_defconfig` resolve exactly to the kernel's embedded config; the three base
  DTBs rebuilt from source are byte-identical to stock. **Kernel built** in WSL with Android clang
  `r450784e` -> `artifacts/kernel/hollywood/{Image,dtbs,dtbo.img,modules,...}`; all 27 vendor
  modules match symbol CRCs and vermagic; stock boot image with the built kernel is at
  `artifacts/boot/hzos-kernel-stock-ramdisk.img`. Not yet booted on the headset (test plan step 7).
- `boot/bootimg.py`, `boot/dtbo.py`, `boot/assemble.py`: boot image v2 unpack/repack preserving
  Meta's AVB0 hash descriptor/footer and `boot_id`; bit-exact reproduction of stock and v130;
  DTB/DTBO validation. Boot profiles: `gsi` keeps legacy patches (flattened-APEX helper etc.);
  `hzos` disables flattened-APEX for normally built APEX images. Offline images:
  `artifacts/boot/hzos-boot-gsi.img`, `hzos-boot-gsi-tracking.img`, `hzos-boot-hzos.img`.
- `boot/init/`: PID-1 shim that holds init at `exec` with `ptrace` until the overlay finishes
  (fixing the legacy 17 ms race), applies a text file of settings-driven patches only when root is
  on `system_gsi`, logs errors without reboot loops, and has an optional deadman timer.
  **Cmdline limit is 511 bytes** (the boot ID starts at offset 576), not 1088 as in the legacy brief;
  images use 386 bytes and reject bootloader-owned keys.
- **Kernel module constraint from drivers workstream:** 27 stock vendor `.ko` files require exact
  vermagic `4.19.325-cip132-st16-g023a62479ec4` and matching symbol CRCs. Parent integration changed
  `kernel/configs/hzos.config` pins `CONFIG_LOCALVERSION="-g023a62479ec4"` with `LOCALVERSION_AUTO`
  off (the source tree's `localversion-*` adds `-cip132-st16`, yielding the stock release; same
  value in `drivers/hzos-drivers.config`). With MODVERSIONS the loader compares symbol CRCs/flags;
  the built kernel's 27 modules match stock CRCs and vermagic per `artifacts/kernel/hollywood/verification.txt`.
- **Interfaces:** outputs kernel `Image`, `dtbs/*.dtb`, optional `dtbo.img`, boot image in
  `artifacts/`; boot shim settings via files; no dependency on device presence for offline checks.

### 3.4 HorizonCompat & identity (`horizon/`, `identity/`)

- `horizon/` native C++ service skeletons, rc/sepolicy templates and docs that let the HZOS
  framework reach stock vendor HALs and Horizon services: `horizon-power-gate` Binder client for
  `IDomainPowerGate/trackingserver` (transact 1 running / 2 standby), `horizoncompat-aliasd`
  direct-handle alias registrar (empty default map, exact interface-descriptor check, refuses
  missing/mismatched sources), `horizoncompat-healthd` publication monitor, and a fail-closed
  Parfait stub. On this stock vendor the sensors publisher is the Oculus HIDL sensors HAL and
  `trackingservice` is an ODM init service; HorizonCompat does not impersonate HALs or return fake
  success.
- `identity/` authentic Keystore/Gatekeeper/lockscreen path: AndroidKeyStore AES-GCM `TokenVault`,
  `KeyAttestation` key/chain plumbing, `AuthFlow` + `BrowserOAuthPkceFlow` (authorization code +
  PKCE S256, HTTPS app-link redirect, external browser/Custom Tabs; no provider endpoints or
  credentials assumed), plus init/VINTF/sepolicy templates. The inspected stock vendor image has
  QTI HIDL **Keymaster 4.1** and **Gatekeeper 1.0** (no Weaver seen); Android 14 `keystore2`
  compatibility with that HIDL Keymaster service is an open on-device question — no AIDL KeyMint
  bridge is fabricated.
- **Interfaces:** service names/rc/policy consumed by device tree (`horizoncompat.rc`, config,
  `horizoncompat.te`, file_contexts, module names); `hzos-identity-auth` Java library linked
  statically by apps; behaves gracefully when vendor HALs are absent (emulator/CI).

### 3.5 UI (`ui/`)

- `ui/hzos-shell/`: native HZOS home/shell app (dock, app grid, panels, quick settings, WebView
  2D panel) modeled on V70-era Horizon UI.
- `ui/tools/`, `ui/port/`: offline OTA/UI inventory and asset staging scripts, component map
  deciding what runs via HorizonCompat, what is an RRO/overlay, and what HZOS reimplements.
- **Interfaces:** consumes OTA extraction output; APK/product hooks feed device tree; no
  proprietary assets committed.

---

## 4. Build and test data flow

```
                  ┌─────────────────────────────────────────────┐
                  │ reference artifacts (local, read-only)       │
                  │  kernel source · template boot images · Kugel│
                  └──────────────────────┬──────────────────────┘
                                         │
 OTA catalog ──fetch──► OTA zip ──extract──► partition images ──► inventory JSON
                                                   │                   │
                                  ┌────────────────┴───────┐           │
                                  ▼                        ▼           ▼
                        vendor blob extraction     UI asset staging   docs
                                  │                        │
                                  ▼                        ▼
 device tree + vendor makefiles ──► AOSP/Lineage build ◄── HZOS Shell/APK
                                  │
 kernel source ──build──► Image + DTB/DTBO ──► HZOS boot.img (AVB-safe repack)
                                  │
                                  ▼
                     artifacts: HZOS system image + HZOS boot.img
                                  │
                                  ▼   (only after explicit user approval)
                  one-shot DSU + temporary `fastboot boot` trial
```

All offline stages can run on this Windows host with Python/NDK for prep, except a full
AOSP/Lineage build (Linux/WSL2 recommended, or a build server/container). Device-facing steps
are isolated behind documented scripts and never run automatically.

---

## 5. Security, identity and safety model

- **SELinux:** upstream bring-up runs permissive (`enforcing=0 androidboot.selinux=permissive
  audit=0`) with patched CIL for Linux 4.19. HZOS target is enforcing with its own policy plus
  only the compatibility permissions actually required by stock vendor services.
- **Verified boot / AVB:** the unlocked bootloader allows unsigned temporary boot images; Meta's
  boot image template still carries an AVB0 hash descriptor/footer that must be recomputed when
  repacking (see `boot/` and fork.md section 4). HZOS will not attempt to spoof a locked/verified
  state to remote services.
- **Attestation reality:** hardware-backed key attestation through the device's own Keystore
  (QTI TEE; stock vendor exposes HIDL Keymaster 4.1 + Gatekeeper 1.0) is the only legitimate
  source of a key/attestation chain. With an unlocked bootloader, Android Verified Boot reports
  the real orange/unverified state; verdicts that require locked verified boot (e.g. Play
  Integrity's strongest verdicts) may legitimately fail. HZOS relays the real chain/verdict and
  never forges RootOfTrust, boot state, device IDs, certificates, or patches attestation roots.
- **Authentication:** Meta account sign-in uses normal OAuth authorization-code + PKCE S256 via
  the external browser/Custom Tabs with the user's own credentials and an approved client/redirect;
  tokens are stored AndroidKeyStore-wrapped. No credential collection, no endpoint assumptions,
  no auth bypass.
- **Data:** DSU test data is disposable (`userdata_gsi`); stock `/data` is never touched. Base
  coding phase has no device access at all.
- **Supply chain:** OTA downloads are checksum-verified from the documented archive; scripts are
  local and stdlib-first; proprietary blobs are never committed.

---

## 6. Open questions for the next phases

1. **Android base version:** stay on LineageOS 21 (Android 14) to match the verified GSI, or jump
   to LineageOS 22.2 (Android 15) for newer framework/security? Base scaffolding should make the
   choice explicit and cheap to change.
2. **UI source:** Meta skipped v70 for Quest 2 (v70 shipped on Quest 3/3S; Quest 2 went v69 ->
   v71), so there is no Quest 2 v70 OTA to locate. Confirm with the user whether to target **v71**
   (nearest archived stable) or the **current v2.10 build** UI (build `52371960014100150`, whose
   APKs/assets are needed anyway), or supply a specific OTA.
3. **Native first-stage init:** when to move off stock `/init.real` and runtime patches onto a
   real AOSP first-stage + HZOS fstab/SELinux.
4. **Vendor ownership:** continue using stock `vendor_a`/`odm_a` on `super` indefinitely
   (safest, smallest delta) vs building a flashable vendor image later (needs full super backup
   and an explicit user decision).
5. **HZOS release vehicle:** DSU-based install vs dedicated GSI/boot images vs full slot flash
   path. Base phase assumes DSU + temporary boot.
6. **Tracking/camera bring-up:** exact stock libraries needed for camera frames into
   `trackingservice` and whether stock `cameraserver` can run under HZOS's framework or needs the
   stock vendor camera provider only.
7. **Meta account services:** which Horizon apps can authenticate/sync without Google Play
   Services and which HZOS-native replacements are required.
8. **Performance targets:** cold boot time, idle RAM, tracking latency and thermal budgets to be
   defined before optimization work.
