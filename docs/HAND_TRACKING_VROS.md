# Hand tracking VROS control path

## Finding

The runtime sends a Hands modality request and still receives a disabled
control status. The follow-up PAL test set
`persist.ovr.tracking.handtracking.use_pal=true`. After that, `trackingservice`
published `horizonos.perception.handtracking.IHandTrackingControl/default`,
`IHandTrackingStreamedOutput/default`, and `IHandTrackingDiscreteOutput/default`
(see `svc_pal2.txt`). The runtime nevertheless continued to report hands
disabled, and the hand tracker stayed in `CREATED` with zero frames and zero
pipeline FPS.

The most concrete new failure is in the runtime's PAL hand-data lookup. The
runtime asks FpHalBroker for
`horizonos.perception.tracking.ITrackedDataSource.hands.so`; the device log
shows `dlopen` failing in both the sphal and default namespaces, then
`OSHandDataQuerier` explicitly falling back to OSSDK. This proves the PAL
provider cannot load in the current image. It is a high-confidence PAL-path
failure, but not yet proof that it is the only blocker: the OSSDK fallback also
produced no hand frames, and the runtime still reported the tracking service's
control status as disabled.

The separate `MrSystemServiceIPCServer` failure remains unresolved. The hand
dump also reports `mr_service_connected=false`. There is no direct evidence
that the MR service is required for hand control, but it could affect the
OSSDK fallback and should not be ruled out until the missing PAL provider is
resolved.

## Evidence and call path

The runtime disassembly below is from
`%TEMP%\opencode\hzos_device_test\libvrruntimeservice.so`; virtual addresses
and file offsets match for this binary. The small helper
[`tracking/vros/elf_trace.py`](../tracking/vros/elf_trace.py) can reproduce
string references and instruction windows without a device:

```powershell
python tracking\vros\elf_trace.py "$env:TEMP\opencode\hzos_device_test\libvrruntimeservice.so" `
  --offset 0xced96 --offset 0x12baf3 --offset 0xc50c7 --offset 0xff347 `
  --scan-start 0x400000 --scan-end 0x650000
python tracking\vros\elf_trace.py "$env:TEMP\opencode\hzos_device_test\libvrruntimeservice.so" `
  --around 0x6060f8 --count 60
```

### Runtime request and response

| Runtime address | Evidence | Reading |
| --- | --- | --- |
| `0x6060fc` | Reference to `Setting pref store signal to ` at `0x12b349`. | `ControllerHandsTransitionObserver` is formatting a requested modality for its native input preference-store object. |
| `0x60612c` | Reference to ` expecting response from VROS` at `0xff347`. | The observer is explicitly waiting for a VROS control response. |
| `0x606174` | Calls `0x5569c4` with the store object at `[x19+0x30]` and a string built for the requested modality (`Hands`). | This is a call through the runtime's `InputPreferenceStore` abstraction, not a direct write to a named MemoryBroker region. The callee is indirect/native store code; static disassembly does not reveal its backing transport. |
| `0x606524`, `0x606638` | Update hand-enabled and multimodality state, then dispatch through the store object's vtable. The hand key passed at `0x6065ec` is the `hand_tracking_enabled` suffix in `input_shared_state_hand_tracking_enabled`. | This is runtime input state propagation, separate from merely pre-seeding the persisted boolean. |
| `0x552728`, `0x55283c` | References to `vros_signal` (`0xced96`) and `VROS modality signal ` (`0x12baf3`). | These strings are in the VROS observer/status path. `vros_signal` is not present in the VrDriver preference schema or the captured preference rows; the string alone does not prove a SQLite key. |
| `0x552a0c` | Reads a cached control value at `[x26+0xaa8]`; `1` reaches the enabled branch and `2` reaches the disabled branch. | The status is an explicit control enum, not a bit inferred from whether pose frames happen to exist. |
| `0x552a30`, `0x552a4c` | Logs `Tracking Service reports hands ENABLED` and `New VROS control status: hands enabled`. | Status value `1` is the enabled response. |
| `0x552b0c`, `0x552b28` | Logs `Tracking Service reports hands DISABLED` and `New VROS control status: hands disabled`. | Status value `2` is the disabled response observed on the headset. |
| `0x5e781c`, `0x5e786c`, `0x5e78bc` | `HandTrackingControlInterface.cpp` references. Setters accept interface version `2`; one stores hand state at object offset `+0x68`, another stores multimodality at `+0x6c`; the getter returns these plus two control flags. | This is a dedicated native HandTrackingControl interface. It is distinct from the hand-pose ring. The exact transaction transport is not recoverable from the stripped call sites. |
| `0x541314` | Xref to `Failed to initialize HandTrackingControlInterface!`. The preceding branch skips this log when the returned status bit is set; the failure path logs and cleans up. | This is a concrete runtime-side interface initialization diagnostic. It does not appear in the provided worn-run log excerpts, so those excerpts do not identify interface initialization as the failure. Include it in the next complete log capture. |
| `0x608200` | References `received hand pose data from VROS 10 times without VROS Hands Enabled Status...`. | The runtime has a separate guard for pose data arriving without the control status. The current run is earlier in the pipeline: the tracker dump reports zero hand frames. |

`VROS` is used here as the control/interface name, not as an established Unix
process name. The runtime's status log says the value came from the tracking
service. The shipped `trackingservice` ELF contains both
`oculus.internal.tracking.IHandTrackingService` and
`horizonos.perception.handtracking.IHandTrackingControl`; its
`libhzos_trackinghost.meta.so` dependency registers tracker regions with
MemoryBroker. The runtime's `libtrackingserviceclients.so` exports
`createHandTrackerFbs` and links Binder plus the MemoryBroker client library.
Together these show a control interface and a separate data interface, but do
not prove which exact Binder/RIPC transaction updates the runtime's cached
control enum.

### What the pref store means here

There are two different layers with similar names:

1. `hand_tracking_enabled`, `hand_tracking_opt_in`, and
   `manual_hand_tracking_request_signal` are persisted PreferencesService
   values. On the current image, `hand_tracking_enabled` is system-scope
   (`scope=0`, `system.db`); the opt-in and manual request are cross-user
   (`scope=2`, `user0.db`).
2. `Setting pref store signal to Hands` is emitted by the runtime's
   `ControllerHandsTransitionObserver`. At `0x606174` it passes the modality
   through the native `InputPreferenceStore` object at `[x19+0x30]`. This is
   not a direct write to a named MemoryBroker region. The backing transport is
   unresolved; the string `vros_signal` does not establish a SQLite key or a
   file.
3. The observer separately obtains a VROS hand-control status. At `0x5526a0`
   it calls a virtual getter at slot `+0x48` on the service-hand-state object,
   compares the returned enum with its cached value at `[x26+0xaa8]`, and then
   emits the enabled/disabled logs. This is not a direct read of a pose ring
   or a status bit inferred from incoming poses. The getter's concrete
   transport is not recovered.

The `SetHandTrackingEnabled to 1 but it is already 1` warning means the
persisted/runtime enable bit is already high. It does not mean the tracker
accepted the hand-mode request. The now-published Android control service and
the PAL `ITrackedDataSource` shared library are separate endpoints; neither
name proves that the preference-store setter writes to that endpoint.

Do not add `vros_signal` to either database without finding a schema and
reader for it.

## Tracker start gates

The relevant offline artifacts are the supplied
`trackingservice.bin`, `libtrackingengines.so`,
`libtrackingserviceclients.so`, and the three small vendor tracking host/client
libraries in the same temp directory.

- `trackingservice.bin` has `[HANDTRACKINGGLUE] setup`,
  `[HANDTRACKINGGLUE] handleStateChange muxMode=`, `resumeCapability`,
  `suspendCapability`, `startCameras`, `stopCameras`, and
  `system_setting_enabled` strings. Its control/capability glue receives a
  state change before the hand camera/engine path is activated.
- `libtrackingengines.so` has `UnifiedHandBodyEngine::onStartHand`,
  `setNumCamerasHand`, and `Activate requested, enable cameras?` / `Deactivate
  requested, disable cameras?` messages. Engine activation and camera
  configuration are separate from the existence of a `HandTrackingStream`
  mapping.
- The PAL selector has now been tested. The parent set
  `persist.ovr.tracking.handtracking.use_pal=true`; after reboot,
  `trackingservice` published the three `horizonos.perception.handtracking`
  services. This is direct device evidence that the selector changes the
  active service set, although the exact code path from the property to the
  optional Binder implementation is unresolved. The distinct runtime PAL
  tracked-data-source module still fails to load. The property loader at
  `0x3717a0` also reads
  `persist.device_config.hzos_vendor_native.oculus_mobile_handtracking_pal_data_source`.
  The legacy selector at `0x3719b4` has a boolean default of `1`; the injection
  selector at `0x3716f8` defaults to `0`. Do not change these other selectors
  in the same experiment.
- The latest hand dump has `frequency_mode="zero"`, `camera_fps=0.0`,
  `num_frames_received_hand=0`, `running_assets_initialized=false`,
  `state_translator="CREATED"`, and `mr_service_connected=false`. Earlier
  captures report four camera IDs at about 60 FPS in SensorService and four
  hand cameras configured in tracking logs. Those signs show the camera
  provider exists, but not that hand frames reached `UnifiedHandBodyEngine`.
- Head pose and 6DoF are live with the MemoryBroker patches in place. That
  makes a general broker-registration failure less likely; it does not prove
  the HAND_TRACKER region's status/control path is correct.

### TrackingApiGlue hand-service registration guard

The `TrackingApiGlue` method at `0x155208` keeps its config-record pointer in
`x24`. At `0x157030` it reads byte `[x24+6]` and branches to `0x1577c4` only
when the byte is zero. The true branch references
`TrackingApiGlue registering HandTrackingService` at `0x157044` and proceeds
into service construction.

The direct call site found is `0x179338`. Its setup names `worldTracking` at
`0x1792ac` and stores `1` to source byte `[sp+4]` at `0x1792c4`. Copy helper
`0x15480c` copies that byte from `[x1+4]` to destination `[x0+6]` at
`0x154834`/`0x15483c`. This traced call supplies `1` to the gate. It does not
read a PAL selector or `trackingservice.cfg` to decide the byte.

The `trackingservice.cfg` name is referenced at `0x38f4e4` by a config loader
which logs the selected file and priority-policy fields such as
`normalPriority` and `computePriority`. It is a thread-priority config, not an
identified hand-service enable file. Do not create or edit it to force hand
registration.

The initial boot's service list lacked
`horizonos.perception.handtracking.IHandTrackingControl/default`, despite the
traced constructor path supplying a true byte to the registration gate. After
the PAL-selector follow-up, `svc_pal2.txt` lists the control service and both
hand output services. The property therefore changes publication in practice,
but the exact relationship between that selection and the optional
implementation pointer at `[sp+0x5b0]` is not recovered. Capture registration
logs in any further run:

```sh
logcat -b all -d | grep -E 'TrackingApiGlue registering HandTrackingService|TrackingApiGlue registering HandTrackingGlue|ServiceHost Registering|IHandTrackingControl|HandTrackingControlInterface'
service list | grep -iE 'handtracking|perception'
```

## Tracking service control and PAL data paths

The evidence now identifies two distinct interfaces and a separate dynamic
PAL module:

- The earlier `lc_boot_all.txt` baseline published
  `oculus.internal.tracking.IHandTrackingService/default` but not
  `horizonos.perception.handtracking.IHandTrackingControl/default`.
- After `persist.ovr.tracking.handtracking.use_pal=true`, `svc_pal2.txt` lists
  `IHandTrackingControl/default`, `IHandTrackingStreamedOutput/default`, and
  `IHandTrackingDiscreteOutput/default`, alongside the existing
  `IHandTrackingService/default`.
- Despite that publication, `lc_pal2.txt` still reports
  `Tracking Service reports hands DISABLED` and `New VROS control status:
  hands disabled`. `track_pal2.txt` remains at `frequency_mode="zero"`,
  `camera_fps=0.0`, `num_frames_received_hand=0`,
  `running_assets_initialized=false`, `state_translator="CREATED"`, and
  `mr_service_connected=false`.

In `trackingservice.bin`, the Binder class object for
`horizonos.perception.handtracking.IHandTrackingControl` is at `0x3fa3f0`.
The class setup at `0x3889bc` calls `AIBinder_Class_define` (PLT `0x3d6e90`)
with transaction handler `0x387798`. The generated service-name path formats
`%s/%s` with descriptor and instance `default`. A separate class object at
`0x3fa430` is `oculus.internal.tracking.IHandTrackingService`; its handler is
`0x38ce50`.

The generic service-registration loop around `0x15a150` skips the control
descriptor when its optional implementation pointer at `[sp+0x5b0]` is null.
The now-visible service means the implementation is available in the PAL
configuration, but the precise provider/constructor behind it is unresolved.

The native control Binder stub at `0x387798` exposes these transaction shapes,
but not their semantic method names:

| Transaction | Parcel input | Implementation call |
| --- | --- | --- |
| 1 | one `int32` | virtual slot `+0x30` |
| 2 | one `bool` | virtual slot `+0x40` |
| 3 | two `int32` values | virtual slot `+0x48` |
| 4 | no input | virtual slot `+0x38` |

Do not send a guessed `service call`: the transaction semantics remain
unknown. `IHandTrackingService/default` is not a drop-in alias; its stub has a
separate eleven-transaction dispatcher at `0x38ce50`.

The runtime's cached control enum is refreshed at `0x5526a0` through the
service-hand-state object's virtual getter at vtable slot `+0x48`; the result
is compared with the cache at `[x26+0xaa8]`. The observed values are `1` for
enabled and `2` for disabled, with logs at `0x552a30` and `0x552b0c`.
This identifies the runtime-side status source as an interface getter, not a
MemoryBroker hand-pose ring read. The concrete getter implementation and its
transport are not proven to be this Binder stub.

The `Failed to initialize HandTrackingControlInterface!` string at runtime
`0x541314` belongs to a separate initialization path that requests
`HandTrackingPerformanceManagerControlInterface` and
`PerformanceManagerFeatureInterface` around `0x54128c` and `0x5412ac`. It is
not proof that this runtime attempted the trackingservice Binder descriptor.

### PAL hand-data provider lookup

The PAL path is a separate FpHalBroker shared-library lookup, not a Binder
service registration. In `libvrruntimeservice.so`:

| Address | Evidence |
| --- | --- |
| `0xe21894` | Loads `horizonos.perception.tracking.ITrackedDataSource` (string at `0xe4ad8`). |
| `0xe2189c` | Loads the `hands` instance string (at `0xb122d`). |
| `0xe218a4` | Calls PLT `0xf6eaa0`, resolved by `.rela.plt` to `HzuFpHalBroker_getService`. |
| `0xe22158` | Xref to `HANDTRACKING PAL: broker failed (status=` at `0x101914`. |
| Following failure path | `OSHandDataQuerier` logs `broker failed (status=-1), falling back to OSSDK`. |

The runtime log shows FpHalBroker trying
`horizonos.perception.tracking.ITrackedDataSource.hands.so`, failing to load
it from both the sphal and default namespaces, then falling back to OSSDK.
The exact filename was not found in the current repo artifact tree or the
local `hzos_device_test` artifact directory. That local absence is supporting
evidence only; the device's `dlopen` errors are the direct proof that its
runtime search did not resolve the module.

A service-list entry for `IHandTrackingControl/default` does not satisfy this
lookup. The two interfaces have different names and mechanisms: one is an
Android Binder service published by `trackingservice`; the other is a module
loaded through FpHalBroker to provide tracked hand data.

## Mixed Reality service device-name failure

The parent reports that calibration supplied the GSI name
tdgsi_arm64_ab. The initial parser returned enum 24 at
libmrengine.so:0x22871c. The suggested Quest 2 fallback to enum 39
(AstroHollywood) was tested, then mrsystemservice aborted in
MrEngine_start at 0x36be68.

That later abort is explained by the code: MrEngine_start enters
0x36bc10, masks the supplied enum to one byte at 0x36bc34, accepts only
values through 0x18 at 0x36bc3c, and branches to the error handler at
0x36be68 for 39. 0x36be68 calls 0x6f81d0. The fallback therefore passes
the old unknown-name check but supplies an enum this startup path rejects.
Do not keep or recommend the 0x22871c -> 39 patch.

The tested enum-39 fallback is invalid for this `MrEngine_start` path, and
`MrSystemServiceIPCServer` remains unavailable. That is not the PAL
`dlopen` failure described above. Because the hand querier falls back to OSSDK
when PAL loading fails, and `track_pal2.txt` says `mr_service_connected=false`,
the MR service could still be an independent blocker for the fallback. No
static call link from this failure to the hand-control status has been proven;
revisit it if the PAL module loads but the tracker remains empty.

## Ranked fixes and tests

### 1. Resolve the missing PAL tracked-data-source module

Keep `persist.ovr.tracking.handtracking.use_pal=true` for this test: it is the
setting under which the control and output Binder services appeared. First
locate the exact v2.10 module on the headset and inspect the linker namespace
configuration:

```sh
find /odm /vendor /system /system_ext /product /apex -type f \
  -name 'horizonos.perception.tracking.ITrackedDataSource.hands.so' 2>/dev/null
grep -n -E 'sphal|search.paths|permitted.paths' /linkerconfig/ld.config.txt
```

If found, record the exact path, owner/mode, and hash, then inspect its `DT_NEEDED`
dependencies on the host with the NDK's `llvm-readelf -d`. Determine whether
that path is in the namespace search paths printed above. If the module is
present outside those paths, stage the exact library and its matching
v2.10 dependencies in a namespace-visible location. If it is absent, obtain
that exact library from an authorized local stock v2.10 dump and stage its
complete dependency closure. Do not substitute a stub: FpHalBroker expects a
real `ITrackedDataSource` implementation.

`/odm` is stock read-only. If a runtime overlay is the only way to expose the
matching module at the required path, use a temporary bind mount from a staged
copy and keep the underlying `/odm` bytes untouched. The mount target should
be chosen only after checking `ld.config.txt`; the current evidence does not
establish one exact target directory. Restart the XR runtime using the
existing `hzxr.sh start` flow, then check whether the `not found` errors and
`broker failed (status=-1)` disappear:

```sh
logcat -b all -d | grep -E 'FpHalBroker|OSHandDataQuerier|ITrackedDataSource'
dumpsys tracking | grep -E 'frequency_mode|camera_fps|num_frames_received_hand|running_assets_initialized|state_translator|mr_service_connected'
```

A successful module load is only the first checkpoint. Continue only if the
runtime reports enabled status and the tracking dump advances beyond zero
frequency/frames. If the module loads but hands remain disabled, preserve the
new logs and investigate the OSSDK fallback/MR-service connection separately.

### 2. Use the manual-request preference only as a diagnostic

The schema contains `manual_hand_tracking_request_signal` as a Boolean
cross-user value (`scope=2`) owned by `com.oculus.systemdriver`; it belongs in
`/data/oculus/preferences/db/user0.db`. The current automatic transition
already sends a Hands request, so this is lower confidence than resolving the
missing PAL provider and checking its effect on the existing control endpoint.
It can test whether the manual-request listener reaches the same control path.

Apply before starting `settingsserver`/the runtime (or through a compatible
PreferencesService client that notifies listeners):

```sql
INSERT INTO preference_values (key, current_value)
VALUES ('manual_hand_tracking_request_signal', 'true')
ON CONFLICT(key) DO UPDATE SET current_value=excluded.current_value;
```

Keep the established values as they are:

```text
/data/oculus/preferences/db/system.db  hand_tracking_enabled = true   (scope 0)
/data/oculus/preferences/db/user0.db   hand_tracking_opt_in = true    (scope 2)
/data/oculus/preferences/db/user0.db   multimodal_hands_and_controllers_enabled = false (scope 2)
```

Do not enable multimodality for this diagnostic. Do not change
`hand_tracking_use_iot` or other PAL selectors, or add any `vros_signal` row
by guess.

### 3. Treat the v71 PreferencesService warning as a separate UI issue

The supplied `lc_worn3.txt` warning is emitted by settingsserver PID 3891
while v71 `com.oculus.panelapp.settings` PID 3223 calls with the old
`vros.preferences.IPreferencesService` descriptor. The running v2.10 daemon
expects `internal.horizonos.os.preferences.IPreferencesService`. This breaks
v71 Settings reads/writes but does not explain the current hand failure after
the two values were seeded directly and the v2.10 runtime reports the enable
bit as already true. If the hosted v71 Hands UI is needed, run a compatible
v71 PreferencesService separately; do not replace the v2.10 service that the
runtime uses.

## Patch decision

No binary patch is justified by the current evidence. The PAL failure needs
the matching dynamic provider and dependencies; patching the runtime to ignore
`HzuFpHalBroker_getService` failure or to force cached status enabled would
hide the failure without producing hand data. Do not force the
`0x15a154` null-pointer registration guard: the implementation pointer is
unknown, and the PAL configuration now publishes the endpoint without that
patch. Do not patch trackingservice's `0x157034` condition; the traced
constructor supplies the true byte already. The MR enum fallback reaches an
explicit out-of-range abort.

The existing `libmemorybroker.so` patches remain as documented in
[MEMORYBROKER_FIX.md](MEMORYBROKER_FIX.md).

Best next device action: search for the exact
`horizonos.perception.tracking.ITrackedDataSource.hands.so` module and compare
its location with `/linkerconfig/ld.config.txt`. This directly tests the
runtime's proven PAL load failure. Keep `use_pal=true` during that test because
it is also the configuration in which the hand-control Binder endpoint was
observed.

## Parent device experiment log (round 4)

- `persist.ovr.tracking.handtracking.use_pal true` (persisted across GSI reboot) makes `trackingservice`
  publish `horizonos.perception.handtracking.IHandTrackingControl/default`,
  `IHandTrackingStreamedOutput/default` and `IHandTrackingDiscreteOutput/default` at boot. `xr/init/hzxr_memorybroker.rc`
  now sets the selector `on early-boot`. The endpoint is therefore no longer the missing piece.
- The runtime still loops `Setting pref store signal to Hands expecting response from VROS` /
  `pending modality OS change timed out`, and `OSHandDataQuerier` logs
  `HANDTRACKING PAL: broker failed (status=-1), falling back to OSSDK`. FpHalBroker tries to dlopen
  `horizonos.perception.tracking.ITrackedDataSource.hands.so` from the sphal and default namespaces and fails.
- `find /odm /vendor /system /system_ext /product /apex /data -name '*ITrackedDataSource*'` on the device finds
  nothing, and the v2.10 OTA images (`system_ext`, `vendor`, `system`, `product`, `odm`) and the
  `/odm/apex/com.meta.xr.apex` payload do not contain that module either. The PAL fallback to OSSDK is therefore
  probably normal for this Quest 2 build; the PAL "broker failed" line is not proof of the hand-control blocker.
- Hand-engine boot state (fresh boot, use_pal=true): `UnifiedHandBodyEngine` builds its 4-camera configuration
  (`setNumCamerasHand`, `setCameraConfigurationHand` 0..3) and the exposure control, but the engine never
  receives an activation: `HandTrackingState` stays `CREATED`, `frequency_mode "zero"`, `camera_fps 0`,
  `mr_service_connected false`.
- Direct Binder probes against `horizonos.perception.handtracking.IHandTrackingControl/default` (a small
  platform-binder client built with NDK clang, sending `Parcel::writeInterfaceToken(...)` + one argument):
  transaction 4 (no args) returns status -61 (ENODATA) on this boot; transactions 1 (int32), 2 (bool) and
  3 (int32,int32) return status 0 with an int32 0 reply. Effects in trackingservice logcat: txn 2
  (bool true) logs `NIMBLE:UnifiedHandBodyTracking:ExposureControl: Resetting FMM Notifications!`; txn 3 (1,1)
  logs `... ExposureControl: Hand frequency enabled: true`; txn 1 logs nothing observable. None of them changes
  `frequency_mode`, `state_translator` or starts the hand stream, so these transactions are not a guessed
  "enable hands" switch and must not be relied on.
- Still open: what actually moves the tracking service from "hands disabled" to "hands enabled" for the
  runtime's OSSDK status (the VROS response the runtime waits for), and whether `mr_service_connected`
  (MrSystemService / MrSystemServiceIPCServer) is a prerequisite. `mrsystemservice` itself is not usable here
  (fatal on the calibration device name, deterministic MrEngine_start abort afterwards).

## Parent device experiment log (round 5): MR service runs with ro.product.device=hollywood

- Root cause of `Fatal error: Unknown device name 24.`: `mrsystemservice`/`libmrengine` derives its MR device name from
  `ro.product.device`. On the GSI that is `tdgsi_arm64_ab` -> "Unknown device name"; setting
  `ro.product.device=hollywood` in memory (`tools/setro`, done in `hzxr.sh quest_model` before the daemons start) makes
  it start normally: `MrSystemService: [oculus.internal.IMrSystemService]` is registered, it hosts the RuntimeIPC servers
  `MrSystemServiceIPCServer`, `MrServiceIPCServer`, `OpenXrSupportServer`, and logs `MRSS` calibration warnings
  (`CalibrationClient: Calibration unsuccessful; status code is 2/3`, continues running).
- `xr/stage.py` stages `mrsystemservice` again (DAEMONS -> `hzxr_mrsystemservice`; `libmrengine.so` + `libperfetto_telemetry.so`
  in `stage/hzlibs`, loaded through `LD_LIBRARY_PATH`); `hzxr.sh start` spawns it after the runtime init wait, so the
  runtime finds the endpoint on its next retry.
- Fresh GSI boot + `hzxr.sh start` (`use_pal=true` persistent, `ro.product.device=hollywood` via setro): runtime connects
  `MrSystemServiceIPCServer` (`RipcClientConnection ... SUCCESS`, `PerformanceManagerMRServiceFeatureFidelity: Successfully
  connected to MRSS`). Handtracking perception services (`IHandTrackingControl/default`, `IHandTrackingStreamedOutput/default`,
  `IHandTrackingDiscreteOutput/default`) are registered at boot. `trackingservice` also hosts `MapperOperationsServer`.
- Despite all of that, the runtime still loops `Setting pref store signal to Hands expecting response from VROS` /
  `pending modality OS change timed out` every 5 s, `OSHandDataQuerier` logs `HANDTRACKING PAL: broker failed (status=-1),
  falling back to OSSDK`, and the tracker hand state stays `CREATED`, `frequency_mode "zero"`, `camera_fps 0`,
  `mr_service_connected false`. So MRSS connectivity and the Binder control endpoint are both up but neither answers
  the hand-mode request; the missing VROS hand-enable response is still unidentified.
