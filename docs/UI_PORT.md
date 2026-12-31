# V70 UI port and HZOS Shell

## Release findings and target selection

The Quest 2 (`hollywood`) did not receive a v70 release. The Quest 2 catalog goes from v69
(build `51093690179300150`) to v71 (build `51203760112800150`); v70 was released for Quest 3 / 3S.
Do not wait for a Quest 2 v70 OTA. The default historical target in
[`component-map.json`](../ui/port/component-map.json) is therefore Quest 2 v71. The current stock
build `52371960014100150` (Horizon OS 2.10.0, Android 14) is the alternate target for present-day
assets and service compatibility.

The “streamlined Navigator / Theater environment” PTC description belongs to Horizon OS 2.10,
not Quest 2 v70. “V70 UI” is retained as the workstream name, but all extraction tools accept any
provided OTA root, v71/v69/current partition image, or APK directory. The OTA workstream owns
downloads and extraction; this workstream does not fetch an OTA.

The handoff brief lists these stock UI or UI-adjacent packages: `com.oculus.vrshell`,
`com.oculus.vrguardianservice`, `com.oculus.os.vrlockscreen`, `com.oculus.metacam`,
`com.oculus.horizon`, `com.oculus.systemdriver`, `com.oculus.vrruntimeservice`,
`horizon.platform.providers`, and `trackingfidelityservice`. The handoff also places UI files
under `system_ext`, `odm`, and `product`. The inventory tool records package manifests and
permissions when the manifest can be decoded; it does not treat every stock package as a UI
component.

## Component map

| Component | Route | Port decision |
|---|---|---|
| `com.oculus.vrshell` | HZOS Shell as panel host | `org.hzos.shell` takes VrShell's place as host and shows the real v71 Library, Settings and Quick settings panels; do not port the stock APK. |
| `com.oculus.vrruntimeservice` | HorizonCompat | Keep runtime and compositor access behind the device compatibility layer. |
| `com.oculus.systemdriver` | HorizonCompat | Keep hardware-facing services out of the app process. |
| `com.oculus.vrguardianservice` | HorizonCompat | Keep boundary/safety state with the authentic device service. |
| `com.oculus.os.vrlockscreen` | Android platform + HorizonCompat | Keep lockscreen policy and Gatekeeper authentication in platform services. |
| `com.oculus.horizon` | HorizonCompat | Keep normal account service integration in the platform layer. |
| `com.oculus.metacam` | HorizonCompat / AOSP app fallback | Keep camera access and privacy indicators behind platform permissions. |
| `trackingfidelityservice` | HorizonCompat | Expose tracking state through platform APIs; the shell does not read vendor memory. |
| `com.android.systemui` | AOSP SystemUI + resource overlay | Keep status, permission, and navigation behavior in Android. Use overlays only when target resources are stable. |
| `com.android.settings` | AOSP Settings | Shell buttons launch regular Settings activities. |

The machine-readable map includes the rationale and target profiles. Unknown UI packages are
reported for manual review rather than silently assigned to a route.

## HZOS Shell

HZOS Shell 0.4 ([`ui/hzos-shell`](../ui/hzos-shell/README.md)) shows the real v71 Library panel as home, with the real v71
Settings and Quick settings panels and the genuine v71 AnytimeUI Navigator dock as a persistent bottom bar. The earlier
HZOS-drawn "Your space" grid, settings panels and WebView placeholder are gone. The app is plain Java on Android
framework APIs, targets API 34 and has a minimum API level of 29.

HZOS Shell supplies what VrShell supplies on stock v71: a surface, the pointer and a control socket. The v71 apps draw
themselves in their own processes. The protocol, compatibility patches, test steps and verification status are in
[V71_SHELL_HOST.md](V71_SHELL_HOST.md). The Library and settings panels have headset results; the Anytime standalone host
has rendered the dock on the headset. Shell 0.4 stereo integration remains an offline build until the parent tests it.

HZOS keeps a switcher strip, recovery card and plain Android app list for fallback. The strip is hidden after the Anytime
service produces a visible frame; a bind, configure or first-frame failure leaves it available and retries the dock.

## Inventory and extraction workflow

`ui/tools/ui_inventory.py` scans an extracted OTA root, an APK directory or single APK, and raw
or sparse ext4 partition images when `debugfs` is available (plus `simg2img` for sparse images).
For each UI-relevant APK or overlay it records the path, package, target package, permissions,
activities, SDK levels, and manifest parse method when available. It also indexes bootanimations,
fonts, UI images, and UI audio. Binary manifests are decoded with `apkanalyzer` or `aapt2` when
those tools are installed; the scanner still emits a record if no manifest decoder is available.
For a `super.img`, first use the OTA extraction workflow to split logical partitions, then scan
the extracted root or partition images.

Example with an OTA workstream output:

```powershell
python -u -X utf8 ui\tools\ui_inventory.py $env:LUMINUSOS_ROOT\artifacts\ota\extracted\quest2-v71 `
  --output $env:LUMINUSOS_ROOT\artifacts\ui-port\quest2-v71\inventory.json
python -u -X utf8 ui\port\extract_ui_assets.py `
  --inventory $env:LUMINUSOS_ROOT\artifacts\ui-port\quest2-v71\inventory.json `
  --target quest2-v71
```

Or scan the extracted root directly:

```powershell
python -u -X utf8 ui\port\extract_ui_assets.py `
  --root $env:LUMINUSOS_ROOT\artifacts\ota\extracted\quest2-v71 `
  --target quest2-v71
```

The extraction script writes its component report and staged static assets to ignored
`artifacts/ui-port/<target>/`. It never stages APKs or native libraries. Audio is inventory-only
unless `--include-audio` is set. Staging is for local analysis; review asset licensing and
provenance before adding any asset to a distributable build.

## Phased port plan

1. **Inventory:** feed v71 when available and current 2.10 as an alternate through the same
   scanner; compare package manifests, permissions, overlays, and UI asset paths.
2. **Shell behavior:** build the shell and validate the launcher, panels, focus/keyboard navigation,
   and standard Settings hand-off in an AOSP development environment.
3. **Platform integration:** coordinate with HorizonCompat and identity workstreams for runtime,
   tracking, guardian, camera, and normal account/lockscreen service integration. Do not put
   privileged service credentials or vendor calls in the shell app.
4. **Visual refinement:** use inventory results to identify layouts and design behavior, then
   reproduce the needed assets or create HZOS-owned equivalents. Apply resource overlays only
   where resource names are stable and platform signing permits them.
5. **XR surfaces:** move the hosted panels to compositor layers only after a supported VR runtime
   and surface lifecycle API are available.
6. **Device validation:** after the user authorizes device testing, validate the system image,
   launcher registration, runtime surfaces, safety UI, controller focus, and process recovery.

## Risks and limits

- **2D versus VR surfaces:** the app is a conventional Android activity that draws each hosted panel
  once per eye in its own window. It does not create a stereo environment, floating compositor layer,
  passthrough window, or 6DoF anchored surface. Those require integration with the VR runtime/compositor.
- **System permissions:** the app cannot toggle radios, change secure settings, hide system bars
  over other apps, or use protected Meta services by itself. Hosted v71 panels have the same limits;
  image-level replacements and overlays need the appropriate platform signing and permissions.
- **Runtime availability:** immersive flags only affect Android's ordinary window. A real VR home
  needs the vendor runtime and the services identified by the HorizonCompat workstream.
- **Asset and app licensing:** Meta APKs and resources remain outside tracked paths. The scanner
  stores only inventory metadata in its JSON output. Extracted asset files go to ignored local
  artifacts and need provenance/licensing review before any redistribution.
- **Version differences:** v71 is Android 12 while current stock is Android 14. Package paths,
  manifest permissions, resource IDs, and overlay targets can change. Inventory output is
  version-specific; the component map is the stable routing guide.
- **Signing:** debug APK signing is for local build validation. A production default home and any
  privileged integrations require image-level signing and configuration.

## Later device-test plan

The panel-host test steps are in [V71_SHELL_HOST.md](V71_SHELL_HOST.md#test-on-the-headset). The wider plan is:

1. Build and verify the APK and integrate it into a disposable AOSP/LineageOS test image.
2. Confirm the HOME role and launcher discovery on an emulator or other approved AOSP target.
3. On Quest 2, check immersive display behavior, touch/controller focus, app launch/return, and the
   lifecycle of the hosted v71 panels.
4. With the supported VR runtime present, validate compositor-backed 2D surfaces, reprojection,
   orientation, Guardian transitions, tracking loss/recovery, thermal behavior, and app restart.
5. Check lockscreen and account flows through platform-owned services, including authentic
   hardware-backed credential behavior; do not bypass those flows.

Earlier HZOS Shell 0.3 ran on the headset. Version 0.4 has been built and verified offline; its Anytime stereo
integration still needs the parent's device test.

## Local v71 Shell assets

Almost all v71 artwork now comes from the hosted apps themselves. The build adds four files from the ignored local
extraction `artifacts/v71-ui/51203760112800150/`, and refuses an extraction of any other build. `HZOS_V71_UI_ROOT` can
point to another copy of the same build.

| Shell use | v71 source |
|---|---|
| Backdrop | `system_ext/priv-app/ShellEnv/ShellEnv.apk` (`assets/skybox1.jpg`) |
| Button press, panel shown, panel hidden | `system_ext/priv-app/VrShell/VrShell.apk` (`assets/audio/shell_ui_button_general.ogg`, `shell_ui_show.ogg`, `shell_ui_hide.ogg`) |

The strip's icons are read at run time from the installed v71 Library. Missing files leave a plain backdrop, no icons or
silence. Staged files and the APK stay under the ignored `ui/hzos-shell/build/` directory.
