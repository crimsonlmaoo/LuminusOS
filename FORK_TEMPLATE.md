<!-- template-only:start -->
# LuminusOS Quest 2 — Fork Template

This is the reusable, tracked template for forking LuminusOS into another custom OS for **Meta Quest 2
(hollywood)** with XR, 6DoF head tracking, and ongoing Touch controller bring-up. The source-built GSI and controller input path are not yet verified in LuminusOS. It contains no
serial numbers, machine-specific paths or private state; make a local-only fork.md from it
(ignored by git) and fill in the bracketed items for your headset and machine.

## Create your `fork.md`

`tools/bootstrap_fork.py` fills in the placeholders for you (Python 3 standard library, offline,
no device access). Preview first, then run it again without `--dry-run`:

```powershell
python -u -X utf8 tools\bootstrap_fork.py --serial <SERIAL> --stock-build "<STOCK_BUILD>" --dry-run
```

| Option | Fills | If omitted |
|---|---|---|
| `--serial` | Headset serial from `adb devices` | Placeholder stays |
| `--stock-build` | Stock OS version/build on your headset | Placeholder stays |
| `--workspace` | Workspace path | This repository's root |
| `--codename` | Device codename | `hollywood` (the only supported device) |
| `--platform-tools` | Directory containing `adb` and `fastboot` | Placeholder stays |
| `--github-user`, `--repo-name` | Your fork's GitHub URL in section 6 | Placeholders stay |

- `--dry-run` (or `--stdout`) prints the result and writes nothing.
- The serial is masked in all output; only `fork.md` itself has the full value.
- It refuses to write if git does not ignore `fork.md`, or if `fork.md` already exists. `--force`
  replaces an existing one after copying it to `artifacts/fork-backups/`.
- The `template-only` blocks in this file are left out of `fork.md`. If you add an uppercase
  placeholder here, add it to `PLACEHOLDERS` in the script too; the unit tests check this.

<!-- template-only:end -->
Read [README.md](README.md) for the current LuminusOS status table, [AGENTS.md](AGENTS.md) for agent
rules, and the topic docs under [docs/](docs/) for evidence and implementation details.

---

## 0. This headset and workspace

| Item | Value |
|---|---|
| Workspace | `<WORKSPACE>` |
| Headset serial | `<SERIAL>` |
| Codename | `<CODENAME>` |
| Stock OS on this headset | `<STOCK_BUILD>` |
| `adb` / `fastboot` directory | `<PLATFORM_TOOLS>` |

Current state (update by hand after every device session):

- Running now (stock or GSI) and installed DSU image: not recorded
- Controller firmware guard and v71 Settings disabled on the GSI (4.4): not recorded
- Changes made in this fork: not recorded
- Exact next step: not recorded

## 1. First 10 minutes (checklist for an LLM taking over)

- [ ] Read `fork.md` (local-only), `AGENTS.md`, `README.md`, then the doc for your task.
- [ ] Run offline checks from the repo root:
      `python -u -X utf8 hzos.py doctor` and `python -u -X utf8 hzos.py validate`.
- [ ] Check what the device is actually running before assuming state:
      `adb -s <SERIAL> shell getprop ro.build.fingerprint` (stock starts with `oculus/`; GSI does not).
- [ ] Confirm you are either the **single device operator** or strictly offline. No parallel
      `adb` / `fastboot` / Kugel use, no commits from subagents.
- [ ] For controller work, read [docs/CONTROLLER_TRACKING_PLAN.md](docs/CONTROLLER_TRACKING_PLAN.md)
      and apply every safety guard before starting CMS.
- [ ] Never commit `fork.md`, `artifacts/`, APKs, `.so`, images, OTA zips or controller dumps.

## 2. What the headset is

| Item | Value |
|---|---|
| Device | Meta Quest 2, codename `hollywood` |
| SoC | Snapdragon XR2 — **SM8250 `kona`** (not SM8150) |
| Display | 3664x1920 single panel shared by both eyes |
| Kernel | 4.19.325 built from Meta's `oculus-quest2-kernel-master` source |
| Stock OS at time of writing | Meta Horizon OS v2.10, build `52371960014100150`, Android 14 |
| v71 UI source | OTA build `51203760112800150` |
| Slot / bootloader | Active slot `a`; unlocked bootloader (`orange`); never relock |
| Root on stock | Kugel temporary root (TCP 4444 via `adb forward`), no persistent root |

**Boot vehicle.** A one-shot DSU install (`gsi_tool install` + `gsi_tool enable -s` on stock)
boots a raw ext4 GSI from `userdata_gsi`. A temporary `fastboot boot <diagnostic-boot.img>`
loads the compatibility ramdisk in RAM; nothing is flashed. First-stage init disables one-shot
DSU on the GSI boot, so a reboot returns to stock. The diagnostic wrapper has a fixed roughly
one-hour safety reboot timer. `misc` is the bootloader control block: never flash it; only clear
`misc[0:832]` if recovery is stuck, using a proven bcbfix RAM image. Never rename
`/metadata/gsi/dsu`.

**What lives where.** Stock Meta `vendor`, `odm`, `super` logical partitions and kernel modules
stay untouched. HZOS adds its system image (GSI) and staged userspace at `/data/local/tmp/hzxr`
on the GSI's `userdata_gsi`: patched v2.10 runtime libraries/daemons, compatibility shims,
HZOS Shell / FlatXr APKs, `hzlibs`, and CMSHeadset files. Stock OTA extractions, GSI/boot images,
APKs, and reference inputs are local-only under ignored `artifacts/`.

**Head tracking path.** `trackingservice` (`/odm/bin/trackingservice`) + vendor sensors HAL
(`vendor.oculus.hardware.sensors@1.0-service`) → `IDomainPowerGate/trackingserver` → shared
memory (`MemoryBroker`, e.g. `TS_HEAD_TRACKER_DEFAULT`) → v2.10 `VrRuntimeService` → OpenXR
client (FlatXr). On a still table the tracker can fall back to 3DoF; wear/move the headset.

**Controller tracking path.** Quest 2 Touch controllers (JEDI) use Meta's Pulsar 2.4 GHz radio —
not Android Bluetooth and not evdev. SyncBoss nRF52 keeps pairing slots; sensors HAL
`IControllerProvider` talks to it over SPI. `CMSHeadset` (`com.oculus.os.cm`,
`libcmsservice-headset.so`) publishes `OVRRemoteService` (`cm_wifi`, `cms_hmd_rpc`), follows
`IVrPowerManager/default`, and feeds `IControllerTrackingService` in `trackingservice`. Without
CMS tracking shows `Primary Remotes:` empty and the runtime logs `no controllers connected`.

**XR runtime and UI.** The stock v2.10 runtime runs on the GSI through staged shims
(`xr/stage.py`) and a patched VrDriver APK. FlatXr is our OpenXR client and XR window manager:
world-locked v71 Library/dock panel, floating dock, movable app windows (up to 4), gaze cursor,
Volume Down pointer and accessibility key filter. `hzxr.sh` controls everything on device.

## 3. Safety invariants (copy verbatim into your `fork.md`)

- Never flash `boot_a`, `boot_b`, `super`, or any test/GSI image to a permanent partition. Only
  one-shot DSU + temporary `fastboot boot`; keep slot `a`; never relock.
- Never write RPMB/RPMI, `misc`, `/persist` or modem partitions; never rename
  `/metadata/gsi/dsu`.
- Authentic auth/attestation only: no spoofing verified boot, forging certificates/properties,
  bypassing Meta/Google auth or DRM.
- **Before CMS ever loads:** `setprop persist.ovr.skipctrlfwupdate true` and verify it is `true`
  (CMS reads it once at library load). CMS can permanently reflash controller firmware.
- **Before v2.10 `OVRRemoteService` exists:** disable and force-stop the hosted v71 Settings
  (`pm disable-user --user 0 com.oculus.panelapp.settings`); v71 call numbers 9/20 would hit
  v2.10 `unpairDevice`/`checkForUpdate`.
- **Stop CMS immediately** on `Started firmware update pass`, `Updating controller firmware
  from`, or `Firmware update progress`. Kill only the CMS host.
- Do not fake controllers (`InjectionService`, `connectVirtualController`, fixed lists), set
  `persist.ovr.tracking.freepair`, alter secure pairing/auth, or commit controller IDs/serials.
- Write `dumpsys tracking` and power dumps to files before filtering; never pipe through an
  early-closing command. Keep controller dumps private.
- Display hygiene: stay-awake only while actively testing; finish with
  `svc power stayon false; input keyevent 223` and verify `mWakefulness=Asleep`.
- One USB owner at a time. Subagents/other workers are offline only (no `adb`, `fastboot`,
  Kugel) and must not commit.
- Never commit `fork.md`, `src/fork.md`, `artifacts/`, OTA zips, APKs, `.so`, images, dumps or
  third-party reference material; keep all proprietary blobs local-only and ignored.
- In PowerShell, avoid double quotes inside single-quoted `adb shell '...'` commands; use a
  pushed script for complex remote logic.

## 4. Runbook summary (details in `docs/`)

### 4.1 Offline build and checks

```powershell
python -u -X utf8 hzos.py validate
python -u -X utf8 xr\stage.py libs cms      # stage patched runtime libs + CMS files
python -u -X utf8 xr\stage.py tools         # build hzos-xr-tools.jar + hzxr.sh + seeds
python -u -X utf8 xr\stage.py               # or everything
```

### 4.2 Enter the GSI from stock (operator only)

```powershell
# On stock, via Kugel root:
#   export PATH=/system/bin:$PATH; rm -f /metadata/gsi/dsu/booted; gsi_tool enable -s; gsi_tool status
adb -s <SERIAL> reboot bootloader
fastboot -s <SERIAL> boot artifacts\boot\hzos-diagnostic-v137-apexflat.img
# Wait for sys.boot_completed=1 and a non-oculus fingerprint (about 25 s).
```

If the GSI is not installed in DSU, use the scripted safe path:

```powershell
python -u -X utf8 tools\device\install_gsi.py --image artifacts\gsi\hzos-gsi-test2.img
```

`fastboot boot` may report `FAILED (Status read failed (Too many links))` after handoff; wait
60–120 s and check `adb devices` instead of tight-loop retrying. A normal reboot from GSI returns
to stock; the ~1 hour wrapper timer also does.

### 4.3 Push and start XR

```powershell
adb -s <SERIAL> push artifacts\xr\stage\tools\.  /data/local/tmp/hzxr/tools/
adb -s <SERIAL> push artifacts\xr\stage\hzlibs\.  /data/local/tmp/hzxr/hzlibs/
adb -s <SERIAL> push artifacts\xr\stage\cms\.    /data/local/tmp/hzxr/cms/
# First boot / APK or public-library changes: install APKs, push system_ext/system_etc,
# run hzxr.sh install, then hzxr.sh restart (never reboot out of the GSI for this).
adb -s <SERIAL> shell sh /data/local/tmp/hzxr/tools/hzxr.sh start
adb -s <SERIAL> shell sh /data/local/tmp/hzxr/tools/hzxr.sh status
adb -s <SERIAL> shell sh /data/local/tmp/hzxr/tools/hzxr.sh client shell
```

### 4.4 Controller bring-up (guarded order; read `docs/CONTROLLER_TRACKING_PLAN.md`)

```sh
# On GSI, before CMS:
setprop persist.ovr.skipctrlfwupdate true
getprop persist.ovr.skipctrlfwupdate                          # must be true
pm disable-user --user 0 com.oculus.panelapp.settings
am force-stop com.oculus.panelapp.settings
pm list packages -d | grep panelapp.settings                 # must list it
pidof com.oculus.panelapp.settings                            # must be empty
sh /data/local/tmp/hzxr/tools/hzxr.sh start                   # runtime
sh /data/local/tmp/hzxr/tools/hzxr.sh power                   # IVrPowerManager (raw 1 awake / 3 asleep)
service check oculus.internal.power.IVrPowerManager/default   # found
sh /data/local/tmp/hzxr/tools/hzxr.sh cms                     # guarded CMS host
# Immediately watch cms.log + logcat for firmware-update lines; if seen:
#   sh /data/local/tmp/hzxr/tools/hzxr.sh cms stop
```

Good signs: `OVRRemoteService`, `cm_wifi`, `cms_hmd_rpc` found; `ControllerGlue: Enumerating
paired controllers`; `VrPowerManagerClient connected to service`; `Received power state from
VRPM`; controller entries under `Primary Remotes:` in a file-captured `dumpsys tracking`;
runtime `GetNewConnectedRemotesList ... remotes 2`; no `no controllers connected`. Pair under
stock Quest OS if controls are not paired; do not use the GSI pairing fallback unless necessary
and only with the firmware property guard verified.

Raw `IVrPowerManager` states: 1 MOUNTED, 2 UNMOUNTED, 3 STANDBY, 4 WAITING_FOR_SLEEP_MSG
(never delivered), 5 WARM_UP. `libsensorclientutils` maps raw 1/5 → RUNNING, 2 → STANDBY,
3 → SLEEP. Publish raw 1 while the display is interactive and raw 3 when asleep.

### 4.5 Cleanup

Stop CMS/power and the XR runtime when finished, remove private dumps from `/data/local/tmp`,
then put the display to sleep with `svc power stayon false; input keyevent 223` and verify
`mWakefulness=Asleep` from a file-based `dumpsys power`. Leave the firmware-guard property set
and the v71 Settings package disabled on the GSI; record that state in your `fork.md`.

## 5. Making your own fork

1. Create a new GitHub repository (or fork) and set it as your origin. Use fresh history if the source history contains device-specific data.
2. From the workspace root, create local-only fork.md from FORK_TEMPLATE.md with
   tools/bootstrap_fork.py, then fill in the current stock/GSI state, guard status, and what
   you changed in section 0.
   you changed in section 0.
3. Do not rename/remove the low-level shims or permissions until XR and tracking work on your
   fork. Bring up in order: boot → XR runtime/6DoF → Shell/UI/window manager → controller
   management/tracking → hand tracking/notifications/connectivity → authentic auth/attestation.
4. Update `README.md`, status tables, `docs/WORKSTREAMS.md` and manifest paths
   (`manifests/hzos.xml` remote/project paths if your checkout directory or repo name changes).
5. Keep `artifacts/` local. Verify `git status --short` has no unintended files before every
   commit; run `hzos.py validate` before committing.

## 6. Git quick reference

```powershell
git status --short --branch          # inspect first
git diff --stat                      # review edits
python -u -X utf8 hzos.py validate   # offline checks (no device access)
git add <explicit paths>             # never blind git add -A / git add .
git diff --cached --stat
git status --short                   # ensure no fork.md / artifacts / APK / .so staged
git commit -m "scope: summary"
git push origin main
```

- `fork.md` and `src/fork.md` are gitignored local-only briefs. **Never `git add -f` them.**
- `.gitignore` also excludes `artifacts/`, images, `.apk`, `.apex`, `.so` (outside the tiny legacy
  allow-list in `hzos.py validate`) and OTA/download caches. `hzos.py validate` fails if a
  tracked path ends in `fork.md` or introduces a forbidden binary artifact.
- Never print or commit access tokens. Let Git Credential Manager prompt for GitHub auth.
- Never force-push or rewrite pushed history without the user's explicit permission.
- To point at a new repo:

  ```powershell
  git remote add mine https://github.com/<you>/<custom-os>.git
  git push -u mine main
  # or replace origin once you own the workspace:
  git remote set-url origin https://github.com/<you>/<custom-os>.git
  ```

- If a fork has no local `fork.md` (it is not cloned because it is ignored), create one with
  `tools/bootstrap_fork.py`. Keep new fork-specific details out of tracked docs unless they contain no serials,
  tokens, private paths or proprietary material.

## 7. Current HZOS reference docs

- Overview/status: `README.md`, `docs/WORKSTREAMS.md`, `docs/ROADMAP.md`
- Boot/kernel/system: `docs/ARCHITECTURE.md`, `docs/KERNEL_BOOT.md`, `docs/IMAGE_SURGERY.md`,
  `docs/LEGACY_GSI_PORT.md`, `docs/ANDROID_BUILD.md`
- XR/UI: `docs/XR_BRINGUP.md`, `docs/XR_SHELL.md`, `docs/DOCK_XR_TRACKING.md`,
  `docs/MEMORYBROKER_FIX.md`, `docs/MEMORYBROKER_PERMS.md`, `docs/VRSHELL_RUNTIME.md`,
  `docs/APP_WINDOWS.md`, `docs/SETTINGS_APP.md`, `docs/APPS_PAGE.md`, `docs/QUEST_UI_REFERENCE.md`
- Tracking: `docs/TRACKING.md`, `docs/TRACKING_BRINGUP.md`, `docs/CONTROLLER_TRACKING_PLAN.md`,
  `docs/HAND_TRACKING_VROS.md`, `tracking/controller_diag.sh`
- Connectivity/identity: `docs/WIFI_BLUETOOTH.md`, `docs/IDENTITY.md`,
  `docs/AUTH_ATTESTATION_EXTRACTION.md`
