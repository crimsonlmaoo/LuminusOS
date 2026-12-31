# HZOS Android app windows

## Design

`ui/hzos-windows/` is a small clean-room launcher app for Android's existing freeform window manager. It opens the exported launcher activities from HZOS Calendar, Calculator, Notes, and Clock in freeform mode, with bounds chosen from the current display size. The pair button requests Calculator on the left and Calendar on the right.

The launch path uses `PackageManager.getLaunchIntentForPackage`, `ActivityOptions.setLaunchBounds(Rect)`, and the framework bundle key `android.activity.windowingMode=5`. The HZOS GSI's Android 14 WindowManager accepts that key from an ordinary app. The helper adds `NEW_TASK | MULTIPLE_TASK`, so repeated launches can create separate sample-app tasks.

Movement and interactive resizing use the standard AOSP freeform caption and window frame. The demo does not draw a fake title bar over the target app. It also does not need `SYSTEM_ALERT_WINDOW`, root, or a privileged task-control permission. ADB's `am task resize` is the root-free fallback for setting an exact position and size if caption gestures are missing or inconvenient. A normal app cannot resize arbitrary existing tasks through the public SDK.

The HZOS Shell front-end can make the same launch directly. It should resolve or name an exported app component, supply bounds in display pixels, and pass the freeform option:

```java
Intent launch = new Intent().setClassName(
        "org.hzos.apps.calculator",
        "org.hzos.testapps.DemoActivity");
launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_MULTIPLE_TASK);

ActivityOptions options = ActivityOptions.makeBasic();
options.setLaunchBounds(new Rect(left, top, right, bottom));
Bundle launchOptions = options.toBundle();
launchOptions.putInt("android.activity.windowingMode", 5);
context.startActivity(launch, launchOptions);
```

Bounds are display-space pixels. The WindowManager may clamp them, including the observed freeform minimum height of about 220 dp (about 292 px on the tested configuration). A permanent Shell UI should calculate bounds from current display/window metrics and leave room for the caption.

## Offline build

From the repo root:

```powershell
python -u -X utf8 ui\hzos-testapps\build.py
python -u -X utf8 ui\hzos-windows\build.py
```

The demo build uses the local Android SDK, `javac`, `d8`, `aapt2`, `zipalign`, and the existing HZOS debug key. It performs no network or device operations. It writes `artifacts\hzos-windows\hzos-windows-demo.apk` and `manifest.json`; these generated files are ignored. The builder checks the APK package/activity, resizable activity metadata, package visibility declarations, zip alignment, and APK signature.

## Parent-run headset test

No ADB, fastboot, USB, or headset access was used for this implementation. Run the following when the parent device-test lane has the headset available. The selected sample APKs can be built offline first as shown above.

```powershell
adb install -r -d --no-incremental artifacts\hzos-testapps\hzos-calculator.apk
adb install -r -d --no-incremental artifacts\hzos-testapps\hzos-calendar.apk
adb install -r -d --no-incremental artifacts\hzos-testapps\hzos-notes.apk
adb install -r -d --no-incremental artifacts\hzos-testapps\hzos-clock.apk
adb install -r -d --no-incremental artifacts\hzos-windows\hzos-windows-demo.apk

# Record these two current values first so they can be restored after the run.
adb shell settings get global enable_freeform_support
adb shell settings get global force_resizable_activities
adb shell settings put global enable_freeform_support 1
adb shell settings put global force_resizable_activities 1
adb shell wm size
adb shell am start -W -n org.hzos.windows/.WindowsActivity
```

Tap **Open Calculator + Calendar** in HZOS Windows. Confirm both sample apps appear at once, side by side, and have freeform captions/frames. Drag each caption to move it and drag an edge or corner to resize it. Check task mode and bounds:

```powershell
adb shell dumpsys activity activities | findstr /i /c:"Task{" /c:"org.hzos.apps.calculator" /c:"org.hzos.apps.calendar"
adb shell dumpsys window | findstr /i "org.hzos.apps.calculator org.hzos.apps.calendar"
```

For an ADB-only launch, the activities are exported. Launch them separately in freeform mode:

```powershell
adb shell am start -W --display 0 --windowingMode 5 -n org.hzos.apps.calculator/org.hzos.testapps.DemoActivity
adb shell am start -W --display 0 --windowingMode 5 -n org.hzos.apps.calendar/org.hzos.testapps.DemoActivity
```

Find each app's `Task{... #TASK_ID ... mode=freeform}` in `dumpsys activity activities`. With a logical `wm size` of 1832x960, these example commands place two windows side by side; replace 123 and 124 with the actual task IDs:

```powershell
adb shell am task resize 123 20 40 890 740
adb shell am task resize 124 910 40 1780 740
```

Use coordinates within the display size reported by `wm size` if it differs. The `am start --bounds` option is not supported on this build; launch with `--windowingMode 5` and then size or move the task with `am task resize`. The in-app helper's `ActivityOptions.setLaunchBounds` path supplies bounds directly.

After the test, restore the recorded global settings values. If either was originally unset, delete that setting instead of writing a value:

```powershell
adb shell settings delete global enable_freeform_support
adb shell settings delete global force_resizable_activities
```

Replace those cleanup commands with `settings put` and the recorded values when the settings were set before the test.

## Current status and risks

- **Offline verified:** the demo APK builds, is signed/aligned, and has the expected exported launcher activity, freeform-ready manifest, and package queries.
- **Not yet verified on the headset:** install, pair launches, side-by-side bounds, caption drag, and edge/corner resize. The parent device-test run owns these checks.
- The demo depends on the GSI freeform settings and Android caption/frame behavior. If the GSI exposes freeform tasks without interactive caption controls, `am task resize` can still set bounds, but an app-side global drag/resize overlay would need a separately designed, user-granted overlay path.
- Android freeform windows remain ordinary 2D Android task surfaces. Stereo placement, per-eye composition, depth, controller ray interaction, focus behavior, and v71 Library panel routing are outside this helper.
- This APK is debug-signed for local testing. It is not an image-integrated or platform-signed system component.


## Device verification (2026-12-30, parent, headset GSI)

- `artifacts/hzos-windows/hzos-windows-demo.apk` (sha256 2b040d95...) installed; `org.hzos.windows/.WindowsActivity`
  renders (evidence/hzos-windows-demo-launcher.png).
- Tapping "Open Calculator + Calendar" opened BOTH HZOS sample apps as Android freeform tasks side by side:
  `Task{... #171 org.hzos.apps.calculator ... mode=freeform}` and `Task{... #172 org.hzos.apps.calendar ...
  mode=freeform}` with bounds Rect(1840, 27 - 3637, 773) for Calendar; each window has its own freeform caption
  (back, title, minimize/maximize/close). Screenshot: evidence/hzos-windows-freeform-two-apps.png.
- Moving/resizing via adb: `am task resize 172 2000 500 3500 1500` moved AND resized the Calendar freeform task
  (mBounds Rect(2000, 500 - 3500, 1500)); Calculator stayed in its own task.
- Not verified: dragging a freeform caption by touch. An `input swipe` starting at y=28 hit the status-bar gesture
  area and opened the Android notification shade/quick settings instead of dragging; a later attempt was inconclusive
  because BACK presses had closed the windows first. The AOSP freeform caption is present, so caption drag is
  expected to work with a swipe that starts inside the caption (not in the top status-bar edge); the demo's own
  "Open ..." buttons and shell-side ActivityOptions (windowingMode=5 + launchBounds) are the reliable parts now.
- After the test the demo/notification shade was dismissed, HOME (HZOS Shell) restored, display put back to sleep.
