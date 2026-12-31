# Luminus XR Shell: Home, app windows, and legacy v71 surfaces

The native Luminus Home dashboard and dock are the default shell surfaces. An optional legacy route can host the real v71 Navigator dock and Library when compatible user-supplied Quest components are available. Both routes are rendered in XR by xr/flatxr (com.hzos.flatxr, shell mode). FlatXr is also the XR window manager: apps launched from HZOS Shell open as their own movable XR windows (each with a VirtualDisplay, GL swapchain, and title bar with grip and close button; up to four at once). The shell panel and dock remain separate. The HZOS frame (org.hzos.shell/.XrShellActivity, 1920x1080) is presented as two world-locked composition quads with their own GL swapchains and movable overlays.

## Shell surfaces

- Shell panel: Luminus Home by default, or the v71 Library/Settings panel in legacy mode. It occupies the established panel region (x=313, y=93, 1293x808), with a 44 px title/grab strip.
- Detached dock: Luminus dock by default, or the real v71 Anytime dock in legacy mode. It occupies the lower dock region and has its own handle strip.
- Both widgets are anchored in LOCAL space relative to the first roughly level head pose and can be grabbed and moved in XR.

## Procedural room underlay

The optional debug.luminus.xr.room=1 path draws a texture-free finite room as a stereo OpenXR projection layer. A GLES fragment shader intersects each eye ray with floor, ceiling, and wall planes, then shades wood planks, a framed night window, wall panels, and warm lamp accents. The eye pose is transformed into the room's yaw-aligned local frame, giving the scene 6DoF parallax. Projection dimensions are capped at 768 pixels per axis to limit background cost. This path does not need a Meta panorama or bundled texture.

Set debug.luminus.xr.room=0 to disable it. The older panorama path still uses the optional locally staged shell resource when debug.hzos.xr.env is enabled. This renderer is source-only and has not been compiled or viewed on a headset.
## Why per-widget swapchains (fix for clipped windows / sky under the viewer)

The previous build rendered the whole 1920x1080 frame into ONE GL swapchain and
submitted two quads with `subImage.imageRect.offset = (313,49)` / `(0,903)` sub-rects
from that shared swapchain. On the headset the runtime **ignores
`XrSwapchainSubImage.imageRect.offset`**: the panel quad sampled the top-left
1293x852 of the frame (the right/bottom of the v71 window was cut off) and the dock
quad sampled the top 1920x197 strip of the frame — the 2D canyon sky/environment —
floating under the viewer. Fixed by giving each widget its **own** swapchain sized to
its source rect (panel 1293x852, dock 1920x197), cropping the source in the fragment
shader via `uSrcRect` and sampling each swapchain with a full-image `imageRect`
(offset 0, extent = swapchain size). `debug.hzos.xr.shell_dump=1` now dumps both
widget textures (`flatxr_shell_panel.rgba` 1293x852, `flatxr_shell_dock.rgba`
1920x197); the old single-frame dump path is gone.

## Rendering data path

```
HZOS Shell UI (org.hzos.shell/.XrShellActivity, 1920x1080 on VirtualDisplay "HZOS XR shell")
   + v71 Navigator dock (SystemUX AnytimeUI) + v71 Library / Settings panels
        |  SurfaceFlinger composites the VirtualDisplay into a Java SurfaceTexture
        v
flatxr.cpp: updateTexImage() on the render thread -> EGLImage -> GL_TEXTURE_EXTERNAL_OES
        |  one fragment-shader pass per widget into its own GL swapchain:
        |    - uSrcRect crops the widget's sub-rect of the 1920x1080 shell frame
        |    - rounded-rect SDF masks corners (black outside on the opaque bg)
        |    - title bar / floating dock handle / grip pills / drag highlight
        |    - gaze dot at the ray hit's full-frame pixel
        v
XrCompositionLayerQuad[0] = panel swapchain (1293x852)  at widgets[0].pose, size 1.32x0.87 m
XrCompositionLayerQuad[1] = dock swapchain  (1920x197)  at widgets[1].pose, size 1.00x0.10 m
        |  world-locked in LOCAL, XR_EYE_VISIBILITY_BOTH
        v
v2.10 VrRuntimeService compositor -> both eyes (stereo)
```

- `FlatXrActivity` (`--ez shell true`): `new SurfaceTexture(false)` + `new Surface(shellTexture)`,
  `VirtualDisplay "HZOS XR shell"` 1920x1080 @200 dpi with `PUBLIC | OWN_CONTENT_ONLY | TRUSTED`
  (`TRUSTED` = `1 << 10`, signature `ADD_TRUSTED_DISPLAY` via platform key),
  `nativeSetShellTexture`, and starts `org.hzos.shell/.XrShellActivity` on the display
  with `ActivityOptions.makeBasic().setLaunchDisplayId(displayId)`.
- The Java SurfaceTexture is used because the runtime's own
  `xrCreateSwapchainAndroidSurfaceKHR` path resolves `ASurfaceTexture_*` to
  `libhzos.meta.so`'s older `SurfaceTexture::updateTexImage(long,long)` /
  `getCurrentBuffer(int*)` ABI that Android 14 does not export (stubbed by
  `xr/shim/xrshim.cpp`), which rendered the panel black.
- `createShellRenderer`: external OES texture, full-screen `samplerExternalOES` shader,
  `attachToGLContext(texName)` on the render thread. `drawShell` updates the texture,
  then for each widget acquires its swapchain image, races the shader with `uSrcRect` /
  `uWidgetSize` / `uCornerRadius` / overlays, draws a full-screen quad, releases it.
- Shader overlays (full-frame 1920x1080 coordinates):
  - panel title bar `(313,49)-(1606,93)` dark (blue while dragging) + rounded grip pill;
  - dock strip `(0,883)-(1920,927)` black with a rounded floating handle pill
    centered at (960, 905), blue while dragging; the dock bar's own top corner pixels
    are masked black (`roundedBox(px, (960,1077), (960,150), 24)`) so no canyon pixels
    leak behind the v71 bar's rounded top corners;
  - rounded widget-corner mask (panel 26 px, dock 72 px ≈ 64 dp pill radius) makes the
    outside black;
  - gaze dot: dark 17 px ring + 12 px core (white; blue when pressed/dragging).

## XR window manager: separate movable app windows

FlatXr (`com.hzos.flatxr`, shell mode) owns the XR window manager. The shell panel (widget 0),
the dock (widget 1) and up to `kMaxApps = 4` app windows (widgets `2 + slot`) are independent
world-locked quads; opening or closing an app never moves the shell or dock.

### Open routing (HZOS Shell -> FlatXr)

- `ShellActivity.start(Intent)` (`ui/hzos-shell/src/org/hzos/shell/ShellActivity.java`): when
  the shell runs in XR (`xrHost` set, i.e. `XrShellActivity` on FlatXr's VirtualDisplay) and the
  target is not FlatXr itself, it no longer calls `startActivity` on the shell display. It sends
  an explicit broadcast `com.hzos.flatxr.action.OPEN_WINDOW` to
  `com.hzos.flatxr/.WindowCommandReceiver` with extra `uri = intent.toUri(Intent.URI_INTENT_SCHEME)`
  and logs `HzosShell: xr window manager: open <Intent>`. In non-XR mode `start()` is unchanged.
- `WindowCommandReceiver` (manifest-registered, exported) forwards every command to
  `FlatXrActivity.onWindowCommand(Intent)`:
  - `OPEN_WINDOW` (`uri`) -> `Intent.parseUri(uri, URI_INTENT_SCHEME)` -> `openAppWindow(intent)`;
  - `CLOSE_WINDOW` (`slot` int) -> `closeAppWindow(slot)`;
  - `CLOSE_ALL_WINDOWS` -> `closeAllAppWindows()`.
- `openAppWindow(Intent)` picks the first free slot, then creates for that slot:
  `new SurfaceTexture(false)` (1280x800 buffer size `APP_WIDTH x APP_HEIGHT`), `new Surface(texture)`,
  and `DisplayManager.createVirtualDisplay("HZOS app " + slot, 1280, 800, APP_DENSITY=200, surface,
  PUBLIC | OWN_CONTENT_ONLY | VIRTUAL_DISPLAY_FLAG_TRUSTED)` (the trusted flag is `1 << 10`).
  It calls `nativeAddAppWindow(slot, texture, displayId)` and launches the activity with
  `FLAG_ACTIVITY_NEW_TASK | FLAG_ACTIVITY_MULTIPLE_TASK` + `ActivityOptions.makeBasic().setLaunchDisplayId(displayId)`.
  Logs: `opening app window slot=N pkg=... display=D launch=...`, native `app window N placed at (...) size 1.05x0.70 m`,
  `app window slot N active: display D, swapchain 1280x848, tex T`.
- Manifest additions: `android.permission.INJECT_EVENTS`, `FORCE_STOP_PACKAGES`, `WRITE_SECURE_SETTINGS`
  (all granted: FlatXr is platform-signed); queries for `org.hzos.shell`, MAIN/LAUNCHER and MAIN/VR
  intents (the MAIN/LAUNCHER query is also what makes `resolveActivity` see `com.android.settings`).

### Native app windows (`xr/flatxr/flatxr.cpp`)

- Constants: `kMaxApps = 4`, `kWidgetCount = 2 + kMaxApps`, app content `kAppW=1280 x kAppH=800`,
  `kAppTitleH=48`, frame `kAppFrameW=1280 x kAppFrameH=848`, `kAppWidthM=1.05` (height follows
  aspect, ~0.70 m), `kAppCloseZonePx=52` (rightmost 52 px of the title bar is the close button).
- `syncAppSlots()` runs on the render thread before hit testing: it consumes
  `addPending`/`removePending` flags set by `nativeAddAppWindow`/`nativeRemoveAppWindow`, creates
  the per-slot external texture + `createGlSwapchain(2 + i, kAppFrameW, kAppFrameH)` and marks
  `widgets[2 + i].active`; removal releases the GL objects and deactivates the widget.
- First window goes right of the shell panel: `app window 0 placed at (1.29, 0.02, -1.35)`; later
  slots alternate left / cascade in `placeAppWindow`.
- Rendering: `drawShell` calls `updateTexImage()` for the app's SurfaceTexture, then draws the
  slot with `appProgram`: content from the external OES texture below the 48 px title bar; the
  title bar is drawn by FlatXr with a grip pill and a circular X button (`uCloseHover` turns it
  red while hovered, `uDragging` highlights dragging).
- Each frame the shell loop appends every active widget as its own quad
  (`quads[quadCount++]`, `q.pose = g.widgets[i].pose`, `q.subImage.swapchain = g.swapchain[i]`,
  full `imageRect` offset 0, extent = widget size): 2 quads with only the shell, 3 with one app
  window, etc. `frame N, shouldRender=1, xrEndFrame=0, quads=3`.
- Gaze ray hit testing covers all active widgets; on an app window the press is routed to the
  close button (`close button on app window slot=N` -> `FlatXrActivity.onCloseAppWindow(slot)`),
  the title bar (drag: `grab app window` / `updateDrag` / `drop app window`), or app content.
- `debug.hzos.xr.app_cursor=slot,u,v` pins the gaze dot at UV (0..1) of app window `slot`'s
  1280x848 frame for tests (set on the title bar's right edge, e.g. `0,0.976,0.028`, to hit the X).

### Input into app windows

`onAppPointer(slot, action, x, y, downTime, eventTime)` (JNI `"(IIIIJJ)V"`) receives gaze pointer
events for app content (coordinates in the 1280x800 app display, title bar excluded):
- press shorter than `APP_HOLD_MS` (180 ms) = **tap**: one `/system/bin/input -d <displayId> tap x y`;
- held >= 180 ms or moved = **hold / drag**: `input -d <displayId> motionevent DOWN x y`, then
  `MOVE x y` while aiming, then `UP x y` on release.
Input runs on a single-thread executor (`execInput`), skipping `MOVE` in the log; logs are
`app pointer slot=0 action=0 x=640 y=461` and `app input tap 640 461 display=47 rc=0` or
`app input motionevent DOWN 640 461 display=47 rc=0`. `/system/bin/input` works from FlatXr's app
uid; the `-d <displayId>` option targets the app's own VirtualDisplay.

### Close and force-stop

Pressing Volume Down on the app window's X logs `close button on app window slot=0` ->
`close button clicked on app window slot=0` -> `closeAppWindow(slot)`: `nativeRemoveAppWindow`,
release VirtualDisplay/surface/texture, then `forceStopApp(pkg)` so the app process really dies
(not just its window).

`forceStopApp` uses **reflection on `ActivityManager`**, in this order:
1. `ActivityManager.class.getMethod("forceStopPackage", String.class).invoke(am, pkg)` — works
   because the manifest requests `FORCE_STOP_PACKAGES` and FlatXr is platform-signed
   (`granted=true`). Log: `force-stop <pkg> via ActivityManager.forceStopPackage`.
2. `forceStopPackageAsUser(String, int)` fallback with literal `0` (`UserHandle.myUserId()` is a
   hidden API and does not compile against the public SDK stubs).
3. Last resort `ProcessBuilder("/system/bin/cmd", "activity", "force-stop", pkg)`.

Why not the command line: `/system/bin/am` is a shell script that needs a shell `PATH` and fails
with `rc=255` from an app uid; `/system/bin/cmd activity` is native but the activity service
rejects app-uid callers — it returned `rc=255` with **no output** for `force-stop`, `--user 0`,
`-k` and even `get-current-user`, while `/system/bin/cmd package list packages` works
(`rc=0`). So an app cannot close other apps through `am`/`cmd activity`; the platform-signed
ActivityManager call is the supported path here.

### Global Volume Down key filter (`XrKeyService`)

With an app window focused on its own display, the shell activity no longer receives hardware
keys, so the focused-activity `dispatchKeyEvent` path is not enough. FlatXr registers
`com.hzos.flatxr.XrKeyService`, a minimal `AccessibilityService`:
- manifest: `<service android:name=".XrKeyService" android:permission="android.permission.BIND_ACCESSIBILITY_SERVICE">`
  with `<action android:name="android.accessibilityservice.AccessibilityService"/>` and
  `<meta-data android:name="android.accessibilityservice" android:resource="@xml/accessibility_service_config"/>`;
- `res/xml/accessibility_service_config.xml`: `android:accessibilityFlags="flagRequestFilterKeyEvents"`,
  `android:canRequestFilterKeyEvents="true"`, `typeWindowStateChanged`, `feedbackGeneric`;
- `onServiceConnected()` logs the service info (flags `0x20` = `FLAG_REQUEST_FILTER_KEY_EVENTS`,
  capabilities `0x8` = `CAPABILITY_CAN_FILTER_KEY_EVENTS`, events) and re-sets
  `FLAG_REQUEST_FILTER_KEY_EVENTS` via `setServiceInfo(info)`;
- `onKeyEvent(KeyEvent)` handles only `KEYCODE_VOLUME_DOWN` (logs `volume down action=0/1 repeat=0`),
  forwards press/release to `FlatXrActivity.onShellVolumeKey(boolean)` -> `nativeShellKeyDown/Up`,
  and returns `true` (consumed). Other keys pass through.
- FlatXr enables it itself with `WRITE_SECURE_SETTINGS`:
  `Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES = com.hzos.flatxr/com.hzos.flatxr.XrKeyService`,
  `ACCESSIBILITY_ENABLED = 1`, then `AccessibilityManager` binds it. Check on device with
  `settings get secure enabled_accessibility_services` and `dumpsys package com.hzos.flatxr`
  (`WRITE_SECURE_SETTINGS: granted=true`).
- Test with **real evdev** key events on `/dev/input/event0` (`qpnp_pon`, `KEY_VOLUMEDOWN` = 114):
  `sendevent /dev/input/event0 1 114 1; sendevent /dev/input/event0 0 0 0` for press and `... 1 114 0; ... 0 0 0`
  for release. The `input keyevent` tool injects above the accessibility filter and is **not**
  seen by `XrKeyService`; those injected events still show up in `dumpsys input` with
  `source=KEYBOARD`, `policyFlags=0x6b000000` (INJECTED|TRUSTED|...|PASS_TO_USER) and can reach
  the focused shell activity (`volume down pressed (shell focused)`).

### Base-project device evidence (Quest 2 serial omitted, one-shot DSU GSI + `hzxr.sh start`)

The historical observations in this section predate the LuminusOS gesture remapping and do
not verify its click, double-press volume, or hold-to-scroll behavior.

`test_window_manager.sh` on device, final APK:
- T1 `am broadcast -n com.hzos.flatxr/.WindowCommandReceiver -a com.hzos.flatxr.action.OPEN_WINDOW
  --es uri "intent:#Intent;component=org.hzos.apps.calculator/org.hzos.testapps.DemoActivity;end"`
  -> `opening app window slot=0 pkg=org.hzos.apps.calculator display=47`,
  `app window 0 placed at (1.29, 0.02, -1.35) size 1.05x0.70 m`,
  `app window slot 0 active: display 47, swapchain 1280x848, tex 8`, `quads=3`, calculator pid alive.
- T2 short hardware Volume Down on app content (`debug.hzos.xr.app_cursor=0,0.5,0.6`) ->
  `XrKeyService: volume down action=0` / `FlatXr: volume down pressed` ->
  `app pointer slot=0 action=0 x=640 y=461` / `action=1` -> `app input tap 640 461 display=47 rc=0`.
- T3 hold ~0.5 s -> `app input motionevent DOWN 640 461 display=47 rc=0` then
  `app input motionevent UP 640 461 display=47 rc=0`.
- T4 close button (`debug.hzos.xr.app_cursor=0,0.976,0.028`) -> `close button on app window slot=0` ->
  `closing app window slot=0 pkg=org.hzos.apps.calculator display=47` ->
  `force-stop org.hzos.apps.calculator via ActivityManager.forceStopPackage`; calculator pid empty,
  `quads=2`.
- T5 click the HZOS Calculator tile in the v71 Library (gaze `0.758,0.666` -> `x=1455 y=719`) ->
  `HzosShell: xr pointer action=0/1`, `HzosShell: xr window manager: open Intent { ... pkg=org.hzos.apps.calculator ... }`,
  `FlatXr: opening app window slot=0 pkg=org.hzos.apps.calculator display=48`, `app window slot 0 active`,
  `quads=3`, calculator pid present. Final activity dump: `XrShellActivity` on the shell display,
  calculator on its own display, `FlatXrActivity` on display 0.
- Android Settings in an XR window: `OPEN_WINDOW` with `uri="intent:#Intent;action=android.settings.SETTINGS;end"`
  -> `opening app window slot=0 pkg=com.android.settings display=54`, `START u0 {act=android.settings.SETTINGS ...
  cmp=com.android.settings/.homepage.SettingsHomepageActivity}` from uid 10186, `quads=3`;
  `CLOSE_ALL_WINDOWS` -> `closing app window slot=0 pkg=com.android.settings display=54` ->
  `force-stop com.android.settings via ActivityManager.forceStopPackage`, pid empty, `quads=2`.

### Rebuild / device caveats

- `xr/stage.py` `build_apk(..., res=...)` compiles `xr/flatxr/res` with `aapt2 compile` and passes
  the zip to `aapt2 link`; FlatXr dex sources are `FlatXrActivity`, `ShellKeyReceiver`,
  `WindowCommandReceiver`, `XrKeyService`.
- Reinstall **both** APKs after rebuilding: `artifacts/xr/stage/apks/FlatXr.apk` and
  `ui/hzos-shell/build/hzos-shell-debug.apk`. An older installed HZOS Shell without the
  `OPEN_WINDOW` string silently starts apps over the shell on the XR display; verify the installed
  base.apk dex contains `OPEN_WINDOW` / `xr window manager` (one `/data/local/tmp/hzos-shell-debug.apk`
  copy was once all zero bytes — always push fresh and check the size).
- `am force-stop com.hzos.flatxr` does not clear `pidof com.hzos.flatxr`: the enabled
  accessibility service causes the system to rebind `XrKeyService` and respawn the process
  (without `FlatXrActivity`). Tests/launch scripts must always `am start -n
  com.hzos.flatxr/.FlatXrActivity --ez shell true` and wait for the native
  `shell GL renderer ready` log instead of checking `pidof`.

## Gaze dot, Volume Down controls, movable widgets

- **Gaze dot**: every frame `xrLocateSpace(headSpace, view, predictedDisplayTime)` ->
  head forward ray intersected with both widget planes using each widget's full
  quaternion (panel yaw-only, dock yaw * pitch). Nearest hit gives widget UV -> full-frame
  pixel -> dot position (full-frame UV uniform). True stereo cursor on the aimed widget;
  hidden when the ray misses both.
- **Volume Down** (the focused shell route and global `XrKeyService` route share the
  `FlatXrActivity` gesture state machine):
  - one short press = **gaze click**, emitted after a 280 ms double-press window;
  - two short presses within 280 ms = **system volume down once**, with no gaze clicks;
  - holding for 360 ms starts a pointer press; moving the head then drags or scrolls content;
    holding on a title strip instead moves that XR widget;
  - Volume Up remains unchanged.
  The timing and system-volume mapping are new source changes and have not been built or
  verified on a headset in this LuminusOS snapshot.
- **Moving the widgets in XR**: hold Volume Down with the dot on a title strip
  (panel bar or dock handle) — **no touch is sent**; `beginDrag` grabs that widget, and
  while held `updateDrag` intersects the gaze ray with the widget plane (full quaternion
  axes) and slides the widget so the grabbed local point follows the ray (clamped
  +-1.6 m sideways, +-1.2 m up/down relative to grab start). Release drops it
  (`drop v71 shell` / `drop dock`). Dot turns blue and the strip highlights while
  dragging. Clicks keep mapping to the widget's own content pixels after moving.
- Touch delivery: `FlatXrActivity.onShellPointer` broadcasts
  `org.hzos.shell.action.XR_POINTER` (action/x/y/downTime/eventTime) to
  `org.hzos.shell.XrInputReceiver`; `XrShellActivity` (registered as `activeXrHost`)
  synthesises a `MotionEvent` and calls `decorView.dispatchTouchEvent` on the UI thread.
- `XrShellActivity` hides the **HZOS XR** dock pill (`xrHost`); the main-display dock
  pill routes through `launchFlatXrFromDock`/`openApp()` adding `world=true` +
  `shell=true`; `hzxr.sh client shell` starts FlatXr with `--ez shell true`; the
  Library's **HZOS Flat XR** tile still opens the world-locked test cards.

### Debug hooks

- `debug.hzos.xr.cursor=u,v` pins the gaze dot at a full-frame UV (0..1) (tests).
- `debug.hzos.xr.shell_dump=1` writes both widget textures once at frame 300:
  `/data/user/0/com.hzos.flatxr/cache/flatxr_shell_panel.rgba` (1293x852) and
  `flatxr_shell_dock.rgba` (1920x197), bottom-up RGBA.
- Every 300 frames per widget: `shell frame N widget W: WxH image I sample mean=..
  pixels_max=.. glError=0x0`.

## Secondary-display feature (needed for launching onto the VirtualDisplay)

Android 14 `TaskLaunchParamsModifier` asks
`ActivityTaskManagerService.mSupportsMultiDisplay` =
`PackageManager.hasSystemFeature(FEATURE_ACTIVITIES_ON_SECONDARY_DISPLAYS)`, read once at
service construction. Lineage's GSI does not ship
`android.software.activities_on_secondary_displays`, so `setLaunchDisplayId()` was
rerouted to display 0. `xr/stage.py` stages the feature XML; `hzxr.sh install` copies it
to `/data/local/hzos/multidisplay.xml` and creates an inline symlink
`/system/etc/permissions/android.software.activities_on_secondary_displays.xml ->
/data/local/hzos/multidisplay.xml` (the DSU system ext4 is full; new files become
0 bytes). A reboot (full DSU flow, not `stop; start`, because `apexd` is a disabled
one-shot) is needed; `pm list features | grep activities_on_secondary` then reports it.

### `public.libraries.txt` re-install fix

The old install stripped only the marker lines and duplicated the HZOS library block on
each run until the full ext4 truncated the file at 12288 bytes mid-line. `hzxr.sh
install` now rebuilds base lines + one HZOS block (awk drops lines whose first token is
a staged HZOS library); the device file is 53 lines / 1326 bytes.

## Base-project device evidence (Quest 2 serial omitted, GSI + `hzxr.sh start`)

The historical observations below describe the earlier HZOS implementation. They do not
verify the updated LuminusOS click/double-press/hold gesture mapping above.

- Shell launch: `virtual display id: 35 (shell)`, `launched .../.XrShellActivity on
  display 35`, `HzosShell: panes=1 display=1920x1080 panel=Rect(313, 93 - 1606, 901)
  dpi=202 xrHost=35`, two `xrCreateSwapchain: 0` + `xrEnumerateSwapchainImages: 0`,
  `shell GL renderer ready`, v71 Library + AnytimeUI visible.
- Composition: `frame N, shouldRender=1, xrEndFrame=0, quads=2`; widget logs
  `shell frame 300 widget 0: 1293x852 image 0 sample mean=239.0 pixels_max=255
  glError=0` and `widget 1: 1920x197 ... mean=163.0`; anchored sizes
  `panel ... 1.32x0.87 m | dock ... 1.00x0.10 m`; fallback poses logged while the
  headset rests face-down.
- Widget dumps (flipped to PNG as `evidence/xr-shell-panel-widget.png`,
  `evidence/xr-shell-dock-widget.png`): panel has rounded corners, dark title bar + grip
  pill + gaze dot; dock has black handle strip with floating rounded pill, rounded
  corners, no canyon pixels behind the bar; dock bar + all icons intact.
- Gaze dot: forced dot at UV (0.63, 0.70) rendered over the "HZOS Calculator" tile
  (`evidence/xr-shell-gaze-dot.png`); a tap there launched a v71 panel activity on the
  XR display (`ActivityTaskManager: START ... displayId=13`).
- Volume Down chain (logged end to end): `HzosShell: xr volume down pressed/released`
  -> `FlatXr: volume down pressed (gaze click)/released` -> `gaze pointer action=0/1`
  -> `HzosShell: xr pointer action=0/1`. Tap = one DOWN+UP; `--longpress` = DOWN,
  ~400 ms held, UP; double tap = two DOWN+UP pairs.
- Movable widgets: dot on panel title (UV `0.5,0.0657`) + hold -> `grab v71 shell
  (offset 0.00, 0.41 m from centre)` / `drop v71 shell`; dot on dock handle (UV
  `0.5,0.838`) -> `grab dock (offset 0.00, 0.04 m from centre)` / `drop dock`; normal
  tap at center still sends `gaze pointer action=0/1 x=960 y=540`.
- Power: `mWakefulness=Awake`, `svc power stayon true` while viewing.

Known limits: movement slides a widget in its own plane (no rotation/depth grab yet);
the title strips are FlatXr overlays (not part of the Android content); each launch
leaves the previous `XrShellActivity` task in the background; exiting FlatXr still
leaves the runtime's black presentation window until `hzxr.sh stop; hzxr.sh start`.
App windows (up to 4) can be moved by their title bar and closed with the X button, but
cannot be resized or rotated yet; app content input is gaze-pointer `input tap`/`motionevent`
(there is no text keyboard surface for them yet); closing an app window force-stops that
package on the device.
Controller tracking is not working yet: the runtime logs "no controllers connected" and
falls back to hand mode (which also times out); only a stub `Quest 2 Touch (stick-free)`
virtual input device is present — no Touch controller poses/buttons reach the runtime.
Hand tracking remains documented in `docs/HAND_TRACKING_VROS.md`.
