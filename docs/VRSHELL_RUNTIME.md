# Running the real v71 VrShell on the HZOS GSI

What the real v71 VrShell needs in order to draw on the HZOS GSI, from static analysis. This analysis used no headset.
Device results are the parent session's, taken from `docs\IMAGE_SURGERY.md` and `image\oculus_services\README.md`, and
marked **[D]**.

- **[V]** verified in the binaries (decompiled dex, disassembly, symbol tables, image contents)
- **[I]** inferred from verified facts
- **[?]** unknown, needs the device

Builds: v71 = `51203760112800150` (Android 12), v2.10 = `52371960014100150` (Android 14, the headset's own
vendor/odm/system_ext), GSI = `artifacts\gsi\hzos-gsi-test2.img` (Android 14).
Raw evidence and scripts: `artifacts\scratch\vrshell_runtime\` (ignored), see [Reproducing](#reproducing).

**Current state [D]:** the v71 `settingsserver` and `vrfocusserver` run on the GSI, and a patched VrShell gets through its
Java startup into the native `ShellAppBase` constructor. It crashes there (`libshell.so+0x6e610c`, null
`PreferencesManager`) because `dlopen("libossdk.oculus.so")` fails.
The fix is in [The current crash](#the-current-crash-libossdkoculusso). The blocker after it is the VR runtime.

## Verdict

| Goal | Verdict |
| --- | --- |
| VrShell's Java startup | **Done [D]**, with v71 daemons and five bytecode patches |
| VrShell's native libraries | **Go.** `libossdk` and its closure link on the GSI except for 3 symbols |
| VrShell drawing with no VR runtime | **No-go.** It has no window path, and the XR path analysed aborts the process if instance creation fails |
| VrShell drawing with v71's own runtime | **No-go.** Its surface library needs Android 12 `libgui` plus a Meta-only call |
| VrShell drawing with the headset's v2.10 runtime | **Conditional.** It targets Android 14 and links on the GSI except for 8 symbols, but v71 VrShell and the v2.10 runtime want different `libossdk` builds. Multi-step and high risk |
| Real v71 UI in normal windows | **Go, do this first.** `SystemBarActivity` (the v71 Navigator bar) is a plain Compose Activity |
| Real v71 Library/Settings inside HZOS Shell | **Go with work.** They are `PanelService`s that draw Android Views onto a `Surface` from their host |

Recommended order: Navigator bar as a normal Activity, then the `libossdk` fix (cheap, and shows what native code asks for
next), then a panel host in HZOS Shell. Treat the VR runtime as a separate research track.

Fixing `libossdk` will **not** make VrShell draw. It moves the crash to OpenXR instance creation.

## 1. Startup sequence

### Stock flow [V]

```text
HOME = com.oculus.shellenv/.ShellEnvActivity   NativeActivity, OpenXR app, draws the 3D home
  startService + bindService(com.oculus.vrshell/.ShellService,
                             action com.oculus.vrshell.SHELL_ENV_START_SERVICE)
  Messenger: 1 = setup (ShellEnvIPCWindowToken), 2 = onResume, 3 = onPause
     ShellService.onStartCommand/onBind -> ShellApplication.nativeInit()   libshell.so
        libshell.so -> OpenXR loader -> runtime in com.oculus.systemdriver (VrDriver.apk)
        panels: bind each PanelService, pass a Surface, composite it as an XR layer
```

`MainActivity` has no content view. `onCreate` hands the intent to the navigation router, which starts `ShellService`.
Either route ends in `nativeInit`.

### Why the unpatched APK hung [V]

```text
ShellApplication.<clinit>   loadLibrary("jniperflogger"), loadLibrary("shell")     passes
ShellApplication.<init>
  new PreferencesManager()  starts the PreferencesService retry thread, does not block
  new C09000cV()            field A0r
    C08990cU.A02 -> VrFocusManager.registerVrTopActivityListener
      BinderClient.awaitService()  = CompletableFuture.get() with no timeout       BLOCKED, main thread
```

"MainActivity resumed" was misleading. The system server marks an activity RESUMED when it schedules the launch, while
VrShell's main thread was still inside the `ShellApplication` constructor. `vrfocus` was the blocker. The
`PreferencesService` retries came from a background thread and only block one step later.

`oculus.internal.osutils.BinderClient` retries every 1000 ms on its own `HandlerThread`. `getService()` is non-blocking;
only `awaitService()` blocks. `PreferencesManager.get*`, every `VrFocusManager` call and the `VrApiManager` getters use
`awaitService()`.

### Gates, in order

Gates 1 to 6 and 8 are passed [D]. Gate 7 is still open unless `vrdevice` has been staged.

| # | Where | Needs | If missing |
| --- | --- | --- | --- |
| 1 | `ShellApplication.<init>` | `vrfocus`: `registerVrTopActivityListener` | Blocks forever [V] |
| 2 | `onCreate`, BootConfig (`C11800im`) | `vros.*` classes and `PreferencesService` | `NoClassDefFoundError`, then a main-thread block [V] |
| 3 | BootConfig: `Build.getSerial()`, `DeviceConfig.getBoolean()` | `READ_PRIVILEGED_PHONE_STATE`, `READ_DEVICE_CONFIG` | `SecurityException`; only `JSONException` is caught. A user-installed APK cannot hold either [I] |
| 4 | `C09860e9` | `vrfocus`: `getTopActivity`, `getImmersiveApp` | Blocks |
| 5 | `C08990cU.A01()` | **Non-null** top activity string | `NullPointerException` on `strA01.equals(...)` [V] |
| 6 | `C09900eD` | `getSystemService(SpatialInputHostManager.class)` non-null | Crash, no version check [V] |
| 7 | `A0A()` on `ShellAppBackgroundWorker` | `vrdevice`: `getDisplayBrightness` | Blocks a worker looper that also serves handler `A05` [V] |
| 8 | `ShellService.onCreate` | `setGlobalInputFilter`, class `android.hardware.input.IGlobalInputFilter` | Crash; the class is Meta-only [V] |
| 9 | `nativeInit`, `ShellAppBase` constructor | `libossdk.oculus.so` loadable from the app | Crash (**current state**) [D] |
| 10 | XR init | A working OpenXR runtime | `brk #1` [V], see section 2 |

Gate 2 needs `vros-framework.jar` because `PreferencesManagerInternal` in `com.oculus.os.platform.jar` calls
`vros.preferences.IPreferencesService$Stub`.

Gate 7 is quiet: it does not crash, but every task later posted to that looper is lost. If VrShell seems idle for no
reason, check whether `ShellAppBackgroundWorker` is parked in `VrApiManager.getDisplayBrightness`.

These degrade safely when absent [V]: `DumpsysProxyService`, telemetry (`getService()`), `VolumetricWindowManager`,
`theaterview_hostmanager`, and `com.oculus.presence` (rebinds every 2 s).

**Leave `ro.vros.build.version` unset** (v71 stock is `71`). `VrosBuild.getSdkVersion()` then returns 0 and VrShell skips
its spatial media, volumetric window (`>= 68`) and pointer/visibility listener (`>= 67`) paths.

### Java compatibility is good [V]

Dex references resolved against the GSI boot classpath plus the three Oculus jars:

| Code | Missing |
| --- | --- |
| `VrShell.apk` | 1 method: an old `IDeviceIdleController.addPowerSaveTempWhitelistApp` overload |
| `VrDriver.apk` (v71 and v2.10), `ShellEnv.apk`, `SettingsPanelApp.apk` | Nothing |
| `LibraryPanelApp.apk`, `SystemUX.apk` | Only `DisplayListCanvas` and `RenderNode` in `android.view` (legacy compat code) |
| `com.oculus.os.platform.jar` / `vros-framework.jar` | 6 classes + 20 members / 6 classes + 5 members, mostly the global input filter and lockscreen |
| `oculus-system-services.jar` | 14 classes + 28 members, mostly Meta's WindowManager/InputManager changes. **Do not add it to `SYSTEMSERVERCLASSPATH`** |

This check covers presence, not access flags. One access problem is known: stock registers its managers through
`config_extraSystemServicesRegistryList`, which the GSI framework does not have, and
`SystemServiceRegistry.registerService` is package-visible in Meta's framework but **private** in the GSI. Putting the
jars on `BOOTCLASSPATH` would therefore not make `getSystemService()` work by itself.

### Class loading

`com.oculus.os.platform.jar` and `vros-framework.jar` reference each other, so they cannot be two shared libraries that
depend on one another. No class is defined twice across them and `ocui.jar` [V]. `ui\v71-port\build_vrshell_v71ui.py`
merges the first two into one dex and adds the rest to the APK, which works [D].

## 2. Native libraries and render path

### The current crash: libossdk.oculus.so

`OsSdkLoader` in libshell looks up `android_get_exported_namespace("default")` with `dlsym`. If that yields a namespace it
calls `android_dlopen_ext`, and otherwise plain `dlopen("libossdk.oculus.so")` [V]. Three things are needed:

1. **Keep VrShell a pure system app.** For a system app that has *not* been updated, `LoadedApk` appends
   `java.library.path` to the app's search path and uses a shared linker namespace [V], so a library in
   `/system/system_ext/lib64` should be found [I]. **`adb install -r` over the priv-app turns this off**, because the
   package then counts as an updated system app. Replace the APK in the image instead, and check that
   `dumpsys package com.oculus.vrshell` shows no `UPDATED_SYSTEM_APP` flag.
2. **Stage v71's `libossdk.oculus.so` and its closure** in `/system/system_ext/lib64`: 43 more libraries, 8.4 MB, all in
   the v71 `system` (16) and `system_ext` (27) images [V]. The list is in `out\libossdk-closure.txt`. None of the names
   exists on the stock GSI. `hzos_oculus/lib64` is not on the app's search path, so the copies there do not count.
3. **Provide three missing symbols without `LD_PRELOAD`.** Apps fork from zygote, so the preload used for the daemons does
   not apply. Instead add a `DT_NEEDED` entry to the local copies of the libraries that need them (`patchelf
   --add-needed` or `lief`), pointing at a shim library in the same directory:

| Missing symbol | Needed by | Source |
| --- | --- | --- |
| `PermissionController::getPackageForPid` | `libosutils.so` | `libhzos_binder_compat.so` (exists) |
| `__android_log_buf_assert`, version `LIBLOG` | `libmemorybrokerclient`, `libsensorclientutils`, `libvrsensors-hidlwrapper`, `libvrsensors-utils` | `src\metalogshim` (exists) |
| `EventFlag::createEventFlag(int, long, EventFlag**)` | `libeventflaghelper.so` | Stock VNDK v34 `libfmq.so`, installed under another name and soname |

Apps installed with `adb install` cannot use this path. For them, also stage v71's
`/system_ext/etc/public.libraries-oculus.txt`, limited to libraries that are present, and reboot. The panel apps need this
too, or the manifest flag from section 3.

In an app process `getPackageForPid` cannot read other processes' `/proc/<pid>/cmdline`, so the shim will leave the
result empty there [I].

Use v71's build for v71 VrShell. libshell looks up `createPreferencesManager`, `createVrDeviceManager`,
`createTelemetryHandler`, `createAssetManager`, `createXrspBroker` and `createEpsClient`. v2.10 dropped the last one, and
its preferences client presumably uses the renamed descriptor from section 3 [I]. After the library loads, expect native
code to ask for `vrdevice` next.

### libshell.so has no 2D path

- `libshell.so` links `libopenxr_loader.so`, EGL and GLES, not `libvrapi` [V]. It carries 82 OpenXR extension names,
  including `XR_FB_overlay` and private `XR_METAX1_*`/`XR_FBI_*` ones. Panels are swapchains submitted as XR layers.
- In `OpenXRSystem.cpp`, a failed `xrCreateInstance` or `xrCreateSession` logs as `FAIL_RELEASE` and runs into `brk #1`
  (0xc3c8e4, 0xc3ea60) under the default handler [V].
- `NullVrApiSystem` classes exist, but no Java-side switch for them was found, and a null system would still have no
  window to draw into [I]. libshell also has a second OpenXR wrapper (`VrPlatformOpenXr`) whose failure path was not
  traced [?].

A failed runtime therefore gives a crash, not a flat fallback. Making the abort return instead would leave null XR
handles in use and still show nothing.

### Where the pixels go

```text
VrShell/ShellEnv --OpenXR--> libvrapiimpl.so --runtime IPC--> runtimeipcbroker
  com.oculus.vrruntimeservice (libvrruntimeservice.so): timewarp and distortion on its own GL context
    dlopen libossdk.oculus.so -> createSurfaceManager -> libosndk.lazy.so -> one full-screen "vr_compositor" surface
      SurfaceFlinger -> stock QTI composer HAL -> panel
```

The last hop decides feasibility, and the two builds differ:

| | v71 `libosndk.lazy.so` | v2.10 `libosndk.lazy.so` |
| --- | --- | --- |
| `Transaction::setOvrState(OvrState)` | Required import, only in Meta's Android 12 `libgui` | Gone. String: `setOvrState(%lu) not implemented in A14, ignored` |
| C++ symbols unresolved on the GSI | 9, including `createSurface`, `apply`, `DisplayEventReceiver` | 1 (`vtable for android::ProjectionInfo`) |
| Result | Needs Android 12 `libgui`, which cannot be expected to talk to Android 14 SurfaceFlinger [I] | Uses standard `SurfaceComposerClient::createSurface`, `setLayer`, `show` [V] |

So on Android 14 Meta's runtime output is an ordinary SurfaceFlinger layer. The GSI's SurfaceFlinger should be able to
show it [I]. The separate "Strata" composer (`vendor.oculus.hardware.composer-service`) is optional in v71: it is off
unless `persist.device_config.oculus_shared_os_services.mros_enable_strata_composer=true` [V].

### The runtime already on the headset [V]

`/odm/apex/com.meta.xr.apex` (39 MB) in v2.10 contains `priv-app/VrDriver/VrDriver.apk` (`com.oculus.systemdriver`
210.0.0.135.541), and `/odm/etc/openxr/1/active_runtime.aarch64.json` points into `/apex/com.meta.xr/`. It matches the
running vendor and odm. The GSI's `apexd` scans only `/system`, `/system_ext`, `/product` and `/vendor` for APEXes, so
this one is never activated.

Unresolved symbols over the full dependency closure of the v2.10 daemons and runtime:

| Library | Missing on the GSI |
| --- | --- |
| `libosutils.so` | `_ZN7android20PermissionController16getPackageForPidEiRNS_8String16E` |
| `libosndk.lazy.so` | `_ZTVN7android14ProjectionInfoE` |
| `libhzos.meta.so` | `ConsumerBase::setConsumerCanWait`, `SurfaceTexture::updateTexImage(long,long)`, `SurfaceTexture::getCurrentBuffer(int*) const`, `setPackageForSession`, `setVolumetricTokenForSession`, `SurfaceComposerClientExt::setStereoComposition` |
| Tracking clients | `__android_log_buf_assert`, `EventFlag::createEventFlag`; already solved for `trackingservice` (metalogshim, VNDK `libfmq`) |

The first three rows are the 8 symbols a shim has to provide. `libhzos_binder_compat.so` already covers
`getPackageForPid` and `setVolumetricTokenForSession`. Exact mangled names are in `out\native-closure-gaps.txt`. Clean
linking does not prove matching struct layouts: `libosndk.lazy.so` was compiled against Meta's `libgui` headers.

### Version conflict

The v2.10 runtime also loads `libossdk.oculus.so` by name, from an ordinary app process, and needs v2.10's build. v71
VrShell wants v71's. Only one file can own that public name, and the two sides also disagree on the
`PreferencesService` descriptor [V]. Combining them means renaming one copy and running two preference services. This
is the strongest argument for using the **v2.10 VrShell** if the runtime track goes ahead.

## 3. Services, packages and permissions

### Daemons

| Binder name | v71 binary | v2.10 binary (Android 14) | Fit for v71 clients |
| --- | --- | --- | --- |
| `vrfocus` | `system/bin/vrfocusserver` | `system_ext/bin/vrfocusserver` | v2.10: all 11 transaction codes and `ImmersiveApp` match. It checks `horizonos.permission.READ_FOCUS_STATE`, which v71 VrShell does not request |
| `PreferencesService` | `system_ext/bin/settingsserver` | same path | **Use v71's.** v2.10 kept codes 1-41 but renamed the descriptor from `vros.preferences.IPreferencesService` to `internal.horizonos.os.preferences.IPreferencesService`. v71's needs only the `getPackageForPid` shim and 4 private libs |
| `vrdevice` | `system_ext/bin/vrdevicemanagerserver` | same path | v2.10 renumbered most codes. v71 clients need v71's binary or a stub |
| `RuntimeIpcBroker` | `system/bin/runtimeipcbroker` | `system_ext/bin/runtimeipcbroker` | Must match the runtime, so v2.10 |

The four private libraries for v71 `settingsserver` are `libosutils`, `libpreferencesservice`, `libkvstore` and
`libuserutil`. `/system_ext/bin/oculuspreferences` is only the command-line client.

VrShell calls `vrfocus` from Java. The v71 daemon checks `READ_FOCUS_STATE` in at least 8 methods [V]. A denial
arrives as a `SecurityException`, which the constructor does not catch [I]. The current APK declares that permission
itself as `normal`, which satisfies the check. `debug.ovr.vrfocus.permissive` relaxes which process counts as focused; it
does not appear to skip that permission check [I].

system_server also publishes `OculusWindowManager`, `spatial_input_host`, `volumetric_window`, `vrshell`,
`vrfocushelper`, `runtimeipchelper` and others from 49 classes in `config_deviceSpecificSystemServices`. These should be
HorizonCompat stubs, added only when a gate asks for one.

### Packages

| Needed for | Packages |
| --- | --- |
| VrShell process to survive Java startup | `com.oculus.vrshell` only |
| Native init | `com.oculus.systemdriver`, `runtimeipcbroker`, tracking (already running on the GSI) |
| Home scene | `com.oculus.shellenv`, an environment APK (stock default `com.oculus.environment.prod.bubbles`) |
| Bar, Library, Settings, notifications | `com.oculus.systemux`, `com.oculus.panelapp.library`, `com.oculus.panelapp.settings` |
| Boundary | `com.oculus.guardian` |
| Content and account data | `com.oculus.ocms`, `com.oculus.horizon`, `com.oculus.presence`, `com.oculus.socialplatform`. Expect empty states without a Meta login |

### Signing and placement

- The GSI's `framework-res.apk` is signed with the **AOSP public test platform key** (SHA-256 `c8a2e9bc...1192ab8`) [V].
  APKs re-signed with AOSP `build/target/product/security/platform.{pk8,x509.pem}` get `signature` permissions.
- 46 of VrShell's 115 requested permissions are defined in `com.oculus.os.platform-res.apk` (package
  `oculus.platform`, shared UID `android.uid.system`). It must be installed as a system app, platform-signed, **before**
  permissions such as `READ_FOCUS_STATE` exist at all. The full classified list is in `out\VrShell-permissions.txt`.
- Place VrShell in `/system/system_ext/priv-app/VrShell/` with a privapp allowlist. Meta's own `com.oculus.vrshell.xml`
  is not enough because it relies on Meta's platform signature. The GSI sets `ro.control_privapp_permissions` to
  `log`/`disable`, so a missing entry should not stop boot.
- Panel apps target SDK 32 and declare `uses-native-library ... required="true"` for `libossdk.oculus.so` and
  `libripcclient.oculus.so`. PackageManager rejects them until those are public libraries, or the flag is set to false.

Anyone can sign with the AOSP test key. That is fine for this one-shot test GSI, not for an image other people install.

## 4. Options

### (a) VrShell past Java startup: done

The working route is `ui\v71-port\build_vrshell_v71ui.py` plus the daemons in `image\oculus_services\`. One alternative is
worth keeping in mind if the bytecode patches become hard to maintain. Android loads `android:appComponentFactory` before
it creates the Application, so a clean-room factory class could put local `Stub` binders into
`android.os.ServiceManager.sCache`, which `getService()` reads first [V]. That would also be a quick way to stub
`vrdevice` for Java callers. Native callers would not see it.

### (b) Drawing without the stock compositor

Not possible for VrShell itself. The only route found is the v2.10 runtime from the headset's own `odm`, plus one shim
library, `runtimeipcbroker` and matching preferences, focus and device services. Main risks:

- v71 clients on a v2.10 runtime. OpenXR is versioned and old apps work on new runtimes, but the private extensions could
  not be confirmed from strings [?].
- Meta `libgui` struct layouts against the GSI's [?].
- Panel rotation (`ro.vros.composer.orientation=ROTATION_270`), real-time priorities and front-buffer timing [?].
- The `libossdk` version conflict described in section 2.

A sensible first milestone is `com.oculus.vrruntimeservice` staying alive and its `vr_compositor` layer appearing in
`dumpsys SurfaceFlinger`, before involving VrShell.

**The v2.10 VrShell is the better target for this track.** It is built for Android 14, matches the runtime and vendor,
avoids the `libossdk` conflict, and folds ShellEnv's HOME role into `com.oculus.vrshell/.HomeActivity`. The cost is newer Java dependencies
(`horizonos-services.jar`, `horizonos.rdk`).

### (c) Real v71 UI without VrShell

**Activities that draw in a normal window** [V], found by scanning the staged v71 APKs in `system/priv-app`
and `system_ext/{app,priv-app}` for Activities that call `setContentView`:

| APK | Activities |
| --- | --- |
| `LibraryPanelApp` | `com.oculus.navigator.app.SystemBarActivity`: the Navigator bar, 1794x82 px, exported, `LAUNCHER` |
| `SystemUX` | Under `com.oculus.panelapp`: `devicepairing.DevicePairingActivity`, `bugreporter.BugReporterActivity`, `auiinternalsettings.AuiInternalSettingsActivity`, `androiddialog.dialogs.filepicker.FilePickerDialogActivity`. Also `com.oculus.common.passcode.SecurityLockActivity` |
| `VrShell` | `com.oculus.panelapp.qam.QuickActionsMenuActivity` and the `launchcheck.*DialogActivity` set; these run in VrShell's process, so they fail while `ShellService` crashes it |
| `SystemUtilities` | `com.oculus.systemutilities.FileManagerActivity` (React Native) |
| `Settings` | Meta's fork of `com.android.settings`; conflicts with the GSI's package |

`SystemBarActivity` is the best first test. `NavigatorViewModel` only holds local state, the `navigator` package makes no
Oculus service calls, the theme comes from `uiMode`, and its `Application` only does Fresco/SoLoader setup plus
`DeviceConfigClient` reads that handle a missing provider.

`ShellHomeUXActivity` is **not** usable this way. It has no content view and only registers with libshell.

**Device result [D] (2026-12-30, live DSU GSI):** both worked after re-signing and two manifest edits, and are now
produced by `ui/v71-port/build_v71_panel_ui.py`:

- `patch_manifest_native_libs.py` sets `required=false` on every `<uses-native-library>` (4 in LibraryPanelApp, 2 in
  SystemUX) so PackageManager accepts the APK (previously install was refused / libraries are not public on the GSI).
- `patch_vrshell_manifest.py` adds `<uses-library android:name="com.oculus.os.platform" android:required="false"/>`.
  Without it LibraryPanelApp crashed in `LibraryStandaloneApplication.onCreate` with
  `NoClassDefFoundError: Failed resolution of: Lcom/oculus/os/VrAccountManager`; the merged platform jar then covers
  `VrAccountManager`, `BugreportManager` and `SpatialMediaManager`.
- `LibraryPanelApp` (`com.oculus.navigator.app.SystemBarActivity`) drew the real v71 Navigator bar: settings gear,
  Wi-Fi and battery at left; Meta, app-grid, people and cast icons in the centre; avatar, notification bell and clock
  at right. Evidence: `evidence/v71-navigator-bar.png`.
- `SystemUX` (`com.oculus.panelapp.devicepairing.DevicePairingActivity`, process `com.oculus.systemux:DevicePairing`)
  drew the real v71 "Welcome to Xbox Cloud Gaming (Beta)" onboarding screen with the controller image and
  "Get started" button. Evidence: `evidence/v71-systemux-xbox-onboarding.png`.
- Both render as stretched full-panel windows (no XR layer sizing). Their activities live in normal processes; the
  repeated `com.oculus.vrshell` `ShellMain` crashes in logcat are the usual VrShell OSSDK crash from `MainActivity`
  being launched in parallel, not the panel activity dying. SystemUX's `DevicePairingActivity` is not a `LAUNCHER`
  activity, so HZOS Shell adds an explicit "Device setup" tile (guarded by `getActivityInfo`); the LibraryPanelApp
  launcher entry already appears as a tile. Tapping "Device setup" in HZOS Shell focused
  `com.oculus.systemux/...DevicePairingActivity` as expected.
- `SystemUX`'s own launcher icon is a near-black square on the dark tile, so the HZOS Shell tile uses the staged v71
  Meta glyph instead. Both APKs are debug-signed data apps for local testing only; for a durable image they belong in
  `/system/system_ext/priv-app/` with the platform-signed `com.oculus.os.platform-res.apk`.

**Library and Settings as hosted panels** [V]. `LibraryStandalonePanelService`, `SettingsStandalonePanelService` and
`QuickSettingsStandalonePanelService` draw standard Views through a `VirtualDisplay` and `Presentation` onto a `Surface`.
HZOS Shell could host them on a `SurfaceView`:

1. Bind the service (action `com.oculus.vrshell.SHELL_MAIN`); the result is a `Messenger`.
2. Send `what=2` with a Bundle: `panelSurface` (`Surface`), optional `panelSurface:<layer>`, `panelServicePFD` (one end of
   a socket pair) and `panelBundle` (strings such as `_oc_shell_render_scale`).
3. Exchange frame and input messages over the socket. `libpanelappsdk.so` accepts `inputFrame`, `frame` and
   `nextFrameAction` among others. The framing is not decoded yet, and closing the socket terminates the panel.

Two obstacles: these panels call `PreferencesManager` heavily, so they need the Oculus classes and `PreferencesService`.
Also, `PanelService.verifyVrShellUID` only accepts a caller that is package `com.oculus.vrshell` signed by Meta, so
hosting from HZOS Shell means removing that check in the **local** APK copy. That edits a caller check, so confirm it is
acceptable for the project first.

**Resource extraction** stays the fallback. Drawables, fonts, sounds and layout dimensions are already staged and can
style HZOS Shell with none of the above.

## 5. Experiments, in order

Each step is useful on its own. Stop at the first surprise and capture `logcat -b all`.

**E1. First real v71 UI: the Navigator bar and SystemUX. DONE [D].**

```powershell
python ui\v71-port\build_v71_panel_ui.py   # -> artifacts\v71-quick\work\panels\*.apk
adb install -r -d --no-incremental artifacts\v71-quick\work\panels\LibraryPanelApp-v71resigned.apk
adb install -r -d --no-incremental artifacts\v71-quick\work\panels\SystemUX-v71resigned.apk
adb shell am start -n com.oculus.panelapp.library/com.oculus.navigator.app.SystemBarActivity
adb shell am start -n com.oculus.systemux/com.oculus.panelapp.devicepairing.DevicePairingActivity
```

What the build does and what the device showed:

1. `patch_manifest_native_libs.py` sets `required=false` on the four (LibraryPanelApp) / two (SystemUX)
   `<uses-native-library>` entries; without it install is rejected.
2. `patch_vrshell_manifest.py` adds `<uses-library com.oculus.os.platform required=false>`; without it LibraryPanelApp
   crashes with `NoClassDefFoundError: com.oculus.os.VrAccountManager`. The merged platform jar covers
   `VrAccountManager`, `BugreportManager` and `SpatialMediaManager`.
3. `zipalign -p -f 4` + debug-keystore signature; the APKs then render in normal full-panel windows.
4. Pass: screenshots `evidence\v71-navigator-bar.png` (Navigator bar) and
   `evidence\v71-systemux-xbox-onboarding.png` (Xbox Cloud Gaming onboarding). Both apps stay alive; the VrShell
   `ShellMain` crashes seen alongside them are the separate OSSDK crash. HZOS Shell exposes SystemUX through a
   "Device setup" tile.

Next visible step: host the Library/Settings panel services in HZOS Shell (see (c)) or continue with E2.

**E2. Fix the current VrShell crash.** Follow [The current crash](#the-current-crash-libossdkoculusso). Suggested place:
extend `image\oculus_services\stage_oculus_v71.py`.

1. Confirm VrShell is not an updated system app.
2. Stage the libraries with the added `DT_NEEDED` entries. The failure text says what is wrong:
   `not accessible for the namespace` points to step 1, `cannot locate symbol` to a missing shim, and
   `library "x" not found` to an incomplete closure.
3. Declare `com.oculus.permission.READ_SETTINGS` and `WRITE_SETTINGS` in VrShell's manifest the same way as
   `READ_FOCUS_STATE`. Without them `PreferencesService` denies every key [D], now for native callers as well.
4. Pass: `OSSDK module 'libossdk.oculus.so' not found` is gone and the crash moves past `libshell.so+0x6e610c`.

**E3. Provide `vrdevice`.** Try v71 `vrdevicemanagerserver` with `system/etc/{device_props.json,display.conf,threadpolicy.conf}`
and the same preload shim. Only its use of `getPackageForPid` is unresolved [V], but it may also want `settingsproxy`. If
it does not start, write a stub for the 21-method v71 `oculus.internal.IVrDeviceManagerService`.

**E4. Observe the XR failure.** With E2 and E3 in place and no runtime, expect SIGTRAP and
`Failed to create XR instance` from `OpenXRSystem.cpp`. This is the end of the road for VrShell without a runtime. Any
other result changes section 2, so capture the tombstone.

**E5. Decision point.** Build the panel host in HZOS Shell (option c), which gives usable Library and Settings, or start
E6. The panel host is recommended for visible progress. Get a decision on patching `verifyVrShellUID` first.

**E6. Runtime research track.** Use v2.10 pieces only; do not mix in v71 VrShell.

1. Check the inputs: `ls /dev/claude-sys_ext/bin/runtimeipcbroker /odm/apex/com.meta.xr.apex`.
2. Extend the shim with the remaining symbols from section 2. The runtime is an app process, so link the shim with
   `DT_NEEDED` there too.
3. Run v2.10 `settingsserver`, `vrfocusserver`, `vrdevicemanagerserver` and `runtimeipcbroker` **instead of** the v71 pair;
   the binder names are the same.
4. Expose the APEX at `/apex/com.meta.xr`, by adding it to the default-namespace helper in
   `tools\device\build_diagnostic_gsi_boot.py` or binding it into a directory `apexd` scans.
5. Install its `VrDriver.apk`, start `com.oculus.vrruntimeservice.VrRuntimeService`, and look for `vr_compositor` in
   `dumpsys SurfaceFlinger --list`.
6. Only then try the v2.10 VrShell.

Keep HZOS Shell as HOME throughout. ShellEnv and v2.10 VrShell also declare `HOME` and can win the default.

For an image meant to last, replace the self-declared permissions with Meta's definitions: install
`com.oculus.os.platform-res.apk` in `/system/system_ext/priv-app/`, and sign it and VrShell with the same platform key.

## Open questions

- Is `/dev/claude-sys_ext` still mounted under the v137 boot image? It was recorded for v134.
- Which OpenXR wrapper does libshell use when ShellEnv is absent, and does that path also abort?
- Does the v2.10 runtime accept v71's private extensions?
- What is the framing of the panel socket protocol? `libpanelappsdk.so` is small (52-123 KB), so this
  looks tractable.

## Reproducing

Scripts are in `artifacts\scratch\vrshell_runtime\tools\`, results in `...\out\`. They need `pyelftools` and `capstone`.

| Script | Purpose |
| --- | --- |
| `ext4ls.py`, `gsi.py` | List or extract files from the OTA and GSI images through `Ext4Image` |
| `dexlink.py` | Missing classes and members of an APK or jar against a classpath (`out\dex-link-gaps.txt`) |
| `closure.py` | Unresolved symbols over a native dependency closure (`out\native-closure-gaps.txt`, `out\libossdk-closure.txt`) |
| `aidlcmp.py` | v71 against v2.10 transaction codes from jadx output (`out\aidl-v71-vs-v2.10.txt`) |
| `perms.py` | Classify requested permissions against the GSI (`out\VrShell-permissions.txt`) |
| `act2d.py` | Activities that call `setContentView` (`out\v71-windowed-activities.txt`) |
| `range.py`, `strref.py`, `dataref.py` | Annotated AArch64 disassembly |

Obfuscated names such as `C09000cV` are jadx names for VrShell 71.0.0.585.529 and will differ in other versions.
Decompiled Meta code was kept out of the repository. The analysis itself used no adb, fastboot, USB or other device access.
