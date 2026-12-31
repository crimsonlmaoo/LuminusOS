# Tracking, sensors, and controller bring-up

This note records the stock Quest 2 (`hollywood`) tracking stack and provides
offline-safe diagnostics for the HZOS parent workstream. It does not claim that
controller or hand tracking has been brought up on HZOS. Do not infer working
tracking from a process, Binder name, or shared-memory mapping alone.

## Evidence and confidence

The service inventory and init/VINTF details below come from the local
52371960014100150 stock OTA extraction and stock-process notes. The inherited
handoff records a stock `trackingservice` wake sequence and live head pose data.
The workstream brief says head tracking was partially proven on the legacy GSI
v134. Neither result is a test of the current HZOS build. The following remain
unverified on HZOS/GSI: controller data, hand data, controller pairing, camera
frame flow into VIO/hand tracking, and which sensor streams remain live after
the GSI ABI and policy fixes.

Evidence tags used below:

- **Verified from stock metadata/notes**: present in extracted ODM/VINTF/init,
  or observed on the stock headset in the inherited notes.
- **Observed name only**: a process, Binder name, string, or memory-region name
  exists, but its payload or end-to-end behavior was not established.
- **Hypothesis**: a likely dependency or flow that needs a live GSI check.

The repository calls the target `SM8250/kona`; the inherited local handoff has
an `SM8150` label. `kona` is not enough to identify a loadable kernel-module
ABI. Before enabling modules, reconcile the board ID, exact kernel release,
module vermagic, and OTA build against the device tree. This document does not
settle that naming discrepancy.

## Architecture

```text
 Quest cameras and IMU / motion sensors
                │
                ├── syncboss / sensor kernel path ── sensors HAL ── SensorService
                │                                      │
                ├── camera HAL/provider ── cameraserver│
                │                                      ▼
                └────────────────────────────── trackingservice
                                                   │
                    ┌──────────────────────────────┼──────────────────────┐
                    │                              │                      │
             head pose ring                controller streams      hand stream
                    │                              │                      │
                    └── IMemoryBroker / tracking Binder clients ─────────┘
```

The chart shows the intended shape of the stack. The exact camera-to-tracker
data path and service-to-service call graph are not proven by the current
offline evidence.

### Stock publishers and their roles

| Component | Verified evidence | Bring-up role and caveat |
|---|---|---|
| `/odm/bin/trackingservice` | ODM init service named `trackingservice`, class `hal`, user `system`, groups `system uhid inet audio`, `SYS_NICE`, `trackingPolicy`, RT I/O priority. It publishes tracking AIDL services and the `IDomainPowerGate` Binder service. | Main tracking publisher: head, controller, hand, and other tracking interfaces. Keep its original ODM binary, shared-library symlink tree, init service, Binder labels, and compatible linker dependencies together. |
| `vendor.oculus.sensors-hal-1-0` | `/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service`; its init rc declares `android.hardware.sensors@2.0::ISensors/default`, Oculus `ICameraProvider`, `IControllerProvider`, `IControllerPerceptionProvider`, `IImu`, `IMag`, `IMotionSensorProvider`, `IExternalTimingProvider`, `IZapper`, and a Java power-state interface. The VINTF fragment declares the HIDL sensor service. | Hardware-facing sensor, controller, camera-provider, and timing APIs. The rc says a HAL restart restarts `calibration_svr`, `mrsystemservice`, `sensorproxy`, and `trackingservice`. Do not restart it repeatedly; that also churns its dependents. |
| `trackingservice` Binder services | The stock tracking VINTF fragment lists `ITrackingService/default`, `IControllerTrackingService/default`, `IHandTrackingService/default`, `IFaceEyeTrackingService/default`, `IMemoryBrokerService/default`, `ITrackedObjectService/default`, `ITrackingEnvironment/default`, `ITrackingFidelityModes/default`, and `IHapticsService/default`. Stock notes also list the `IDomainPowerGate/trackingserver` and `dumpsys tracking` publisher. | A VINTF declaration means the interface is expected; confirm the actual service in `service list` before using it. `IMemoryBrokerService` is the client path for protected/shared stream handles. |
| `trackinginterface_cli` | Stock client at `/system_ext/bin/trackinginterface_cli`; documented invocations include `getHeadTrackingData ... json` and `getcontrollertrackingdata ... json`. | Use it for supported head/controller summaries. It uses vendor client libraries and Binder/memory-broker access. `{}` or “no headtrackingdata” can mean the tracker is asleep or the stream has no sample. |
| `/system_ext/bin/mrsystemservice`, `calibration_svr`, `sensorproxy` | `mrsystemservice` path and init rc were observed; the sensor HAL restart hooks name all three dependencies. | Keep the vendor service set and their init triggers. Exact minimum dependency sets for each capability are not established. |
| `cameraserver` and vendor camera provider | Stock process notes report `cameraserver` running. The sensors HAL explicitly declares the Oculus `ICameraProvider`; ODM properties include `persist.vendor.camera.hal=fastpath`. | **Verified:** both the AOSP camera service and a vendor camera-provider interface exist. **Hypothesis:** the provider/camera fast path supplies frames used by VIO and hand tracking. `dumpsys media.camera` and an actual authorized frame client are needed to prove this on HZOS. |
| SensorService | Stock VINTF declares `android.hardware.sensors@2.0::ISensors/default`; on the Android 14 GSI, AOSP SensorService is owned by `system_server`. | Confirm the HIDL registration and actual IMU event delivery with `lshal` and `dumpsys sensorservice`. A live SensorService with zero devices does not prove IMU delivery. |

### Memory regions and decoder status

The stock `trackingservice` map inventory names `TS_HEAD_TRACKER_DEFAULT`
(8,192 bytes), `TS_CONTROLLER_TRACKING_RIGHT`,
`TS_CONTROLLER_TRACKING_LEFT`, `TS_CONTROLLER_TRACKING_COBALT0`,
`TS_CONTROLLER_TRACKING_COBALT1`, `TS_CONTROLLER_TRACKING_STYLUS`, and
`HandTrackingStream`. The head ring has a separately documented 0xa0-byte
`HeadTrackingStateV5` record stride. Do not transfer that head layout to other
streams.

Offline string/map analysis did **not** establish controller or hand record
size, stride, offsets, sequence-lock rules, or a safe raw-memory decoder. The
tracking binary contains controller/hand service and stream names, but that is
not enough to infer a payload. `tracking/track_cli.py controller` asks the
official client to decode controller data; its `hand` command reports the
service and mapped-region inventory and deliberately returns
`data_available:false` until a valid hand decoder is established.

## What must be alive for each capability

These are bring-up checklists, not guarantees that every item is sufficient.

| Capability | Required publishers and supporting paths | First useful evidence |
|---|---|---|
| IMU / Android sensors | Stock sensors HAL, matching HIDL VINTF entry and `libfmq`/EventFlag ABI; sensor devices and driver path; `system_server` SensorService. | `lshal` shows `android.hardware.sensors@2.0::ISensors/default`; `dumpsys sensorservice` lists real sensors and reports events when requested. |
| Head 6DoF | Sensors HAL and its IMU/motion provider; `trackingservice`; calibration/system helpers; camera/VIO path. DSP RPC services may be needed if the selected SLAM backend uses Hexagon (**hypothesis**). | Power gate reaches `RUNNING`; `dumpsys tracking` reports running; `trackinginterface_cli getHeadTrackingData ... json` returns changing, timestamped pose data. |
| Touch controller pose | Head-tracking dependencies plus active controller transport/pairing, `IControllerProvider` and `IControllerPerceptionProvider`, `IControllerTrackingService`, and controller shared stream. | Controller service present, controller connected/streaming in tracking diagnostics, and official CLI returns changing controller data. Region presence alone is insufficient. |
| Hand pose | Head-tracking dependencies plus working camera provider/camera pipeline, hand service, and `HandTrackingStream`. Whether cameraserver is on the exact tracker data path is still a **hypothesis**. | `IHandTrackingService/default` present, camera stream active, hand stream status/data advancing, and a protocol-aware client consumes it. The current tools only report service and map presence. |
| Face/eye | Declared face/eye Binder interface and corresponding physical sensors/vendor implementation. | Do not infer Quest 2 face/eye hardware from the generic interface declaration. Confirm hardware and a live supported client first. |

`trackingservice` being asleep is normal when idle/unworn. The stock wake
sequence requests Standby (transaction 2), waits one second, then Running
(transaction 1) on
`oculus.internal.power.IDomainPowerGate/trackingserver` with the descriptor
`oculus.internal.power.IDomainPowerGate`. The inherited notes observed
`dumpsys tracking` move to Running and head data become available. This is a
bounded request, not a persistent keep-awake strategy. `/dev/powerstate_mgr0`
is an AP wakelock device; holding it open alone does not wake tracking.

## Kernel, driver, and firmware dependencies

- The inspected stock module inventory includes `powerstate_mgr.ko`. The stock
  notes identify `/dev/powerstate_mgr0` (major 10, minor 48); its open/release
  path holds/releases an AP wake lock and has no tracking-start ioctl.
- Stock init and sysfs evidence refer to `syncboss0`, `/dev/syncboss*`, SPI
  control, and sensor kernel threads. The kernel source has the driver under
  `drivers/staging/oculus/mcu/syncboss/`; its Makefile builds
  `syncboss_spi.o`, `syncboss_powerstate.o`, `syncboss_nsync.o`,
  `syncboss_miscfifo.o`, and `syncboss_timesync.o` according to Kconfig. HZOS's
  `kernel.env` merges `vendor/oculus_kona_defconfig` and
  `vendor/oculus_hollywood_defconfig`, and the combined config enables
  `CONFIG_SYNCBOSS_SPI=y`, `CONFIG_SYNCBOSS_MISCFIFO=y`,
  `CONFIG_SYNCBOSS_NSYNC=y`, `CONFIG_SYNCBOSS_POWERSTATE=y`, and
  `CONFIG_SYNCBOSS_TIMESYNC=y` (the HZOS fragment explicitly pins all except
  MISCFIFO, which is enabled by `oculus_kona_defconfig`). Those `y` values
  build the listed pieces into the kernel; no `syncboss.ko` should be expected
  or separately `insmod`ed for that configuration. Verify the generated
  `.config` before relying on a kernel build, because the HZOS kernel has not
  yet been compiled or booted.
- `/dev/powerstate_mgr0` is a separate facility. The stock module inventory
  contains `powerstate_mgr.ko`, and the Kona defconfig sets
  `CONFIG_POWERSTATE_MANAGER=m`; this is distinct from built-in
  `syncboss_powerstate.o`. Holding `/dev/powerstate_mgr0` keeps the AP awake,
  but does not itself transition trackingservice to Running.
- The captured module set includes Qualcomm DSP transport modules such as
  `adsp_loader_dlkm.ko`, `apr_dlkm.ko`, `q6_dlkm.ko`, `q6_notifier_dlkm.ko`,
  and `q6_pdr_dlkm.ko`. Prior init analysis says ADSPrpc/CDSPrpc are only
  needed for tracking if the active SLAM path uses DSP. Treat this as a
  conditional dependency and confirm process logs before disabling or loading
  DSP services/modules.
- The module inventory supplied for offline review does not identify a
  dedicated camera `.ko`. Qualcomm camera, CSI, sensor, and image paths may be
  built in or supplied by a different partition/module set. Do not equate the
  `ICameraProvider` Binder interface with a kernel camera driver.
- Preserve the stock QTI Bluetooth HAL/stack, radio firmware, calibration
  files, and vendor configuration from the matching build if investigating
  controller transport. Exact controller firmware filenames and the pairing
  protocol have not been established by the local evidence.

## Controller transport and Android input

**Verified:** the vendor sensors HAL declares controller provider interfaces;
`trackingservice` contains controller tracking components and publishes a
controller tracking service; named left/right controller regions exist in its
memory inventory. AOSP input events observed in the inherited notes were only
the headset power and volume nodes. That observation is not a complete scan of
controller events.

**Not verified:** that Quest 2 Touch controllers expose themselves as standard
Bluetooth HID gamepads, the pairing handshake, controller packet format, and
whether all input buttons arrive through evdev or a Meta Binder/input service.
Do not assume standard HID pairing or map guessed event numbers.

For a parent-side input survey, run `health_check.sh --inputs` and record
`getevent -lp`, `getevent -lt` while pressing each control, and `dumpsys input`.
If Linux evdev reports ordinary key/axis events, add Android key layout data
only after recording the real device name, VID/PID, event codes, and ABS ranges.
Map standard gamepad buttons and axes through the Android InputReader key
layout; verify app-visible `InputDevice`/gamepad state. If stock apps receive
events through Meta's `IInputDataInjection`/IoT input services or an
`OVRRemote` path, retain that real service/protocol instead of synthesizing
success with a generic HID mapping. The strings `ovrRemoteButtons` and the
vendor input Binder names show relevant code exists, but do not prove which
path a paired Quest 2 controller uses.

### GSI versus vendor-framework boundary

- A GSI can potentially run the stock native tracker and expose its Binder
  services if the matching ODM/vendor binaries, libraries, VINTF, init rules,
  linker namespace, FMQ ABI, kernel nodes, and SELinux policy are all present.
  That is the practical route for testing controller pose without first
  porting the complete Horizon UI. It remains a hypothesis until the GSI
  shows a real connected controller and advancing controller samples.
- Bluetooth radio availability alone is not controller support. Android's
  Bluetooth framework and the vendor radio HAL/firmware must be healthy, and
  the stock controller transport/pairing path must be available. An extracted
  vendor init tree contains a QTI Bluetooth HIDL service; check the exact
  service/VINTF/firmware set in the selected OTA before relying on it.
- If pairing is mediated by `com.oculus.systemdriver`, a Meta settings/runtime
  service, or an Oculus-specific Bluetooth protocol, a generic AOSP Settings
  pairing flow or standard HID input driver will not replace it. The exact
  pairing service and packet protocol are not established by this offline
  work. Do not advertise pairing as supported until the actual stock path is
  identified and a paired controller produces live tracking data.
- Controller data may be consumable by HZOS-native apps through the vendor
  controller Binder/memory-broker APIs without porting every Meta UI package.
  Use the official CLI first. A raw shared-memory client needs protocol/ABI
  confirmation and service permissions; it must not guess a record stride.

### Version-matched stock files to preserve

These are path/interface names, not a request to check proprietary files into
this repository. Use the exact set from the chosen OTA and let the vendor blob
extraction rules stage it locally.

| Area | Stock items seen in the local inventory | Why it matters |
|---|---|---|
| Tracking publisher | `/odm/bin/trackingservice`, its `__trackingservice__shared_libs_symlink_tree`, `libhzos_trackinghost.meta.so`, `libtrackingengines.so`, `libvrsensors-hidlwrapper.so`, `libmemorybrokerclient.so`, and `memorybrokerservice-aidl-V2-ndk.so` | Tracking engines, sensor bridge, service registration, memory-broker stream access. |
| Client/API | `/system_ext/bin/trackinginterface_cli`, `/system_ext/lib64/libtrackingserviceclients.so`, `/odm/lib64/libheadtracker.oculus.so`, and matching NDK/AIDL support libs | Official pose query and client interfaces. Keep dependencies from the same vendor release. |
| Sensor/controller HAL | `/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service`, its VINTF/init files, `vendor.oculus.hardware.sensors@1.0.so`, and matching `libfmq`/EventFlag | IMU, camera-provider and controller-provider Binder/HIDL path. |
| Runtime helpers | `/system_ext/bin/mrsystemservice`, plus the exact stock `calibration_svr` and `sensorproxy` binaries/rc/libraries | Sensor HAL declares restart coupling to these helpers and trackingservice. |
| Camera | Matching camera provider/HAL, camera libraries and calibration/firmware files; Android `cameraserver` and camera service policy | Camera-provider publication is not equivalent to frames reaching VIO or hand tracking. |
| Bluetooth/controller transport | Matching Bluetooth framework-facing HAL, vendor controller transport binaries/libraries, firmware and config under the OTA's vendor/ODM partitions | Needed only if the selected stock pairing/transport path uses these files; exact controller-specific filenames remain to be confirmed. |

## Tools

All commands below are for the parent to run during a later device session. No
tool in this workstream was run against a headset here.

### Host-side normalized reader

`tracking/track_cli.py` uses only the Python standard library and requires an
explicit serial so it cannot silently select another ADB device. It never
wakes or restarts services.

```powershell
python -u -X utf8 tracking\track_cli.py controller --serial <adb-serial>
python -u -X utf8 tracking\track_cli.py head --serial <adb-serial> --duration-ms 100
python -u -X utf8 tracking\track_cli.py hand --serial <adb-serial>
```

Controller/head output is a single JSON object with `schema`, `kind`, `ok`,
`data_available`, `data`, and `raw`; if the vendor CLI output is not JSON, the
wrapper preserves it in `raw` and leaves `data` null. `ok` means the command
ran, not that a live pose exists. Hand output includes `service_present`,
`trackingservice_pid`, and named `regions`; `data_available` stays false
because its layout is not known. `/proc/<pid>/maps` access may require root.

Examples when the vendor CLI returns an empty object or when hand is not
decodable (illustrative output shape):

```json
{"schema":"hzos.tracking-cli.v1","kind":"controller","ok":true,"data_available":false,"source":"/system_ext/bin/trackinginterface_cli getcontrollertrackingdata","exit_code":0,"data":{},"raw":"{}"}
```

```json
{"schema":"hzos.tracking-cli.v1","kind":"hand","ok":true,"service":"oculus.internal.tracking.IHandTrackingService/default","service_present":true,"trackingservice_pid":"1234","regions":[],"stream_mapped":false,"data_available":false,"decoder":"unavailable: hand record layout/stride not established"}
```

### Root-side power gate and health report

Push the two shell scripts to a temporary device directory and invoke them
from an already-root shell. The health script is read-only by default.

```sh
adb -s "$SERIAL" push tracking/power_gate.sh /data/local/tmp/hzos-power-gate.sh
adb -s "$SERIAL" push tracking/health_check.sh /data/local/tmp/hzos-tracking-health.sh
adb -s "$SERIAL" shell chmod 0755 /data/local/tmp/hzos-power-gate.sh /data/local/tmp/hzos-tracking-health.sh

# Read state; no wake or restart.
/data/local/tmp/hzos-power-gate.sh status
/data/local/tmp/hzos-tracking-health.sh

# Explicit bounded power transition, then diagnostics.
/data/local/tmp/hzos-tracking-health.sh --wake

# Only if the parent chooses to restart services:
/data/local/tmp/hzos-tracking-health.sh --restart both --wake
```

`power_gate.sh` supports `status`, `running`, `standby`, and `cycle`. The
health script supports `--restart tracking|sensors|both`, `--wake`, and
`--inputs`. A sensors-HAL restart invokes its stock init `onrestart` chain;
expect dependent services to restart too. Neither script changes SELinux mode,
Bluetooth pairing, or persistent properties.

### Expected indicators

| Check | Healthy indicator | Honest failure/idle indicator |
|---|---|---|
| Init/Binder | Tracking and sensors HAL are `running`; tracking and sensor interfaces appear in `service list`/`lshal`. | Missing service or `restarting` indicates init/linker/ABI/dependency failure; a declared VINTF name alone is not publication. |
| Head | Running state and changing JSON pose with recent timestamps. | `SLEEP`, `{}`, “no headtrackingdata”, missing CLI, or permission error must be reported as such. |
| Controller | Controller service plus a changing official CLI payload when a controller is actually connected/streaming. | Empty output or a named shared-memory region does not prove pairing or tracking. |
| Hand | Hand Binder service plus camera stream and a live hand client/stream. | Current tool reports service/maps only; it never says hand data is working. |
| Sensors/camera | SensorService lists real sensors; camera dump shows provider/device state during an authorized camera session. | A running service with no sensor events or camera frames is not a working path. |

## HZOS integration checklist

### Device tree and vendor packaging

- Stage only the matching stock OTA blobs through the existing extraction
  rules; never check proprietary APKs, libraries, modules, firmware, or OTAs
  into the repository.
- Keep the original `trackingservice`, its
  `__trackingservice__shared_libs_symlink_tree`, sensor HAL, client libraries,
  `trackinginterface_cli`, camera/provider pieces, and all required
  `/system_ext` helpers as a version-matched set.
- Preserve the stock tracking AIDL and sensors HIDL VINTF fragments. Validate
  the merged manifest and service registration; do not publish compatibility
  aliases for a different descriptor.
- Keep `odm.trackingservice.rc`, sensors-HAL rc and its `onrestart` hooks,
  `mrsystemservice`/calibration/sensorproxy init fragments, and camera HAL
  service rc in the correct partition. Ensure starts occur after Binder,
  VINTF, linker configuration, data paths, and device nodes are ready.
- Keep stock properties and ownership for controller calibration under
  `/data/vendor/misc/sensors/controllercal`, sensor scratch paths, and camera
  fast path. Add init directory creation only where the original service
  expects it.
- Include the matching `libfmq.so`/EventFlag ABI compatibility fix before
  starting the stock sensors HAL. Preserve the existing narrow liblog shim
  where needed for Meta's `__android_log_buf_assert`; it fixes linkage and
  does not replace the HAL.

### Kernel, nodes, permissions, and policy

- Match the exact stock kernel release, config, DT/DTBO, module vermagic,
  dependency list, and module load order. Verify `/dev/syncboss*`, the sensor
  and camera device nodes, `/dev/powerstate_mgr0`, and `/dev/input/event*`.
- Preserve the stock groups/capabilities from rc: tracking service uses
  `SYS_NICE`; sensors HAL uses `SYS_NICE` and `IPC_LOCK` with a 64 MiB memlock
  limit; the sensors HAL is in `system uhid` groups. Grant only observed node
  access.
- Add/retain correct `service_contexts` entries for Oculus AIDL names and
  `hwservice_contexts` entries for the vendor HIDL interfaces. Preserve vendor
  file labels on ODM binaries/libraries and correct labels for camera, sensor,
  syncboss, input, and power-state nodes.
- Allow the narrowly needed Binder/HwBinder calls, ashmem/memory-broker access,
  camera/sensor device access, and required system properties. Do not make
  `/proc/<pid>/mem` broadly accessible; diagnostic raw reads are root-only.
- Keep SELinux enforcing where the ROM can satisfy policy. Use AVC evidence to
  add specific rules; do not use permissive mode as a tracking fix.

### Runtime acceptance order

1. Check service process stability and linker logs; resolve ABI failures before
   investigating missing tracking data.
2. Verify SensorService and real IMU events; verify camera provider/cameraserver
   state independently.
3. Confirm tracking Binder services and the power gate, then request Running
   and confirm `dumpsys tracking` transitions.
4. Confirm head pose first, then controller pairing/pose, then hand stream.
   Preserve empty/error outputs for any stage that is not working.
5. Capture logs, exact build fingerprint, kernel release, module list, service
   list, and the JSON outputs for later comparison.

## Offline checks and limitations

The Python wrapper is standard-library-only. On the development PC, check it
without ADB using:

```powershell
python -u -X utf8 tracking\track_cli.py --help
python -c "import ast, pathlib; ast.parse(pathlib.Path('tracking/track_cli.py').read_text(encoding='utf-8'))"
```

Shell syntax can be checked with `sh -n` or `bash -n` on a POSIX shell. These
checks do not validate Binder transaction behavior, shell builtins on the
target, SELinux policy, vendor ABI compatibility, camera frames, or tracking
data. No device/USB/ADB test was performed as part of this workstream.
