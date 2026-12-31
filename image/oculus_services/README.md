# Oculus v71 native services + VrShell system staging (HZOS)

Offline sources and tooling for the two Oculus Binder daemons that VrShell v71
expects on the Android 14 HZOS GSI, plus the shared compatibility shims and
the staging layout used for the live DSU experiments.

This directory is **offline-only**: nothing here talks to the headset. Device
flashing/booting stays with the parent workflow (`tools/device/`, see
`docs/IMAGE_SURGERY.md`). Background reading:

- `docs/OOCULUS_SERVICES.md` — v71 init/services/labels/dependency research.
- `docs/VRSHELL_RUNTIME.md` — VrShell runtime dependency map and current blocker.
- `docs/IMAGE_SURGERY.md` — how the DSU system_ext test image was modified.

## Files

| File | Purpose |
|---|---|
| `shim.cpp` → `libhzos_binder_compat.so` | `LD_PRELOAD` shim for both daemons. Supplies `android::PermissionController::getPackageForPid(int, String16&)` (removed from Android 14 `libbinder`, resolved from `/proc/<pid>/cmdline`) and a no-op `android::setVolumetricTokenForSession`. |
| `insights.cpp` → `libinsights.so` | Stub: `OVR::OS::Insights::isEventInVerification` returns false (only symbol `libhzos.meta.so` needs from it). |
| `reportstatsevent.cpp` → `libreportstatsevent.so` | Stub: `telemetry::reportClientAtom` no-op. |
| `epsclient.cpp` → `libepsclient.so` | Stub: `libhzos.meta.so` lists it as `DT_NEEDED` but calls no symbols. |
| `hzos-oculus.rc` | Init rc: creates `/data/oculus{,/settings,/preferences}`, starts `hzos_settingsserver` (class `core`, publishes `PreferencesService`) and `hzos_vrfocusserver` (class `late_start`, publishes `vrfocus`/`vrfocushelper`). Per-service `LD_LIBRARY_PATH`/`LD_PRELOAD` only — never export the preload globally. |
| `com.oculus.vrshell-hzos.xml` | Privapp allowlist for `com.oculus.vrshell` (adds `READ_PRIVILEGED_PHONE_STATE`, `INJECT_EVENTS`, `GET_DETAILED_TASKS` over the v71 stock list so `Build.getSerial()` and task queries work). |
| `build_shims.py` | Compiles the four shims with NDK clang++ (`aarch64-linux-android29`, `-nostdlib++`, only libc/libdl needed) into `artifacts/oculus-services/shim/`. |
| `stage_oculus_v71.py` | Reads the v71 partition images with the repository `Ext4Image` reader, combines them with the built shims, `ui/v71-port/build_vrshell_v71ui.py` outputs and the two tracked files above, and writes a staging mirror plus `stage_manifest.json` under `artifacts/oculus-services/stage/`. |

## Why the binaries live under `/system/system_ext/bin`

`ld.config.txt` maps `dir.system = /system/system_ext/bin` to the `[system]`
linker namespace that includes the APEX libraries (`libandroidicu`/`libicu`
etc.). Running the daemons straight from `hzos_oculus/bin` fails at
`dlopen`; the staging tree therefore keeps the real binaries in
`system_ext/hzos_oculus/bin/` and adds copies named `hzos_settingsserver` /
`hzos_vrfocusserver` in `system_ext/bin/` (init starts those names).

## Reproduce the staging tree offline

```powershell
# 1. Shims (needs ANDROID_NDK_HOME or newest NDK under the SDK)
python image/oculus_services/build_shims.py

# 2. Merged platform jar + VrShell-v71ui-resigned.apk (needs SDK build-tools, JDK, jars)
python ui/v71-port/build_vrshell_v71ui.py

# 3. Staging mirror + manifest
python image/oculus_services/stage_oculus_v71.py
```

All outputs stay under ignored `artifacts/`.

## Verification status (keep this honest)

- **On-device verified (DSU system_ext, parent session):**
  - `hzos_settingsserver` and `hzos_vrfocusserver` start via `hzos-oculus.rc`
    and stay running (`init.svc.*=running`), registered `PreferencesService`
    and `vrfocus`.
  - The shims in `image/oculus_services/*.cpp` were built with NDK
    `26.1.10909125`; the device copies under
    `/system/system_ext/hzos_oculus/lib64/` are that build. `build_shims.py`
    defaults to the newest installed NDK (`27.3.13750724` during authoring);
    the NDK 27 rebuild compiles cleanly but has **not** been re-deployed and
    exercised on the headset.
  - `VrShell-v71ui-resigned.apk` built by `ui/v71-port/build_vrshell_v71ui.py`
    with build-tools 36.0.0 is byte-identical in every content entry
    (`AndroidManifest.xml`, `classes*.dex`) to the build-tools 34.0.0 APK that
    was tested on the device; the only differences are signature/alignment
    envelope bytes. The device still holds the 34.0.0-signed APK.
- **Offline-verified only:**
  - `stage_oculus_v71.py` runs end-to-end against the v71 images and produces
    19 files (~103 MB) with `stage_manifest.json`.
  - `image/build_hzos_gsi.py` is **not yet wired** to consume this staging
    tree; the live DSU image was modified with ad-hoc push/remount scripts.
    Integrating it into the WSL `debugfs` builder is a remaining step.
- **Remaining blocker for VrShell:** VrShell now reaches the native
  `ShellAppBase` constructor, which crashes because `OsSdkLoader` cannot
  `dlopen("libossdk.oculus.so")` (`OSSDK module 'libossdk.oculus.so' not found`).
  That library is v71 `system_ext/lib64/libossdk.oculus.so` and pulls in the
  larger Oculus VR/tracking library closure; see `docs/VRSHELL_RUNTIME.md`.

## Device staging (parent only, summary)

The tested live layout under `/system/system_ext` and `/system/etc/init` is:

```
/system/system_ext/hzos_oculus/bin/{settingsserver,vrfocusserver}
/system/system_ext/hzos_oculus/lib64/*.so            (9 v71 libs + 4 shims)
/system/system_ext/bin/hzos_{settingsserver,vrfocusserver}
/system/system_ext/framework/com.oculus.os.platform.jar
/system/system_ext/priv-app/VrShell/VrShell.apk
/system/system_ext/etc/permissions/com.oculus.vrshell-hzos.xml
/system/etc/init/hzos-oculus.rc
```

After staging, VrShell also needs (per boot, because they are appops/deviceidle
state, not files): `dumpsys deviceidle whitelist +com.oculus.vrshell`,
`appops set com.oculus.vrshell RUN_IN_BACKGROUND allow`,
`appops set com.oculus.vrshell RUN_ANY_IN_BACKGROUND allow`,
`am set-standby-bucket com.oculus.vrshell active`. Without them its foreground
service start throws `BackgroundServiceStartNotAllowedException`. Details and
logcat evidence are in `docs/IMAGE_SURGERY.md`, `docs/OOCULUS_SERVICES.md` and
`docs/VRSHELL_RUNTIME.md`.
