# Hosting the real v71 panels in HZOS Shell

HZOS Shell 0.4 no longer draws its own home. Its home is the v71 Library app, running in its own process and drawing its
own views into a surface that HZOS Shell supplies. Settings and Quick settings work the same way.

- **[V]** verified in the v71 binaries or the GSI image
- **[E]** verified by running v71's native parser in an emulator on the PC
- **[D]** seen on the headset
- **[?]** needs the headset

**Status**

| Panel | Headset result |
| --- | --- |
| Library | Works in both eyes. Tabs switch, no crash [D] |
| Quick settings | Works in both eyes with the rebuilt Settings APK [D] |
| Settings | Works in both eyes with the rebuilt Settings APK [D] |
| Anytime dock | Standalone host renders the genuine v71 dock [D]; Shell stereo integration remains to be tested [?] |

HZOS Shell showed its recovery card after both crashes [D].

## What is installed

Everything comes from the Quest 2 v71 OTA `51203760112800150`, under
`artifacts\v71-ui\51203760112800150\files\system_ext\priv-app\`. The build scripts refuse any other source.

| APK | Version | Source SHA-256 | Output |
| --- | --- | --- | --- |
| `LibraryPanelApp` | 71.0.0.588.685 | `fbb855e9d6d7ac27babd977488de3fbe00991657aa29d2903f6e5b6bb8f4317a` | `artifacts\hzos-panel-host\LibraryPanelApp-v71-hosted.apk` |
| `SettingsPanelApp` | 9.0.0.627.532 | `db70fd0a5a8a2a3373a59fe0df9b6c616c5e0ad8c913986cd1b062d7566f6702` | `artifacts\hzos-panel-host\SettingsPanelApp-v71-hosted.apk` |
| `SystemUX` | 71.0.0.578.522 | `0ace71fd132366b140f006fd5a6d6839d8432be58283da5d945da93770ded7bf` | `artifacts\hzos-anytime\SystemUX-v71-hosted.apk` |
| HZOS Shell | 0.4 | HZOS code, plus one skybox from v71 `ShellEnv.apk` and three sounds from v71 `VrShell.apk` | `ui\hzos-shell\build\hzos-shell-debug.apk` (SHA-256 `7b1b9a39b8ddac2fa63b31388ea5446b1882fb19331dcecf19430479da47705b`) |

Output hashes and the exact patch list are written to `artifacts\hzos-panel-host\build-manifest.json`.

The hosted Library APK has the same package name as the Navigator bar build in `ui\hzos-navbar`, so only one can be
installed. It already includes that build's manifest change. **Install the hosted one instead of the navbar one.**

## Build

```powershell
python -u -X utf8 ui\hzos-shell\build.py        # first: creates the shared debug key
python -u -X utf8 ui\hzos-panel-host\build.py
python -u -X utf8 ui\hzos-anytime\build.py
python -u -X utf8 -m unittest discover -s ui\hzos-panel-host\tests -p "test_*.py" -v
```

## Test on the headset

Run as written; the order matters because HZOS Shell defines permissions the panels need.

```powershell
adb root
adb shell setprop persist.oculus.guardian_disable 1
adb shell cmd uimode night yes
adb shell pm disable-user --user 0 com.oculus.vrshell

adb install -r -d --no-incremental ui\hzos-shell\build\hzos-shell-debug.apk
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\LibraryPanelApp-v71-hosted.apk
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\SettingsPanelApp-v71-hosted.apk
adb install -r -d -g --no-incremental artifacts\hzos-anytime\SystemUX-v71-hosted.apk

adb logcat -c
adb shell am start -n org.hzos.shell/.ShellActivity
adb logcat -s HzosShell HzosPanel PanelAppClient ShellMessageHelper CppPanelService AndroidRuntime DEBUG
```

| Command | Why |
| --- | --- |
| `guardian_disable 1` | v71's Guardian client calls `abort()` when it cannot reach a Guardian service, and this image has none. With the property set it does not try [V]. The setting lives in the DSU's own `/data`, not in stock Horizon OS |
| `uimode night yes` | v71 panels pick dark or light from Android's night mode, see [Dark theme](#dark-theme) |
| `disable-user com.oculus.vrshell` | The Library binds a VrShell service for drag and drop. That would keep starting the crashing VrShell |

Pass for the Library:

1. Logcat shows `LIBRARY configure 3 ...`, `LIBRARY > layerResize #main 1427 892 ...`, then
   `LIBRARY > layerVisibility #main 1`.
2. Both halves of the display show the v71 Library: its own side navigation with **Apps** and **Unknown Sources**.
3. Clicking a tab switches it, and clicking an app under Unknown Sources opens that app.

Without Meta's content service (`com.oculus.ocms`) the Apps tab can only show v71's built-in system tiles. Unknown Sources
lists apps installed with `adb`. AOSP apps that are part of the image appear in neither; HZOS Shell's **Android apps**
button lists those.

Then test the other two panels, one at a time:

```powershell
adb shell am start -n org.hzos.shell/.ShellActivity -a org.hzos.shell.action.OPEN_ROUTE --es route systemux://settings
adb shell am start -n org.hzos.shell/.ShellActivity -a org.hzos.shell.action.OPEN_ROUTE --es route systemux://quick_settings
```

To retest only these two after the fix, HZOS Shell and the Library can stay as they are:

```powershell
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\SettingsPanelApp-v71-hosted.apk
adb shell am force-stop com.oculus.panelapp.settings
adb logcat -c
adb shell am start -n org.hzos.shell/.ShellActivity -a org.hzos.shell.action.OPEN_ROUTE --es route systemux://quick_settings
```

Pass for Quick settings: the panel shows its sliders and buttons, and the log has no `registerObserver` abort. Then open
`systemux://settings`. Pass for Settings: a grid of tiles (System, Wi-Fi, Storage, Security and so on). If either one
crashes again, the useful part of the log is `AndroidRuntime` or `DEBUG` up to the first `com.oculus` line.

### If it fails

HZOS Shell shows a card with the reason. The Library is retried three times (2, 5 and 15 seconds).

| Card or log | Meaning |
| --- | --- |
| `is not installed` / `Android refused the connection` | Wrong APK, or not signed with the HZOS Shell key |
| Native crash with `libsysux_common_guardianclient.so` | `persist.oculus.guardian_disable` is not `1` |
| `SecurityException` naming `READ_FOCUS_STATE` | The panel lacks the permission. Reinstall HZOS Shell, then the panel |
| `The panel stopped responding` | The panel's main thread is waiting for a service. Look for `Failed to connect to service NAME` |
| `INSTALL_FAILED_DUPLICATE_PERMISSION` | Another installed package, signed with a different key, already defines one of the permissions |
| `registerObserver: condition 'broker != nullptr' failed` | An old Settings build, or one made with `--keep-link` |
| `getPermissionFlags requires ...` while `SettingsService` is created | An old Settings build |
| `getPermissionFlags requires ...` or `LockscreenManager.lockStatus()` on a null object, after opening a page | Known limit of that page, see [Known gaps](#known-gaps) |
| `NoSuchMethodError` in Settings only | A hidden Android API is blocked. For diagnosis: `adb shell settings put global hidden_api_policy 1`, then force-stop the panel |

Undo:

```powershell
adb shell pm enable com.oculus.vrshell
adb shell cmd uimode night no
adb shell setprop persist.oculus.guardian_disable 0
adb shell settings delete global hidden_api_policy
```

## How a v71 panel is hosted

1. Bind the service with action `com.oculus.vrshell.SHELL_MAIN`. The result is a `Messenger` [V].
2. Send `what=2` with this Bundle [V]:

   | Key | Value |
   | --- | --- |
   | `panelSurface` | `Surface` for the `#main` layer |
   | `panelSurface:NAME` | One `Surface` per extra layer in the service's `layer_definition`. The Library needs `draggable` |
   | `panelServicePFD` | One end of an `AF_UNIX` stream socket pair, as in `libshell.so` |
   | `panelBundle` | Bundle of strings: `_oc_shell_render_scale` (1.0 = 160 dpi), optional `uri` deep link |

3. Talk over the socket. Messages are plain text, each ending in a NUL byte. The panel reads at most 64 KiB at once [V].

The panel creates a private `VirtualDisplay`, puts a `Presentation` window on it and points it at the surface, so ordinary
Android views end up in the host's buffer. That window type needs no permission on a private display. Panels are
1024x640 dp.

**Host to panel** [E, except as noted]

| Message | Effect |
| --- | --- |
| `layeredInput LAYER U V BUTTONS FLAGS SX SY T` | One frame of pointer state. All eight values are required |
| `foreground`, `background` | Lifecycle |
| `deepLink SOURCE URI` | Navigate |
| `osk text\|compose\|command COOKIE VALUE` | Keyboard input |
| `osk replace`, `inputFrame JSON`, `systemDialogResult` | Exist [V], not used by HZOS Shell |

`U` and `V` are fractions with `V` pointing up. `FLAGS` is 3 while the pointer is on the panel. `BUTTONS` uses `1<<22` for
touch, `1<<5` for back and `1<<36` for scrolling. Plain `input` is parsed but ignored by Android panels [V].

**Panel to host** [V]

The panel first sends `configure 3 ...`. It then answers every write with its queued commands and one end marker: `nop`,
`swap` or `quitAndHide`. HZOS Shell handles these commands:

| Command | Handling |
| --- | --- |
| `layerVisibility #main 1` | The panel is ready to be shown |
| `launch {"componentName":...,"uri":...}` | Opens the app, or a hosted panel for a `systemux://` route |
| `audio ...` | Plays v71's button sound |
| `keyboard open\|close COOKIE ...` | Shows or hides the Android keyboard |

**The host must keep sending frames.** A new layer is announced in one reply, and only the *next* frame makes the panel
attach its surface. A host that waits for pixels before sending more input waits forever.

## Compatibility patches

All of them are applied to local APK copies by `ui\hzos-panel-host\build.py`. Every other APK entry is checked to be
byte-identical to the original.

| Patch | Panel | Reason |
| --- | --- | --- |
| Skip the "caller is `com.oculus.vrshell` signed by Meta" check | Both | HZOS Shell is not VrShell. Approved for local testing |
| `android:permission="org.hzos.permission.HOST_V71_PANEL"` on the services | Both | Replaces that check. Android now refuses every caller not signed with the HZOS Shell key |
| Optional native libraries, `uses-library com.oculus.os.platform` | Both | Same as the existing panel builds |
| Unknown Sources tab on by default | Library | v71 hides it behind a server flag that is off without a Meta server |
| Fixed brightness instead of `VrApiManager` calls | Settings | Those calls wait forever for the missing `vrdevice` service, and Quick settings makes one while it is being created. The brightness slider therefore does nothing. Use `--keep-vrdevice` once that service runs |
| Quest Link library reports "nothing connected" | Settings | 23 JNI entry points of `libairlinkjni.so` abort the process when the Quest Link (XRSP) broker is missing, and Quick settings calls two of them while it is being created. They now return 0, null or false. The two status queries that already cope are unchanged. Quest Link and Air Link do not work either way. Use `--keep-link` once the broker runs |
| Skip the one-time location reset | Settings | On its first start `SettingsService` revokes location access for **every** app and turns location off. That needs a system signature, so the service crashed. Skipped every time; the app's own marker stays unset |
| Assume "no lock pattern" for labels | Settings | The Settings home asks the missing `LockscreenService` whether to write "pattern" or "passcode" on the Security tile. `shouldUseLockPattern` now takes v71's own "no lock is set" branch. It only chooses labels and which lock options are listed |
| `resizeableActivity` on the Navigator bar | Library | Shared with `ui\hzos-navbar` |

No account, token, attestation, lock status or authentication code is changed. The lock status query and the
re-authentication and app lock checks that use it are the original ones. If the image ever provides `LockscreenService`,
remove the label patch, or Settings may name the wrong kind of lock.

HZOS Shell also defines `com.oculus.permission.READ_SETTINGS`, `WRITE_SETTINGS` and `READ_FOCUS_STATE`, which v71's
preference and focus services check. On stock v71 they come from a system package the GSI lacks. They are `signature`
permissions, so only apps with the same key get them. If the image later includes v71's `com.oculus.os.platform-res`,
remove these definitions first, because two packages with different keys cannot define the same permission.

## Dark theme

v71 chooses its style from `Configuration.uiMode`: light when Android is in light mode, dark otherwise [V]. The panel's
window context gets that value from the system, so an app-level override would leave part of the panel light.
`UiModeManager.setApplicationNightMode` can only be called by the panel app itself. The system-wide setting is the right one.

The GSI sets `config_lockDayNightMode=true` [V], so Android ignores the change unless the caller holds
`MODIFY_DAY_NIGHT_MODE`. `cmd uimode night yes` has it. HZOS Shell requests the permission too, but
gets it only when the image itself contains version 0.3 or later as a privileged app.

## HZOS Shell

- **Both eyes:** the panel renders once at about 1427x892 px, and each half of the display draws the same buffer 1:1. It
  covers 78% of one eye's width, because there is no lens correction and the edges blur.
- **Backdrop:** a flat crop of a v71 ShellEnv skybox. It does not follow the head.
- **HZOS-drawn parts:** the switcher strip under the panel, the recovery card and the Android app list. The strip uses icons
  read from the installed v71 Library.
- **Recovery:** the strip, including **Android apps**, works even when no v71 panel runs, so the home screen stays usable.

### Integration for the Navigator dock

The real v71 AnytimeUIPanelService is the persistent bottom dock. HZOS Shell starts it with Library, Settings and Quick settings; it remains active while those panels change. Each eye draws the main crop along the bottom, using the layerResize dimensions and preserving aspect ratio. A touch outside the dock area falls through to the central panel.

Any app can still request a v71 route through the Shell:

    new Intent("org.hzos.shell.action.OPEN_ROUTE")
            .setClassName("org.hzos.shell", "org.hzos.shell.ShellActivity")
            .putExtra("route", "systemux://settings").putExtra("uri", "/wifi")

Supported panel routes include library, quick_settings, settings, wifi, bluetooth, controller-settings and datetime. Dock routes for store, browser and camera roll use installed v71 apps or Android category fallbacks; People/social actions show an availability notice if the matching app is absent. Generic app and game actions use the component or URI returned by v71.

The older SystemBarActivity button was removed. That activity was a one-eye theater control row and was not the Navigator dock. If Anytime fails to bind or produce a visible frame, Shell leaves its switcher and Android-app fallback available and retries the service.
## Offline evidence

- `tests\test_panel_host.py` compiles HZOS Shell's `PanelWire.java`, encodes messages and feeds them to v71's own
  `libpanelappsdk.so` in the unicorn emulator. All seven were recognised with the right values. libc's `sscanf` is replaced
  by a small stand-in, so number parsing itself is not covered.
- The patched `libairlinkjni.so` entry points were run in the same emulator with nothing else available: all 23 return, and
  the names and addresses match the library's own symbol table.
- D8 reads both patched dex files, and `dexdump` shows the intended instructions.
- All Android framework methods HZOS Shell uses exist in the GSI's `framework.jar`.
- The Library calls no hidden API that Android 14 blocks for its target SDK, except one optional call it catches.
  Settings references 17 blocked ones, mostly in Wi-Fi details.
- The Library's startup path was followed through its bytecode. It needs `PreferencesService` and `vrfocus`, which run on
  the GSI, and not `vrdevice`.

Analysis scripts are in `artifacts\scratch\shell_host\tools\` (ignored), next to the decompiled v71 code.

## Known gaps

- Drag previews are not shown, and dragging a Library tile has no effect without VrShell.
- v71 system dialogs, which panels ask the shell to show, are only logged.
- Settings pages that crash the panel when opened, found by reading the code and left unpatched:
  - **Security** reads the lock status, which needs `LockscreenService`.
  - **App permissions** calls `getPermissionFlags`, which needs a system signature.
  - **Wi-Fi details** uses hidden Android APIs. `hidden_api_policy 1` works around those.
- Display warmth and the Settings search can hang the panel while they wait for the missing `vrdevice` service.
- Settings pages that change Wi-Fi, Bluetooth or system settings need permissions a debug-signed app does not get. They
  would need the image's platform key and a privileged install.
- The Android keyboard covers the full display and is not drawn once per eye.
- The debug key is for local testing. A permanent image needs its own key for HZOS Shell and the panels together.

## Device verification (2026-12-30, headset, one-shot DSU)

Setup: HZOS Shell 0.4 + LibraryPanelApp-v71-hosted.apk + rebuilt SettingsPanelApp-v71-hosted.apk
(sha256 4f6d99e5...), night mode yes, persist.oculus.guardian_disable=1, com.oculus.vrshell disabled,
root adb, display 3664x1920.

- **Library (home): PASS.** Real v71 Library in both eyes; Unknown Sources lists installed data apps and
  tapping one emits `LIBRARY > launch {"componentName":...}` which HZOS Shell starts. Evidence:
  evidence/hzos-shell-0.3-library.png, evidence/hzos-shell-0.3-unknown-testapps.png.
- **Quick settings (systemux://quick_settings): PASS with the rebuilt Settings APK.** Logs: `QUICK_SETTINGS
  configure 3 0 0 0 0 4680`, `layerResize #main 1427 892`, `layerVisibility #main 1`, `loading complete`;
  process `com.oculus.panelapp.settings:quicksettings` stays alive. Screenshot
  evidence/hzos-shell-0.3-quick-settings.png shows battery/time/Settings header, volume and brightness
  sliders, Wi-Fi / Passthrough / Bluetooth / Boundary tiles and Microphone / Reset view / Night display /
  Do Not Disturb / Report problem buttons.
- **Settings (systemux://settings): PASS with the rebuilt Settings APK.** Logs: `SETTINGS configure 3 0 0 0 0
  4680`, `layerResize #main 1427 892`, `layerVisibility #main 1`, `loading complete`; process
  `com.oculus.panelapp.settings:settings` stays alive. Screenshot evidence/hzos-shell-0.3-settings.png shows
  Search Settings plus the System, Physical Space, Wi-Fi, Personalization, Storage, Apps, Notifications,
  Profiles, Devices, Movement tracking, Accessibility, Privacy and Safety, Security and Experimental tiles.
- Before the rebuild Quick settings aborted in libairlinkjni.so (registerObserver, broker != nullptr) and
  Settings died with SecurityException getPermissionFlags; both are fixed by the rebuilt Settings APK.
- Still untested on device (predicted by code reading): Security / App permissions / Wi-Fi details pages
  (may crash), display warmth and Settings search (may hang on the missing vrdevice service); the brightness
  slider is a no-op by patch.
- The earlier HZOS Shell 0.3 strip's "Navigator bar" button launched LibraryPanelApp's SystemBarActivity as a freeform
  window in the left eye (light glass theater control bar). Shell 0.4 removes that control and integrates the genuine
  AnytimeUI service; stereo behavior and route launches still need the parent device run.

## HZOS Shell 0.4 integration status

The standalone host has rendered the dock on the headset. HZOS Shell's new stereo composition, lifecycle, dock hit testing and launch routing have only been checked offline. Build and device-test the current APKs using the steps in V71_ANYTIME_BAR.md; install HZOS Shell first so it owns org.hzos.permission.HOST_V71_PANEL.
