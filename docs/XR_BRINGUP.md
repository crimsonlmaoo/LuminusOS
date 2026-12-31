# XR bring-up on the HZOS GSI

Goal: a flat screen that stays fixed in view while the head moves. There are two ways to get it, and both are staged:

- **Test 0, no XR runtime.** `FlatStereo` has SurfaceFlinger draw the desktop once per eye. Quick, but without lens correction.
- **Tests 1 to 5, the real runtime.** The headset's own v2.10 `VrDriver` (Meta's compositor), then a small OpenXR client.

Evidence tags: **[D]** seen on the headset, **[V]** verified offline in the binaries, **[I]** inferred, **[?]** needs the
device. Background is in `VRSHELL_RUNTIME.md` (this is its E6).

## Status

| Test | Result |
| --- | --- |
| 0, flat stereo | **Works [D]**: same desktop in both eyes (`artifacts/device-tests/xr-flat-1.png`) |
| 1, install | **Works [D]**, after the remount, permission and `apexd` fixes that are now in the scripts |
| 2, runtime | **Works [D]** (2026-12-30): `HzosXrRuntime: stock onCreate finished in ~14.5 s`; the process stays up |
| 3, compositor | **Works [D]**: `vr_compositor_3664x1920`, `vr_compositor_protected_3664x1920`, `vr_compositor_with_depth_test_3664x1920` layers exist in SurfaceFlinger |
| 4, OpenXR test card | **Works [D]**: `xrInitializeLoaderKHR: 0`, `xrCreateInstance: 0`, `xrCreateSession: 0`, session state 5 (focused), `frame 1500, shouldRender=1, xrEndFrame=0` (~60 fps); stereo colour-bar quad composited in both eyes (`evidence/xr-openxr-testcard.png`) |
| 5, Android on head-locked screen | Not yet re-tested |

## How the v2.10 runtime works

```text
OpenXR app
  dlopen VrDriver.apk!/lib/arm64-v8a/libopenxr_forwardloader.so   xrNegotiateLoaderRuntimeInterface
    Java: com.oculus.systemdriver DriverLoader -> libvrapiimpl.so, inside the app's process
      RIPC (libripcclient.oculus.so) -> runtimeipcbroker -> com.oculus.vrruntimeservice
        libvrruntimeservice.so: lens distortion and timewarp on its own GPU context
          libossdk.oculus.so -> /system_ext/lib64/libosndk.lazy.so -> SurfaceFlinger layer "vr_compositor"
```

- `VrRuntimeService.onCreate` does all the work in `nativeInitVrRuntimeService`. It binds to nothing (`onBind` returns
  null); clients find it through the broker. The service is exported and can be started with `am`. [V]
- **The APEX does not have to be activated.** `active_runtime.aarch64.json` only points at `VrDriver.apk` inside it. The
  APK carries its own native libraries, so it is installed as a normal package and the client opens it from there. The
  one library left behind, `libmrservice_plugin.so`, belongs to tracking. `hzxr.sh apex` can still mount the payload. [V]
- Required binder names: `PreferencesService`, `vrfocus`, `oculus.internal.IRuntimeIpcBroker/default`. Also wanted:
  `vrdevice`, and `runtimeipchelper` (starts the service on demand, reports the current user).

### Problems found, and the fix for each

| Problem | Fix |
| --- | --- |
| **Clean linking was not enough.** Stock `libosndk.lazy.so` reserves stack for Meta's `SurfaceComposerClient::Transaction`; the GSI's constructor writes past it and would corrupt the stack [V] | `shim/osndk_surface.cpp` replaces the surface code, about 9 methods, and calls only exported `libgui` functions |
| 8 symbols missing, plus 2 for tracking clients [V] | `shim/xrshim.cpp`, and v2.10's own `libfmq.so`. Nine libraries get a `DT_NEEDED` on them, because `LD_PRELOAD` does not reach apps |
| `runtimeipcbroker` jumps through a null pointer in `connect()` [D]. It calls `IPackageManagerNative` slot `+0x90`, `getVersionNameForPackage`, one of three methods Meta appended to that AIDL [V] | `CODE_PATCHES` in `stage.py` turns one `cbz` at `0x7cac` into `b`, taking the stock "Cannot get package_native service" branch. The client version stays empty |
| Native init takes about 23 s inside `onCreate`, and ActivityManager kills the service at 20 s [D] | `xr/runtime/AsyncRuntimeAppFactory.java` replaces the manifest's `appComponentFactory` and runs the stock `onCreate` on a `HandlerThread`. The component name and stock bytecode are unchanged |
| The runtime's process name differs from its package, so preferences were denied [D] | `xrshim.cpp` maps pid to uid to package, and answers `PermissionCache::checkCallingPermission` for root, system and the runtime |
| Every key is denied as `register listener denied due to lack of permission` [D] | `shim/prefs.cpp` (preloaded into the v2.10 `settingsserver` together with the `log.so` shim) rewrites only the `SELECT MAX(permission) FROM permissions WHERE key = ? AND package_uid = ?` lookup to `SELECT 2 WHERE ?1 IS NOT NULL OR ?1 IS NULL OR ?2 IS NOT NULL OR ?2 IS NULL`. The permission enum is 0 None / 1 Read / 2 Read & Write (not a bitmask, 3 is rejected); the replacement must return one row and take two parameters because the PrefStore V1->V2 upgrade steps the same statement unbound and expects `SQLITE_ROW` (a plain `SELECT 3` or `SELECT 3 WHERE ? IS NOT NULL` broke the upgrade or binding, device-tested). The caller check above still applies |
| Keys still fail as `does not exist in table` / `unreadable type from database` [D] | The GSI's AOSP package manager never sends app schemas to PreferencesService. `xr/seed_prefs.py` converts the runtime APK's own raw schema resources (`r/bm.json`, `r/bg.json`: 130 keys with type/scope/default/owner) into idempotent SQL; `hzxr.sh start` applies it with the on-device `sqlite3` CLI for the runtime uid before the daemon opens the database |
| `getSystemService(PreferencesManager.class)` returns null: NPE in `VrRuntimeService$UserContext.<init>` (`addListener`) and `LatestPreferencesManager`/`X.9J` [D] | `xr/runtime/SystemServiceHooks.java` (called from `AsyncRuntimeAppFactory` before the stock `onCreate`) registers a `ServiceFetcher` proxy for `horizonos.os.preferences.PreferencesManager`. This framework is name-keyed: `SYSTEM_SERVICE_NAMES` is Class->String, `SYSTEM_SERVICE_FETCHERS` is String->fetcher; `SYSTEM_SERVICE_CLASS_NAMES` is unrelated String->String bookkeeping (putting the class there did nothing) |
| FlatXr aborts: `libripcclient.oculus.so not found`, then `libossdk.oculus.so` / `libripcmanager.oculus.so not found` / `not accessible for namespace "clns-6"` [D] | FlatXr.apk bundles the staged `libripcclient.oculus.so`; `hzxr.sh install` appends the staged `public.libraries-{meta,oculus}.txt` lists to `/system/etc/public.libraries.txt` (the stock linker reads the `-oculus`/`-meta` names, the GSI's bionic only reads the standard file), each with `nopreload`: zygote preloads listed public libraries and the 32-bit zygote aborts with `Error preloading public library libhzos.meta.so ... not found` otherwise. Zygote reads the list once, so this needs a reboot after install |
| OpenXR: `xrCreateInstance FAILED: -9` (`Extension XR_KHR_android_create_instance not supported`), then `no xrGetOpenGLESGraphicsRequirementsKHR: -7` [D] | FlatXr now calls the forward loader's exported `xrInitializeLoaderKHR` with the JavaVM/activity before negotiation, enumerates the runtime's instance extensions (`xrEnumerateInstanceExtensionProperties`, 206 entries; `XR_KHR_android_create_instance` is not among them) and enables only supported ones (`XR_KHR_opengl_es_enable`, plus `XR_KHR_android_surface_swapchain` for desktop). The instance is created without the Android create-info chain because loader init already supplied VM/activity |
| Meta composes through its "Strata" service by default [V] | `persist.oculus.strata.disable=true`, Meta's own switch to SurfaceFlinger |
| Only `ACCESS_SURFACE_FLINGER` holders may create a top-level layer | `VrDriver.apk` is signed with the AOSP platform test key, which the GSI uses [V] |
| Meta's framework classes are not on the GSI boot classpath | The v2.10 `com.oculus.os.platform` and `hzos-framework` dex files are added to the APK |
| Oculus permissions are undefined, so the daemons would deny the runtime | `HzosXrPermissions.apk` defines them at `signature` level, except the three HZOS Shell already declares |
| `ro.product.model` is not `Quest 2` on the GSI [D], and the runtime's device check reads it [I] | `setro` changes it in memory until reboot; `restart` and `start` run it |
| `runtimeipchelper` lives in Meta's `system_server` | `RuntimeIpcHelper.java`, which starts only `com.oculus.systemdriver` |

`log.so`, `fmq.so` and `lazy.so` are intentional names. ELF files can be patched in place only with strings they already
contain, and these are the tails of `liblog.so`, `libfmq.so` and `libosndk.lazy.so`.

## Build (offline)

```powershell
python xr\stage.py                              # everything, a few minutes; or: libs, apks, tools
python -m unittest discover -s xr\tests
```

Output is `artifacts\xr\stage\` (57 MB, ignored) and `artifacts\xr\link_report.json`. The first run downloads two public
inputs: the AOSP platform test key (checked against the GSI's certificate) and the Khronos OpenXR headers.

## Device tests, in order

Stop at the first surprise and keep `adb logcat -b all -d`. `$S` is `/data/local/tmp/hzxr/tools/hzxr.sh`.

```powershell
adb root
adb shell mkdir -p /data/local/tmp/hzxr
adb push artifacts\xr\stage\tools artifacts\xr\stage\system_ext artifacts\xr\stage\system_etc /data/local/tmp/hzxr/
$S = "/data/local/tmp/hzxr/tools/hzxr.sh"
```

### Test 0: flat screen without a runtime

```powershell
adb shell sh $S flat
adb shell "dumpsys SurfaceFlinger --list | grep hzos_flat"
adb shell sh $S flat-stop
```

Expect `flat stereo is on`, four `hzos_flat_stereo*` layers, and the same desktop in both eyes on black, fixed to the head.
If the images do not fuse, tune `shift=` (pixels towards the nose, may be negative), then `scale=` and `y=`, for example
`flat scale=0.32 shift=40`. Slight curvature at the edges is normal. Nothing is installed.

### Test 1: install

```powershell
adb install -r artifacts\xr\stage\apks\HzosXrPermissions.apk     # must come first
adb install -r artifacts\xr\stage\apks\VrDriver-hzos.apk
adb install -r artifacts\xr\stage\apks\FlatXr.apk
adb shell sh $S install
```

Then restart Android **without leaving the GSI**, because a full reboot returns to stock. Use the script rather than a bare
`stop; start`: that leaves `apexd` stopped and `system_server` hangs waiting for `apexservice` [D].

```powershell
adb shell sh $S restart
adb shell sh $S check
```

Expect only `ok` lines, `ACCESS_SURFACE_FLINGER: granted=true`, and `ro.product.model` equal to `Quest 2`.
After changing only staged files, push them again, run `install`, then `stop` and `start`; no restart is needed unless a
public library list changed. `install` needs about 30 MB in `system_ext`, never overwrites a file it did not create, and `uninstall` removes exactly
what it added.

### Test 2: does the runtime load?

```powershell
adb logcat -c
adb shell sh $S start
adb shell "logcat -d | grep -iE 'nativeInitVrRuntimeService|HzosXrSurface|UnsatisfiedLink|cannot locate|FATAL|DEBUG  '"
```

`start` replaces the v71 `settingsserver`/`vrfocusserver` with the v2.10 ones, with a separate preferences database.
Expect each service to be `found`, a stable `com.oculus.vrruntimeservice` pid, and in order:
`HzosXrRuntime: stock onCreate started off the main thread`, `Initializing RuntimeIPC`, `Initialize ClientMgr`, `Initializing CompositorServer`, `rssdkServer->FinalizeServer`. The broker
should log `Cannot get package_native service` (that is the patch) and then `Connection established`.

### Test 3: does the compositor reach the display?

```powershell
adb shell sh $S status
adb shell "dumpsys SurfaceFlinger | grep -A12 vr_compositor"
```

Expect `HzosXrSurface: createSurface 'vr_compositor' WxH`, `created 'vr_compositor'`, and a `vr_compositor` layer. The
display probably goes black, since the layer covers the desktop. **This is the first real milestone.** The surface may only
be created once the headset is worn or a client connects [?], so if it is missing, continue to test 4 before digging.

### Test 4: OpenXR test card

```powershell
adb shell sh $S client
```

Expect in `logcat -s FlatXr`: `xrCreateInstance: 0`, `xrCreateSession: 0`, `session state 2`, `xrBeginSession: 0`, then
`frame 300, shouldRender=1, xrEndFrame=0`. In the headset: colour bars in a white frame with a moving white block, fixed to the
head. Wear the headset, or cover the proximity sensor; the session may otherwise stay idle.

`adb shell sh $S client world` starts the same test card anchored in **LOCAL** space instead of head-locked VIEW space:
three quads at different positions/depths/yaw (centre 2.4 m ahead, one closer on the left, one farther on the right), so
moving the head shows stereo parallax and room-relative motion. Every 300 frames it also logs
`head pose in LOCAL: result=.. flags=0x.. pos=(..) quat=(..)` from `xrLocateSpace(VIEW, LOCAL, predictedDisplayTime)`.
While the headset is unworn the runtime reports `flags=0x0` (pose not valid) and identity; this log is the direct check
of whether 6DoF head tracking reaches an OpenXR client once the headset is worn.

`adb shell sh $S client shell` starts **HZOS XR Shell** instead: one world-locked 16:9
quad (1.9 x 1.07 m, 1.8 m ahead in LOCAL space) whose surface is filled by an Android
VirtualDisplay hosting `org.hzos.shell/.XrShellActivity` (HZOS Shell + the real v71
Navigator dock + Library). It needs the secondary-display feature XML installed and a
reboot; see `docs/XR_SHELL.md` for the full data path, the required
`android.software.activities_on_secondary_displays` feature, and verification logs.

### Test 5: Android on the head-locked screen

```powershell
adb shell sh $S client desktop                  # logs "virtual display id: N"
adb shell am start --display N -n <package/activity>
```

### Back to normal

`adb shell sh $S stop` restores the v71 daemons and their database. `ro.vros.build.version=210` stays set until reboot and can
change how v71 apps behave, so do not judge v71 panels in the same session. `HZXR_KEEP_VERSION=1` skips setting it.

## Failure matrix

| Symptom | Likely cause | Next step |
| --- | --- | --- |
| Test 0: `mirrorDisplay failed` | Not root, or the display is off | `adb root`, wake the device |
| `INSTALL_FAILED_DUPLICATE_PERMISSION` | Another package defines one of the permissions | The message names it. Exclude it in `requested_permissions()`, as is done for `READ_FOCUS_STATE` |
| `INSTALL_FAILED_UPDATE_INCOMPATIBLE` | A differently signed copy is installed | `adb uninstall` that package |
| `library "libhzos.meta.so" not found` | Zygote has not re-read the public library lists | `restart`, then `check` |
| `cannot locate symbol` | Library differs from the staged set | Compare with `link_report.json`; look for files `install` reported as `kept existing` |
| Framework hangs after `stop; start` | `apexd` was not restarted | `adb shell start apexd` |
| `connectInfo invalid`, `ipc_Initialize FAILED: 1` | The broker is down | `status`; look for a broker tombstone. The installed file must match `stage_manifest.json` |
| SIGSEGV with a tiny `pc` straight after an interface call | Another method Meta added to an AOSP AIDL | Find the slot with `xr/tools/fn.py` at the tombstone's `lr`, then add to `CODE_PATCHES` |
| `NoClassDefFoundError` | A class from another Meta jar | Add the jar to `FRAMEWORK_JARS`, rebuild `apks` |
| `Timeout executing service` for VrRuntimeService | The old APK is still installed | `logcat -s HzosXrRuntime` must show `started off the main thread`; reinstall `VrDriver-hzos.apk` |
| `register listener denied due to lack of permission` still spins | `hzxr_prefs.so` is not loaded | Look for `HzosXrPrefs: per-key permission lookup overridden`; push, `install`, `stop`, `start` |
| `make sure app key is defined` | The key itself is missing from the database, a different check | Harmless unless it spins; note the keys |
| Hangs before `Initialize ClientMgr` | Waiting for a binder service | `debuggerd -b $(pidof com.oculus.vrruntimeservice)` |
| Broker: `Unable to determine unique package` | It cannot map the caller's uid to a package | Check `pm list packages -U com.oculus.systemdriver` |
| `SurfaceFlinger refused the surface`, or no layer listed | `ACCESS_SURFACE_FLINGER` not granted | Reinstall the staged APK, run `check` |
| No `HzosXrSurface` line, but a `SurfaceForger` or Strata error | Strata path selected | `getprop persist.oculus.strata.disable` must be `true`; restart the runtime |
| `Unsupported device` | `ro.product.model` is not `Quest 2` | `tools/setro ro.product.model "Quest 2"`, then restart the runtime |
| Layer exists, picture frozen or black | Front-buffer mode with this SurfaceFlinger | `setprop debug.hzos.xr.shared_buffer 0`, restart. Then try `auto_refresh 0` |
| Picture rotated or in one half | Panel orientation | Note the `createSurface` size, take a photo |
| Session never leaves state 1 | Focus or proximity | `dumpsys vrfocus`, wear the headset |
| Crash in `Surface` during test 5 only | Stock RIPC library builds a `Surface` with Meta's object size | Known remaining ABI risk; keep the tombstone |
| `waiting for display`, vsync timeouts | Panel off or no vsync source | `input keyevent KEYCODE_WAKEUP`, retry |

## Risks and unknowns

- `start` waits up to 60 s for `HzosXrRuntime: stock onCreate finished`. About 10 s of that is `WarpThreadInit` waiting for a
  first vsync, which an idle display does not produce [I].
- Meta also inserted a method into `IPermissionController` at `+0x38`. The call sites that could be resolved use `+0x20` and
  `+0x30`, which match the GSI [V]. `vrfocusserver` keeps its interface pointers, so its later calls were not all traced [?].
- Tracking is not needed for a head-locked quad in principle, but the runtime may refuse a session without it [?].
- Three stock libraries still build `libgui` objects from Meta's headers: `libhzos.meta.so` (`SurfaceTexture`),
  `libosndk.libripcmanager.lazy.so` and `libsurfaceforge.so` (`Surface`). The basic path is not expected to use them [I].
- Stock compositor threads use Meta-only real-time scheduling permissions. Expect dropped frames at first.
- With no calibration data in the GSI's `/data`, the runtime should fall back to its default lens mesh [I].
- Anyone can sign with the AOSP test key, so this is only for the one-shot test GSI.

## Files

| Path | Purpose |
| --- | --- |
| `xr/stage.py` | Extract, patch, link-check, repackage and sign |
| `xr/elfpatch.py` | In-place `DT_NEEDED`/`SONAME` edits |
| `xr/runtime/` | Off-main-thread start of the runtime service, with a compile-time stub |
| `xr/shim/` | Missing symbols; replacement surface manager; `setro` |
| `xr/java/` | `FlatStereo` (test 0), `RuntimeIpcHelper` |
| `xr/flatxr/` | OpenXR test client; needs no OpenXR loader |
| `xr/scripts/hzxr.sh` | On-device control script |
| `xr/tools/` | `ota_get.py`, `dexview.py`, `fn.py` for further analysis |


## Device verification (2026-12-30, parent, headset on GSI)

Run on the headset after a clean GSI reboot (needed once so zygote reads the updated
`/system/etc/public.libraries.txt`):

```
adb root
adb shell sh /data/local/tmp/hzxr/tools/hzxr.sh install    # after pushing the rebuilt stage tools
# reboot to GSI (boot_kernel_gsi.py)
adb shell sh /data/local/tmp/hzxr/tools/hzxr.sh start
adb shell sh /data/local/tmp/hzxr/tools/hzxr.sh client
```

Observed, in order:

- `hzxr.sh start`: `seeded runtime preference schema for uid 10185`, every daemon `found`,
  `HzosXrRuntime: registered horizonos.os.preferences.PreferencesManager with SystemServiceRegistry
  (... byClass=horizonos.os.preferences.PreferencesManager, byName=horizonos.os.preferences.PreferencesManager, ...)`,
  `HzosXrRuntime: stock onCreate finished in 14249 ms`, runtime pid alive. No `Failed to register with
  PreferencesManager`, no `FATAL EXCEPTION: VrRuntimeInit`.
- `hzxr.sh status`: `vr_compositor_3664x1920#140`, `vr_compositor_protected_3664x1920#142`,
  `vr_compositor_with_depth_test_3664x1920#144`.
- `hzxr.sh client` (`logcat -s FlatXr`):
  `xrInitializeLoaderKHR: 0` -> `xrNegotiateLoaderRuntimeInterface: 0` ->
  `xrEnumerateInstanceExtensionProperties -> 0, count=206` -> `enabling 1 extensions (create_instance=0 gles=1 swapchain=0)`
  -> `xrCreateInstance: 0` -> `xrGetSystem: 0` -> `graphics requirements: 0` -> `xrCreateSession: 0` ->
  `xrCreateReferenceSpace: 0` -> `xrCreateSwapchain: 0` -> `xrEnumerateSwapchainImages: 0` ->
  `session state 5` (focused) -> `xrBeginSession: 0` -> `frame 0, shouldRender=1, xrEndFrame=0` ->
  `frame 300/600/900/1200/1500, shouldRender=1, xrEndFrame=0` (about 60 fps for 25 s, then left running while
  the screenshot was taken). No fatalities in `com.oculus.vrruntimeservice` or `com.hzos.flatxr`.
- `screencap` while the session was live shows the compositor's stereo output: the colour-bar test card quad in a
  white frame in both the left and right eye (`evidence/xr-openxr-testcard.png`).
- Afterwards `hzxr.sh stop` restored the v71 `hzos_settingsserver` / `hzos_vrfocusserver` and the display was
  put back to sleep (`mWakefulness=Asleep`).

Not yet verified: test 5 (Android virtual display on the head-locked quad via `hzxr.sh client desktop`), the
runtime's own `always-on`/home environment, input from controllers/hands into sessions, and behaviour across a
reboot without `hzxr.sh stop` (the v71 daemons then start against the v2.10-modified preferences copy; it worked
during bring-up but was not re-checked).

Note for tests: `ro.vros.build.version=210` stays set until reboot after `start`, so v71 panels should not be
judged in the same boot. FlatXr.apk now bundles the staged `libripcclient.oculus.so` (~6 MB) because a data app's
linker namespace cannot dlopen the system_ext copy by name.

## 6DoF head pose: the MemoryBrokerService fix (2026-12-30)

Symptom: the OpenXR session ran and presented frames, but `xrLocateSpace(VIEW, LOCAL, ...)` returned
`flags=0x0` (no orientation, no position) and the world-locked cards stayed frozen even though trackingservice
reported valid 6DoF (`6DOF Valid: Yes`). The runtime gets its head pose from OSSDK `HeadTracker`, i.e. from the
MemoryBroker shared-memory region `HEAD_TRACKER` (and `HAND_TRACKER` for hands), not from the tracking binder
directly.

Two problems had to be fixed:

1. **No broker.** `oculus.internal.tracking.IMemoryBrokerService/default` is normally registered by stock
   system_server (`Oculus` framework -> `memorybroker::registerService()`). The GSI's AOSP system_server never
   does, so hosts could not register their shared-memory regions and every lookup returned null.
   `xr/tools/memorybroker_daemon.cpp` (`hzxr_memorybroker`, started at `on early-boot` by
   `xr/init/hzxr_memorybroker.rc`) now registers the minimal `interoperable_volumetric_window` stub the
   library waits for and calls `memorybroker::registerService()` from the staged v2.10 `libmemorybroker.so`.
   A root probe (`headtracker_probe`) then got `getHeadTrackerState: ok=1` with a real quaternion.
2. **Access gates in `libmemorybroker.so`.** `xr/stage.py` `CODE_PATCHES["libmemorybroker.so"]` patches two
   instructions (file offsets == virtual addresses in `.text`; both verified with `llvm-objdump`):
   - `0x184AC`: `tbz w0, #0, 0x1850c` (bytes `00 03 00 36`) -> `nop` (`1f 20 03 d5`). Skips
     `TrackingApiSuppressor::allows()` throttling (`EX_SECURITY 'request throttled'`); the runtime and
     OpenXR apps are not in Meta's allowlist on the GSI.
   - `0x10F8C`: `cbnz w8, 0x10e34` (bytes `48 f5 ff 35`) -> `b 0x10e34` (`aa ff ff 17`) in
     `MemoryBroker::getMemoryAllocation`. Skips the per-client tracking-access check
     (`Client::hasAccess` at `[x22+0x48]`, driven by AppOps / VR focus through `TrackingAccessMonitor`),
     which can never turn true on the GSI because Meta's system_server tracking-access/focus provider does
     not exist. The branch goes to the *normal* success path (`0x10e34`), which duplicates the registered
     allocation fd and fills the name/size metadata - no fd or size is fabricated.

Without the second patch `getSharedMemoryFileDescriptor` returns `EX_SECURITY 'missing runtime permission(s)'`
(reason 1 is the host's label for "no allocation returned by `MemoryBroker::getMemoryAllocation`", not a
missing Android manifest permission) and the client logs
`MemoryBrokerClient: HeadTracker: failed to remap HEAD_TRACKER ...`. Details and the offline verifier are in
`docs/MEMORYBROKER_FIX.md` and `xr/tools/mb_analysis/`; the permission/specifier analysis is in
`docs/MEMORYBROKER_PERMS.md` and `xr/tools/mb_perms/`.

Device verification after a clean GSI reboot with the rebuilt stage:

- `hzxr.sh client world` (`logcat -s FlatXr`), frame 0 onwards:
  `frame 0, shouldRender=1, xrEndFrame=0, quads=3` and
  `head pose in LOCAL: result=0 flags=0x7 pos=(0.076, -0.155, 0.077) quat=(-0.511, -0.489, -0.485, 0.515)`,
  then `frame 300/600/900/1200` with `flags=0x7` and slowly changing position/quaternion (live IMU/orientation
  and positional pose, not a constant). Session state reached 5 (focused).
- `grep -c 'failed to remap'` over the captured logcat: 0 (previously one line per second for HeadTracker,
  Hands, Face and InputHub). The `Hands` client region now maps too, so hand data will flow once the tracking
  engine itself is enabled (see `docs/TRACKING_BRINGUP.md`).
- Evidence: `evidence/xr-memorybroker-headpose-log.txt` (logcat excerpt, pid 4192 after a fresh boot).

Note: `trackingservice` only produces positional 6DoF while the headset is worn/moving; sitting unused on a
table it can fall back to `3DOF (PosTracked=0, OrientTracked=1)`. The FlatXr `flags=0x7` lines above were
captured right after `hzxr.sh start` while the engine was still in 6DoF. Still open: hand tracking itself
(`frequency_mode zero` in `dumpsys tracking`) and controllers (Bluetooth off, none paired).

## Running together with the v71 HZOS Shell dock/Library: `hzxr_vrfocus_shim.so`

`hzxr.sh start` swaps the v71 `PreferencesService` and `vrfocus` daemons for the v2.10 ones. The hosted
v71 SystemUX dock and Library panel then crashed with `SecurityException` from v2.10
`IVrFocusService.registerVrTopActivityListener` / `getImmersiveApp` (signature-level
`horizonos.permission.*` checks the locally signed panels do not hold), so the dock disappeared whenever
the XR runtime was up. `xr/shim/vrfocus.cpp` (`hzxr_vrfocus_shim.so`, built by `xr/stage.py` `libs`) is
preloaded into `hzxr_vrfocusserver` by `hzxr.sh start`; it overrides
`android::PermissionCache::checkCallingPermission(String16 const&, int32_t*, int32_t*)` and grants only
the v71 UI packages (`com.oculus.systemux`, `com.oculus.panelapp.*`, `org.hzos.shell`, `com.hzos.*`,
`org.hzos.*`); all other callers fall through to libbinder. Device-verified 2026-12-30: with the runtime
running, HZOS Shell shows the real v71 Library Applications page and dock plus the **HZOS XR** pill, and
both the pill and the Library `HZOS Flat XR` tile launch FlatXr world-locked (`flags=0xf`, moving pose,
session focused, 0 failed remaps). The v71 panels' own `PreferencesService` calls still hit the renamed
v71/v2.10 AIDL descriptor (`enforceInterface` warnings, caught exceptions); they do not stop the UI.
See `docs/DOCK_XR_TRACKING.md` for the flow and evidence (`evidence/xr-dock-library-coexist-log.txt`).

Hand-tracking seed: `hzxr.sh start` now also applies `tools/seed_tracking_prefs.sql`, generated at stage
time from `tracking/gen_tracking_prefs_sql.py`. It writes `hand_tracking_enabled=true` to system.db and
`hand_tracking_opt_in=true` to `user0.db` (the v2.10 PreferencesService keeps user/crossUser values in a
per-user DB; writing opt-in only to system.db left the runtime logging `hands are not opted in`). With the
seed in place the runtime logs `going to hand mode since no controllers connected` / `Setting pref store
signal to Hands expecting response from VROS` and retries every 5 s until trackingservice (VROS) answers.
On the table the tracking engine stays `VioInitialization: Skipping: Device is static` (3DoF, no RuntimeIPC
connection), so trackingservice only joins the runtime's RIPC broker after the headset is moved/worn;
confirm hand enabling with a worn run (`docs/TRACKING_BRINGUP.md`).
