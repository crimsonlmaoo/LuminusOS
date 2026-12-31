# v71 Navigator bar on the HZOS GSI

## Diagnosis

The test source is the Quest 2 v71 `LibraryPanelApp.apk` extracted from `system_ext.img` at:

`artifacts/v71-ui/51203760112800150/files/system_ext/priv-app/LibraryPanelApp/LibraryPanelApp.apk`

Its version is `71.0.0.588.685` (`versionCode=664595649`), size 10,760,655 bytes, SHA-256 `fbb855e9d6d7ac27babd977488de3fbe00991657aa29d2903f6e5b6bb8f4317a`. This is the v71 file, not the separate v2.10 LibraryPanelApp under `artifacts/v71-ui/52371960014100150`. The build script rejects any input that does not match the pinned v71 size and hash.

The original manifest declares `com.oculus.navigator.app.SystemBarActivity` as exported, `singleInstance`, and `MAIN`/`LAUNCHER`, with `android:layout` preferred dimensions of 1794x82 px. It does not mark the activity resizable. On this GSI, a normal launcher/`am start` launch creates an ordinary fullscreen task; the Horizon freeform panel manager that would normally consume the layout metadata is absent. The Compose row then sits in the middle of the full-height viewport. The requested dimensions only help when Android starts the activity in a resizable freeform task.

The existing offline decompile under ignored `artifacts/scratch/shell_host/LibraryPanelApp/` gives two more useful facts without adding Meta source to the tracked tree:

- `SystemBarActivity.onCreate` calls `setTheme(OCTheme.getThemeId(this))`, then sets the window background resource to the app's transparent color before installing `OCComposeRootView`.
- `OCTheme.getThemeId` tests `resources.configuration.uiMode & 0x30`. It returns `QdsPanelAppTheme.Light` when that value is `0x10`, and `QdsPanelAppTheme` (the v71 dark theme) otherwise. The prior device log reported `QDS Supplied Theme ID = QdsPanelAppTheme.Light, isLightMode = true`, so the GSI's current light UI mode explains the light-looking bar.

The screenshot's flat gray field therefore does not come from a hardcoded gray `windowBackground` in `SystemBarActivity`; the code explicitly makes that window background transparent. The standalone launch has no HZOS shell scene beneath it, so the gray field may be the underlying display/task surface. The corrected capture over HZOS Shell is the test that can establish whether any Compose content still paints beyond the 82 px strip.

## Chosen fix

`ui/hzos-navbar/build.py` starts from the pinned v71 APK, keeps its app code and all v71 resources intact, and makes these manifest compatibility edits:

1. Sets the four v71 `<uses-native-library>` declarations to optional so Android 14 does not reject libraries that are not public on the GSI.
2. Adds the optional `com.oculus.os.platform` shared-library request needed by the already-staged GSI framework jar.
3. Sets `android:resizeableActivity="true"` on `SystemBarActivity`; it preserves the original 1794x82 layout metadata.

The launch goes directly into Android freeform mode with explicit bounds. The GSI can enable its existing AOSP freeform path through the standard global developer settings; this needs no VR compositor, overlay permission, or system_server code. Run `cmd uimode night yes` before launching so the app's existing v71 `OCTheme.getThemeId` selects the dark QDS style. This is the stock v71 theme-selection path, not an HZOS color replacement.

The module deliberately leaves the Activity theme resource alone. The Activity calls `setTheme(OCTheme.getThemeId(...))` in `onCreate`, then explicitly makes its window background transparent. A manifest-only theme change would be replaced during Activity startup and would not supply freeform bounds.

## Alternatives considered

- **Theme or window-background rewrite:** rejected. The Activity sets its theme and transparent window background itself. This cannot make the task 1794x82 and can be overwritten by the app at runtime.
- **SYSTEM_ALERT_WINDOW overlay:** rejected for this pass. It needs a separate overlay lifecycle/permission and does not host the authentic Activity surface. It is a larger integration change than asking WindowManager for the Activity's declared freeform geometry.
- **New host APK:** not needed for first bring-up. Android shell commands can select windowing mode and bounds directly. HZOS Shell can later launch the exported activity with public `ActivityOptions.setLaunchBounds`; if that does not result in freeform on the GSI, the system shell command remains the deterministic fallback until a privileged controller is justified.
- **Global dark mode:** chosen for the test because the v71 code explicitly reads global `Configuration.uiMode` to select its dark or light QDS resource. For a permanent system image, HZOS should boot in dark UI mode; this change affects all apps on the test GSI and is not encoded into the APK.

## Build and integration

Build from `$env:LUMINUSOS_ROOT`:

```powershell
python -u -X utf8 ui\hzos-navbar\build.py
```

The output is ignored at `artifacts\hzos-navbar\LibraryPanelApp-v71-hzos-navbar.apk`, aligned and signed with the local HZOS debug key. All 557 non-manifest entries are compared against the pinned v71 source. The result uses the original v71 icon and label resources byte-for-byte; it does not use v2.10 UI assets.

The APK is suitable for data-app device validation. The build signs it with a local debug certificate, not Meta's key. A durable system image installation must use the project's intended system-app signing and placement; no signing or placement changes are made to HZOS Shell.

HZOS Shell can show the bar by launching the explicit component `com.oculus.panelapp.library/com.oculus.navigator.app.SystemBarActivity` with `ActivityOptions.setLaunchBounds(Rect(left, 0, right, 82))` after the global freeform setting is enabled. Because the Activity is `singleInstance`, it gets a separate task. Shell can close a launch-for-result with `finishActivity(requestCode)` or let the user press Back. The stock Activity does not include an HZOS-specific broadcast receiver, so there is no new broadcast contract in this patch. For adb bring-up, `am force-stop com.oculus.panelapp.library` closes it deterministically.

For the observed 1832x960 logical display, use centered bounds `19,0,1813,82`. If `wm size` reports 3664x1920, use `935,0,2729,82`. Both bounds are 1794x82, matching the v71 activity metadata. If WindowManager refuses mode 5 or clamps the height, capture `dumpsys activity activities`, `dumpsys window`, and logcat before changing the approach.

## Device test plan

No adb, fastboot, USB, or headset access was used for this implementation. Run these only after the headset is available:

```powershell
adb install -r -d --no-incremental artifacts\hzos-navbar\LibraryPanelApp-v71-hzos-navbar.apk
adb shell settings put global enable_freeform_support 1
adb shell settings put global force_resizable_activities 1
adb shell cmd uimode night yes
adb shell wm size
adb shell am force-stop com.oculus.panelapp.library
```

Then use the matching bounds command from the module README and verify the task/window bounds:

```powershell
adb shell dumpsys activity activities | findstr /i "SystemBarActivity"
adb shell dumpsys window | findstr /i "com.oculus.panelapp.library"
```

Tap the app-grid icon at the center group (`input tap 880 41` for width 1832 or `input tap 1760 41` for width 3664), then capture `adb shell screencap -p /sdcard/hzos-navbar-test.png
adb pull /sdcard/hzos-navbar-test.png artifacts\hzos-navbar\device-test.png
adb shell rm /sdcard/hzos-navbar-test.png`. A successful visual result is a transparent 1794x82 v71 bar at the top, with the HZOS Shell visible below it, the v71 dark palette, and its settings/network/battery, Meta/app-grid/people/cast, and avatar/bell/clock groups legible. A tap may not open a v71 Library panel until the missing VrShell services are available; it should not crash the Navigator Activity.

After testing, close the bar with Back or `adb shell am force-stop com.oculus.panelapp.library`. Restore the test image's prior freeform and night-mode settings; `adb shell cmd uimode night no` returns to light mode if that was its previous state.

## Verification and remaining risks

Verified offline:

- Source package/version/size/SHA-256 match the v71 extraction provenance.
- `aapt2` shows the patched activity remains `singleInstance`, retains 1794x82 defaults, and is resizable.
- `zipalign -c -p 4` and `apksigner verify --verbose` pass.
- 557 non-manifest APK entries are byte-identical to the v71 source, covering its dex, icons, text, and other resource payloads.
- The decompiled v71 Activity calls `OCTheme.getThemeId` and sets its window background to transparent; `OCTheme` selects the dark style from Android night-mode configuration.

Not verified until device test:

- The GSI's freeform developer settings and `am start --windowingMode 5` produce a true 1794x82 task.
- WindowManager places it at the intended top coordinates and the translucent app surface exposes HZOS Shell underneath.
- `cmd uimode night yes` changes this Activity to the logged v71 dark resource selection on the GSI.
- Actual tap routing and any Navigator actions that need absent Meta shell/services.

The debug key, freeform global settings, display coordinate convention, lack of app-specific hide intent, and ordinary Android window compositor behavior are the integration limits. No hardware/VR-specific panel layer is created by this module.