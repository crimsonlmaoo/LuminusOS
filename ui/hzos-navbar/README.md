# HZOS v71 Navigator bar

This module builds a freeform-ready APK from the real Quest 2 v71 `LibraryPanelApp.apk`. It does not reproduce the bar or add UI resources. The build only changes the binary manifest, applies the already-required Android 14 compatibility edits, and re-signs for local testing.

## Build

From `$env:LUMINUSOS_ROOT` in PowerShell:

```powershell
python -u -X utf8 ui\hzos-navbar\build.py
```

The input is pinned to `artifacts\v71-ui\51203760112800150\files\system_ext\priv-app\LibraryPanelApp\LibraryPanelApp.apk` by size and SHA-256. The current source is 10,760,655 bytes, version `71.0.0.588.685`, package `com.oculus.panelapp.library`, SHA-256 `fbb855e9d6d7ac27babd977488de3fbe00991657aa29d2903f6e5b6bb8f4317a`.

The build uses Android SDK build-tools 34.0.0 and the local HZOS debug keystore at `ui\hzos-shell\build\debug.keystore`. It writes the signed APK and intermediate files under ignored `artifacts\hzos-navbar\`. No Gradle downloads or network access are needed.

`build.py` checks that the package/activity and original 1794x82 preferred dimensions remain in the manifest, verifies alignment and signature, and compares all 557 non-manifest APK entries with the pinned v71 input. Resource and dex payloads are byte-identical to that v71 APK.

## Device setup and launch

These are parent-run commands for a later device test; this module does not use adb. The test assumes the v71 Oculus framework jar is already installed in the GSI, as it is for the existing panel APK test.

```powershell
adb install -r -d --no-incremental artifacts\hzos-navbar\LibraryPanelApp-v71-hzos-navbar.apk
adb shell settings put global enable_freeform_support 1
adb shell settings put global force_resizable_activities 1
adb shell cmd uimode night yes
adb shell wm size
adb shell am force-stop com.oculus.panelapp.library
```

Use a centered 1794x82 bounds rectangle in the coordinates printed by `wm size`:

```powershell
# For wm size 1832x960:
adb shell am start -W --display 0 --windowingMode 5 --bounds 19,0,1813,82 -n com.oculus.panelapp.library/com.oculus.navigator.app.SystemBarActivity

# For wm size 3664x1920:
adb shell am start -W --display 0 --windowingMode 5 --bounds 935,0,2729,82 -n com.oculus.panelapp.library/com.oculus.navigator.app.SystemBarActivity
```

The original manifest also advertises `defaultWidth=1794px` and `defaultHeight=82px`; explicit bounds remove ambiguity during the first device test. Windowing mode `5` is Android's freeform mode.

Capture and inspect the result:

```powershell
adb shell dumpsys activity activities | findstr /i "SystemBarActivity"
adb shell input tap 880 41
adb shell screencap -p /sdcard/hzos-navbar-test.png
adb pull /sdcard/hzos-navbar-test.png artifacts\hzos-navbar\device-test.png
adb shell rm /sdcard/hzos-navbar-test.png
```

For a 3664-wide `wm size`, use `adb shell input tap 1760 41` for the same center app-grid position. The app-grid action can be a no-op without the v71 shell services; the tap should still reach the Navigator activity without crashing it. The expected screenshot has a narrow v71 strip at the top with the underlying HZOS Shell visible through the rest of the display, the v71 dark palette, and legible left, center, and right icon groups. It should not show the stretched full-height gray task from the current screenshot.

To close the test activity, press Back or run `adb shell am force-stop com.oculus.panelapp.library`. Restore the test system's prior freeform and night-mode values after testing; `cmd uimode night no` returns to light mode.

## Shell integration

HZOS Shell can launch the exported component with an explicit intent and `ActivityOptions.setLaunchBounds(new Rect(left, 0, right, 82))` after freeform support is enabled. `SystemBarActivity` is `singleInstance`, so Android keeps it in its own task. For deterministic bring-up, the adb `am start --windowingMode 5 --bounds ...` command above is the reference. A Shell-driven `ActivityOptions` launch should be verified on the GSI because the public API carries bounds but not an explicit windowing-mode constant.

The original activity has no HZOS show/hide broadcast contract. Hide it with Back/`finish()`; if Shell launches it for result, it can request closure with `finishActivity(requestCode)`. During adb debugging, `am force-stop` is the reliable close command.

See [docs/V71_NAVBAR.md](../../docs/V71_NAVBAR.md) for evidence, tradeoffs, and test status.