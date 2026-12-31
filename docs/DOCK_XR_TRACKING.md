# XR access from the v71 dock and Library

## Changes

The hosted Library's local PackageManager provider now queries three launch surfaces: Android
`CATEGORY_LAUNCHER`, Quest's `com.oculus.intent.category.VR`, and `com.oculus.vrshell.SHELL_MAIN`.
The Quest VR query makes OpenXR apps such as `com.hzos.flatxr` eligible for the v71 Applications list
even when their activity does not declare an Android launcher category. HZOS sample apps and HZOS
Windows remain included through their launcher activities or `SHELL_MAIN` services. Unknown Sources
continues to use v71's PackageManager scan.

> Update (XR shell): the **HZOS XR** pill now launches FlatXr in **shell** mode
> (`world=true` + `shell=true`), which renders HZOS Shell + the v71 dock + Library as a
> world-locked stereo panel in the OpenXR compositor instead of the 3-card test card. The
> Library's `HZOS Flat XR` tile still opens the world-locked test cards. See
> `docs/XR_SHELL.md`.

HZOS Shell adds a small **HZOS XR** shortcut centered just above the visible v71 dock crop. It is
shown in both eye panes only while the real Anytime dock is visible. Its position follows the dock's
reported crop and keeps an 8 dp gap, so it does not cover the v71 bar or its data-dependent pinned
app slots. The shortcut submits the same component-shaped `launch` request that a v71 tile sends.
Shell's existing app launch path opens `com.hzos.flatxr/.FlatXrActivity` and adds the boolean
`world=true` extra for Flat XR launches from either the dock or Library.

The SystemUX source and patch set did not need changes. The dynamic app slots depend on v71 pinning
data and external providers, so the fixed HZOS shortcut lives in Shell beside the dock surface.
There is no Shell-readable tracking-state signal to display offline. The XR shortcut launches the
world-locked Flat XR test client; it does not report tracker readiness.

## Build and offline results

Run from `$env:LUMINUSOS_ROOT`:

```powershell
python -u -X utf8 ui\hzos-panel-host\build.py --target library
python -u -X utf8 ui\hzos-shell\build.py
python -u -X utf8 -m unittest discover -s ui\hzos-panel-host\tests -p "test_*.py" -v
python -u -X utf8 -m unittest discover -s ui\hzos-shell\tests -p "test_*.py" -v
python -u -X utf8 hzos.py validate
```

The panel-host manifest at `artifacts\hzos-panel-host\build-manifest.json` records the pinned
Library source, changed entries, and output SHA-256.

| APK | SHA-256 |
| --- | --- |
| `ui\hzos-shell\build\hzos-shell-debug.apk` | `9eac40cabfd9d67254a20378150ffc97ca9dcf83918bf5486bcaba221bf7d8cb` |
| `artifacts\hzos-panel-host\LibraryPanelApp-v71-hosted.apk` | `0b4737c8470fc537ae8be8b21d7c3cc4f88d0b8858592b1f5a6832c313746a69` |
| Reused `artifacts\hzos-anytime\SystemUX-v71-hosted.apk` | `ca7b55d05c65d6e2aa02326df196ac0cb303923584cf2f51fef07ed84dcf7a9a` |

Offline verification passed: Shell tests (3), panel-host tests (10), and `hzos.py validate`
(all 11 test directories).

## Parent headset test

The parent can run this after the offline builds. No USB or headset command was run by this task.
The Shell APK must be installed first so it owns `org.hzos.permission.HOST_V71_PANEL`; then install
the hosted panels and SystemUX with the same local debug key. The HZOS app packages are already
expected on the headset.

```powershell
adb root
adb shell setprop persist.oculus.guardian_disable 1
adb shell cmd uimode night yes
adb shell pm disable-user --user 0 com.oculus.vrshell

adb install -r -d --no-incremental ui\hzos-shell\build\hzos-shell-debug.apk
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\LibraryPanelApp-v71-hosted.apk
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\SettingsPanelApp-v71-hosted.apk
adb install -r -d -g --no-incremental artifacts\hzos-anytime\SystemUX-v71-hosted.apk

adb shell pm path com.hzos.flatxr
adb shell pm path org.hzos.windows
adb logcat -c
adb shell am force-stop com.oculus.panelapp.library
adb shell am force-stop com.oculus.systemux
adb shell am start -n org.hzos.shell/.ShellActivity
adb logcat -s HzosShell HzosPanel PanelAppClient ShellMessageHelper CppPanelService LibraryAppsOrchestrator LibraryFetcher AndroidRuntime
```

Check the following in order:

1. The real v71 Library and Navigator dock render in both eye panes. The **HZOS XR** shortcut sits
   just above the dock, centered in the empty space between the side controls.
2. Open **Applications** and confirm **HZOS Flat XR**, **HZOS Windows**, and the installed HZOS
   sample apps appear. Open **Unknown Sources** and confirm the sideloaded HZOS entries remain.
3. Tap **HZOS Flat XR** in Applications. It should start `com.hzos.flatxr/.FlatXrActivity` with the
   world-locked test card. The same route should work by tapping **HZOS XR** above the dock.
   `HzosShell` should log `launching HZOS Flat XR with world=true` for either entry.
4. Tap the v71 Library and Browser dock tiles to check their original launch routing still reaches
   Shell. If a destination app is absent, the existing Shell availability notice is expected.
5. Confirm there are no panel-service failures in `HzosPanel`, `PanelAppClient`,
   `ShellMessageHelper`, `CppPanelService`, or `AndroidRuntime` logs.

To inspect the foreground Activity after a launch:

```powershell
adb shell dumpsys activity activities | findstr /i "com.hzos.flatxr"
```

## Tracking and remaining device checks

The world-locked card launch is wired, but the current MemoryBroker permission failure for
non-runtime apps can still prevent Flat XR from mapping the runtime head-tracker region. That can
leave `xrLocateSpace` flags at `0x0` even when the app and dock launch work. The parent should record
the visual launch separately from 6DoF pose validation and continue using the existing XR bring-up
logs for the MemoryBroker permission error. Hand-tracking state and a Settings shortcut are not
surfaced by this change because their runtime behavior could not be verified offline.

## Device verification (2026-12-30, parent, headset on GSI)

Evidence: `evidence/hzos-dock-xr-shortcut.png` (dock + HZOS XR pill above it in both eye panes, real
v71 Library Applications page open), `evidence/hzos-apps-flatxr-tile.png` (Applications scrolled to
the `HZOS Flat XR` tile), `evidence/xr-dock-library-launch-log.txt`.

Clean GSI boot (no XR runtime, v71 daemons from init), after installing the rebuilt Shell and
hosted Library APKs and running the steps above:

- Shell logs `HzosShell: launching HZOS Flat XR with world=true`, ActivityTaskManager starts
  `com.hzos.flatxr/.FlatXrActivity (has extras)` and the app logs
  `world-locked LOCAL space` - both when tapping the **HZOS XR** pill above the dock (tap at
  `916 1735` on the 3664x1920 display) and when tapping the **HZOS Flat XR** label in the
  Applications grid after one swipe up (tap at `485 1027`; the grid shows HZOS Flat XR, HZOS
  Anytime host, SystemUX, Events, Settings, Files, Camera below the first two rows).
- Without the runtime, FlatXr then waits on BrokerRPC (expected); the launch routing itself is
  proven by the intent (`has extras`, `world=true`).

Coexistence with the v2.10 XR runtime (needed for real use) exposed and fixed one more blocker:

- `hzxr.sh start` replaces the v71 `PreferencesService` and `vrfocus` daemons with the v2.10
  ones. The hosted v71 SystemUX dock and the v71 Library panel then died with
  `SecurityException` in `IVrFocusService.registerVrTopActivityListener` / `getImmersiveApp`
  (the v2.10 `vrfocusserver` guards them with signature-level `horizonos.permission.*` checks
  the locally signed panels do not hold), so the dock vanished (`Navigator dock unavailable`).
  `xr/shim/vrfocus.cpp` -> `hzxr_vrfocus_shim.so`, preloaded into `hzxr_vrfocusserver` by
  `hzxr.sh start`, overrides `PermissionCache::checkCallingPermission(String16, int32*, int32*)`
  and allows only the v71 UI packages (`com.oculus.systemux`, `com.oculus.panelapp.*`,
  `org.hzos.shell`, `com.hzos.*`, `org.hzos.*`); every other caller goes to the real libbinder
  function. (The v71 panels' own `PreferencesService` calls still log `enforceInterface` warnings
  against the v2.10 service because the AIDL descriptor was renamed between releases; those
  exceptions are caught by PreferencesManagerInternal and do not stop the dock/Library.)
- With the shim, after `hzxr.sh start` (runtime `stock onCreate finished`) HZOS Shell renders the
  real v71 Library Applications page and the dock with the **HZOS XR** pill in both eye panes
  (`evidence/hzos-dock-library-with-runtime.png`), SystemUX and the Library panel stay alive, and
  both launch routes start FlatXr in world mode: `HzosShell: launching HZOS Flat XR with
  world=true`, `session state 5 (focused)`, `frame 0/300/600/900/1200 shouldRender=1
  xrEndFrame=0`, `head pose in LOCAL: result=0 flags=0xf ...` with changing position and
  quaternion while the headset is moved (the 6DoF MemoryBroker fix in `docs/XR_BRINGUP.md`), and
  zero `failed to remap` lines. Library tile path evidence:
  `evidence/hzos-apps-flatxr-tile-with-runtime.png` and
  `evidence/xr-dock-library-coexist-log.txt`.

Controller/tracking entry from the Shell: with the runtime up, `svc bluetooth enable` plus
`am start -n org.hzos.shell/.ShellActivity -a org.hzos.shell.action.OPEN_ROUTE --es route
systemux://settings/controllers` (what `tracking/enable_bluetooth_for_pairing.sh` does) opened the
hosted v71 Settings **Controllers** page (Bluetooth / Controllers / Keyboard / Mouse / Gamepad)
inside HZOS Shell while the HZOS XR pill stayed above the dock -
`evidence/hzos-controllers-panel-with-runtime.png`. Bluetooth reported `bluetooth_on=1`; no Touch
controller was physically paired in this test. Hand-mode request: after the split-scope seed, the
runtime logs `going to hand mode since no controllers connected` / `Setting pref store signal to
Hands expecting response from VROS` every 5 s; on a static table the tracker logs
`VioInitialization: Skipping: Device is static` (3DoF, trackingservice not yet on RuntimeIPC), so
hand enabling needs a worn/moved-headset test (see `docs/TRACKING_BRINGUP.md`).

Known limits after this round: after an XR session exits (`am force-stop com.hzos.flatxr`) the
v2.10 runtime's fullscreen presentation window stays on the Android display as a black,
touch-occluding window from uid 10185 until the runtime is restarted (`hzxr.sh stop; hzxr.sh
start`), so a real return-to-Shell flow needs a runtime-side dismissal. Hand tracking and
controllers are still disabled (see `docs/TRACKING_BRINGUP.md`); the HZOS XR pill launches the
world-locked FlatXr test client, not a tracker status indicator.
