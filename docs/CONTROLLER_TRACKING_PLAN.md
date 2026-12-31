# Touch controller tracking plan

Offline analysis, 2026-12-30. No headset was used. Evidence tags: **[D]** seen in a saved device capture, **[V]** verified
in the stock binaries, **[I]** inferred, **[?]** needs the device.

## Answer

**The stock process that tells `trackingservice` about controllers is not on the GSI.** It is the system app
`CMSHeadset.apk` (package `com.oculus.os.cm`, "Controller Management Service"). It publishes `OVRRemoteService`, handles
pairing, and pushes each paired controller into `IControllerTrackingService`. Without it the tracker's controller list
stays empty, so the runtime reports `remotes 0` and goes to hand mode.

Three assumptions in the earlier notes are wrong:

| Earlier assumption | What the evidence shows |
| --- | --- |
| Controllers need Android Bluetooth | Quest 2 Touch ("Jedi") uses Meta's own "Pulsar" radio in the SyncBoss nRF52 chip. Android Bluetooth is not in the path [V]. [WIFI_BLUETOOTH.md](WIFI_BLUETOOTH.md) reached the same result separately |
| `/dev/input/event2` "Quest 2 Touch (stick-free)" is Meta's stub | It is **our own** helper, `quest2android-input`, built from `<QUEST2_ANDROID_ROOT>\src\controller\quest2_controller_bridge.c` [V][D] |
| The hosted v71 "Pair Controller" page can pair | Its backend, `OVRRemoteService`, does not exist on the GSI. The settings process retries it several times a second [D] |

**First action:** one read-only command, with nothing to stage. It prints the controllers the headset already knows:

```sh
lshal debug vendor.oculus.hardware.sensors@1.0::IControllerProvider/default > /data/local/tmp/ctl.txt 2>&1
```

"No Touch controllers are paired" has never been checked at this level. Pairing appears to be kept by the SyncBoss chip,
not in Android's `/data`, so controllers paired under stock Quest OS may still be paired here [I].

## How the chain works

```text
Touch controller
  | Pulsar radio, 2.4 GHz
SyncBoss nRF52 MCU                              keeps the pairing slots
  | SPI: /dev/syncboss0, /dev/syncboss_stream0
sensors HAL  /odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service              present, running
  | HIDL IControllerProvider (management and streaming clients)
CMSHeadset   com.oculus.os.cm + libcmsservice-headset.so                         *** MISSING ***
  |  \-- Binder OVRRemoteService: pairing, status, battery    <- pairing_ctl, Settings
  |  \-- follows IVrPowerManager/default for sleep/wake                          *** MISSING ***
  | IControllerTrackingService.setControllerStatus
trackingservice   camera LED tracking ("constellation") + controller IMU         present, running
  | MemoryBroker shared memory (controller pose, InputHub)
XR runtime   ServiceInputManager -> OpenXR actions                               present, sees 0 remotes
```

Android evdev is not part of this path. Controller poses and buttons reach apps through shared memory and OpenXR.

### Evidence

Stock files are from `artifacts/ota/extracted/q2_52371960014100150` (v2.10). Live captures are in
`%TEMP%\opencode\hzos_device_test`.

| Claim | Evidence |
| --- | --- |
| The radio is SyncBoss | `odm:/firmware/syncboss.bin` contains `pulsar_host.c`, `pulsar_ll_host.c`, `PULSAR_NUM_DEVICE_SLOTS`. ODM ships `jedi-*.hex`, `jedi_archive.bin`. Kernel config has `CONFIG_META_SWD_SYNCBOSS_NRF52XXX=y`, `CONFIG_SYNCBOSS_SPI=y` [V] |
| SyncBoss works on the GSI | `syncboss_spi spi1.0: MCU is awake`, `starting stream` [D]; head tracking uses the same chip |
| The HAL reads pairings from SyncBoss | HAL string `Error getting list of paired devices from syncboss`; `libsyncboss.so` exports `syncboss_input_pair`, `syncboss_input_unpair` [V] |
| The HAL can print them | `ControllerProviderEndpoint::debug` (`0x182c70`) and `ControllerProviderImpl::dump` (`0x100680`), which writes `Paired Controllers:` [V]. The call between the two is [I] |
| CMS hosts `OVRRemoteService` | `libcmsservice-headset.so`: `nativeInit` references the name at `0xa9ac8` and constructs `OVR::OS::RemoteService` at `0xa9988` [V] |
| CMS feeds the tracker | `ControllerGlue::updateTrackingServiceControllerStatus`; `ControllerGlue::init` loads `createControllerTrackingFbs` (`0xaf9fc`) from `libtrackingserviceclients.so`, which binds `IControllerTrackingService/default` [V] |
| Nothing else feeds it | A search of v2.10 `system_ext` `bin`, `lib64` and `framework` found the interface only in that client library. ODM has the server side only [V] |
| CMS is absent on the GSI | No `OVRRemoteService` or `cms_hmd_rpc` in `svc_all.txt`, `svc_pal2.txt`, `svclist.txt`. Over 1,300 `Failed to connect to service OVRRemoteService` lines, from `com.oculus.panelapp.settings:settings` where the pid could be traced [D] |
| The tracker is ready but has no controllers | `Controller tracking state: Enabled 1`, empty `Primary Remotes:`, `[Controller #0] ... Not Registered` [D] |
| The runtime agrees | `GetNewConnectedRemotesList, returned true. remotes 0`, then `going to hand mode since no controllers connected` [D] |

So "no controllers connected" means the runtime's connected-remotes list has length 0. It is not a preference,
Bluetooth or evdev check.

### Does v2.10 support Quest 2 Touch?

Yes [V]. ODM sets `ro.device.feature.tracking.default_controller_type=JEDI`, and `trackingservice.cfg` sets
`nice_constellation = "jedi"`. The runtime lists `jedi=2` as a render model and `libvrapiimpl.so` contains
`/interaction_profiles/oculus/touch_controller` and `/interaction_profiles/meta/touch_controller_quest_2`.

## Causes, in order

1. **CMSHeadset is missing. Confirmed.** This alone explains the symptom.
2. **`IVrPowerManager/default` is missing. Very likely the next blocker.** CMS starts with
   `BasePowerMonitor::temporarilyWake()` (`0xd2040`), then follows the power state from this service. Stock hosts it in
   `system_server`; no GSI service list has it. Expect controllers to connect briefly and then sleep [I].
3. **The controllers may not be paired. Unknown.** Step 1 answers it.
4. **Power and light at test time.** With a still headset the tracker falls back to 3DoF, and the dump shows
   `enable_controller_6dof_on_hmd_3dof=0`. Controller position therefore needs the headset worn and moving [D][I].

Not causes: Bluetooth, `use_pal`, the hand-tracking preferences and `last_seen_controller_model_id_*`. The last is written
by the runtime. Leave `use_pal` unchanged during this work so there is only one variable.

## Safety rules for this work

- **Block controller firmware updates before CMS ever starts.** CMS can reflash the controllers (`runFirmwareUpdatePass`),
  and that is permanent. Set `persist.ovr.skipctrlfwupdate=true` first. CMS reads it **once, when the library loads**
  (`0xdf330`), and it makes `HmdTrackedRemoteDevice::requiresFirmwareUpdate()` return false [V]. Setting it later does
  nothing until the process restarts.
- That switch is not proven to cover the "corrupt firmware" path during pairing (`fallbackCheckForCorruptFW`) [?]. Pair
  under stock Quest OS, not on the GSI, unless there is no other way.
- **Do not run the v71 Settings panel against v2.10 CMS.** Both versions use the same interface name with different call
  numbers, so calls land on the wrong function:

  | Code | v71 caller means | v2.10 service runs |
  | --- | --- | --- |
  | 9 | `setWifiRequested` | **`unpairDevice`** |
  | 10 | `setWifiEnabled` | `scanAndPairDevice` |
  | 15 | `scanAndPairDevice` | `setPowerstateTransitionCallback` |
  | 18 | `registerStatusCallback` | `updateDeviceTrackingStatus` |
  | 20 | `setPowerstateTransitionCallback` | **`checkForUpdate`** (firmware) |

  Settings reconnects as soon as the service appears, so disable it first.
- Do not use trackingservice's `InjectionService` / `connectVirtualController`, or feed it a fixed list of controller ids.
  That is a fake controller, not tracking.
- Do not set `persist.ovr.tracking.freepair` or alter the secure-pairing or attachment-authentication code. If pairing is
  refused for those reasons, stop and pair under stock.
- `dumpsys tracking` must go to a file before filtering; a closed pipe can kill `trackingservice`.
- Dumps contain controller ids and serial numbers. Do not commit them.

## Steps

### Step 1. Find out what is already paired (read-only, about a minute)

```powershell
adb -s $serial root
adb -s $serial push tracking\controller_diag.sh /data/local/tmp/
adb -s $serial shell sh /data/local/tmp/controller_diag.sh --press 20
```

Hold both controllers and press A/X, B/Y and the triggers during the 20 seconds. Do not move the thumbsticks.

| Result | Meaning | Next |
| --- | --- | --- |
| Two entries under `Paired Controllers:` | Pairing survived | Step 3 |
| Entries, and key events on `event2` | The radio is also streaming real button data | Step 3 |
| Empty list | Not paired | Step 2 |
| No `Paired Controllers:` section | The HAL dump needs different arguments, or the HAL is unwell | Read `hal-controllers.txt`, then `lshal` |

No key events proves nothing by itself, because the radio may be idle without CMS. The script only reads. Its filters
were checked against saved tracking dumps, but the `lshal` output format is unseen.

### Step 2. Only if nothing is paired: pair under stock Quest OS

Reboot to stock, pair both controllers in the normal way, confirm they track, then boot the GSI again and repeat step 1.
This uses Meta's complete pairing and firmware flow and needs no new code. If the list is still empty on the GSI, pairing
is not kept in SyncBoss after all; use `pairing_ctl` in step 5.

### Step 3. Offline: stage CMS and the power service

This is new work in `xr/`, for the parent or a follow-up agent.

| Item | Source or detail |
| --- | --- |
| `CMSHeadset.apk` | `system_ext/priv-app/CMSHeadset/`, SHA-256 `73bc5b642a8867e3a90f0bc975cea38a94a15c381fb0df56f89ae69f8c055a2a` |
| `libcmsservice-headset.so` | `system_ext/lib64/`, SHA-256 `a0416a9ef079523eef8eb99aa62c85d10ba84ac1c0a8111856c0850224637b1c` |
| Library closure | 26 `system_ext` libraries, including the one above, are not staged yet: 5.5 MB in total, listed in the appendix |
| Framework classes | `com.oculus.os.platform.jar` and `hzos-framework.jar`, the same two already added to VrDriver. One class, `horizonosx/os/HorizonOsSdkVersion`, is in none of the extracted jars [?] |
| Tools | `system_ext/bin/pairing_ctl` (SHA-256 `1357d5d7a77d94a839756f1fc0809f9313e6db5a6bc628efa6098d3a0b275a6c`) and `rstest` |

Put the libraries in `hzlibs` on `/data`, as for `mrsystemservice`, because the GSI `/system` is full. Run the existing
`link_check` over them first.

**How to host it.** A normal `adb install` is likely to fail. The library needs private platform libraries
(`libhidlbase`, `libbinder`, `libutils`) that an app installed on `/data` cannot load, and Android drops `persistent` for
non-system apps, so nothing would start it: the APK has no activity or service [V][I].

- **A. Private host process, recommended for the first test.** An `app_process` program started by `hzxr.sh` as uid
  `system`, with the CMS and framework dex files appended to its own boot class path and `LD_LIBRARY_PATH` set to
  `hzlibs`. It performs what `HeadsetApplication.onCreate` does: create `ControllerManagementService(context)` and publish
  it. The context wrapper must supply a writable files directory. A crash stays in one process, and it is easy to kill.
  Class-path and linker behaviour are the main unknowns [?].
- **B. Real system app, for later.** Re-sign with the GSI platform key, add the two framework dex files, and expose it at
  `/system_ext/app/CMSHeadset` with an overlay mount before `hzxr.sh restart`. The kernel has `CONFIG_OVERLAY_FS=y`. This is
  closest to stock, but a crash loop in a persistent system app can trigger Android's rescue mode.

**Power service.** Add a small Java service next to `VolumetricStub` that publishes
`oculus.internal.power.IVrPowerManager/default`:

- Interface `oculus.internal.power.IVrPowerManager`: 1 `registerClient`, 2 `unregisterClient`, 3 `acquirePowerStateLock`,
  4 `releasePowerStateLock`, 5 `isPowerStateLocked` [V].
- It calls `IVrPowerManagerClient.onStateChange(int)`, code 1, one-way [V]. States are 1 = STANDBY and 2 = RUNNING
  according to the notes in `<QUEST2_ANDROID_ROOT>\work\agent_reports\metapose_reader_report.md` [I].
- Report the **real** display state: RUNNING while the display is on, STANDBY when it is off. Send the current state on
  registration, then again on each change.

### Step 4. Device: start CMS with guards

Order matters.

```sh
setprop persist.ovr.skipctrlfwupdate true
getprop persist.ovr.skipctrlfwupdate                                   # must print true before going on
pm disable-user --user 0 com.oculus.panelapp.settings
sh /data/local/tmp/hzxr/tools/hzxr.sh start                            # runtime and tracker as usual
# start the IVrPowerManager service, then the CMS host (step 3)
service check oculus.internal.power.IVrPowerManager/default
service check OVRRemoteService
logcat -d | grep -E 'ControllerManagement|ControllerGlue|VrPowerManagerClient|PowerMonitor'
```

Good signs, in order: `ControllerGlue: Enumerating paired controllers`, `VrPowerManagerClient connected to service`,
`Received power state from VRPM`. In trackingservice: `Registering primary controller ... in left slot` and the same for
right.

**Stop at once** (kill only the CMS host) if the log shows `Started firmware update pass` followed by
`Updating controller firmware from`, or any `Firmware update progress`.

| Symptom | Likely cause |
| --- | --- |
| `UnsatisfiedLinkError`, `cannot locate symbol` | Missing library in the closure, or the wrong linker namespace |
| `NoClassDefFoundError` | Framework dex not on the host's class path |
| Service found, controllers connect, then disappear within seconds | Power service missing or not sending RUNNING |
| CMS lists controllers but `Primary Remotes:` stays empty | CMS could not load or reach `IControllerTrackingService`; check `libtrackingserviceclients.so` |
| `Primary Remotes:` filled, runtime still `remotes 0` | Shared-memory access; look for `failed to remap` for `InputHub` |

### Step 5. Fallback: pair on the GSI with Meta's own tool

Only if step 2 fails, with the firmware guard confirmed and CMS running. Hold the pairing buttons on one controller
(left: Menu + Y; right: Oculus + B) until its light blinks, then run:

```sh
LD_LIBRARY_PATH=/data/local/tmp/hzxr/hzlibs:/system/system_ext/lib64 pairing_ctl start --auto --timeout 30 --json
```

`pairing_ctl` is the stock v2.10 client, so its call numbers match. `--auto` pairs with **any** controller in pairing
mode; keep others away. Never run `unpair` as a test. The button combinations are from general knowledge, not these files.

### Step 6. Check tracking

Wear the headset, move, and hold both controllers in view in a lit room.

```sh
dumpsys tracking > /data/local/tmp/track_ctl.txt 2>&1
sed -n '/^Combined Controller Host Status/,/^State Manager:/p' /data/local/tmp/track_ctl.txt
logcat -d | grep -E 'GetNewConnectedRemotesList|no controllers connected'
```

Stock `trackinginterface_cli getcontrollertrackingdata json` can print poses, but it crashed on this GSI before the
MemoryBroker fix [D]. It is worth one more try, not a requirement.

Then stop our bridge with `stop quest2android-input`. Otherwise every button press also arrives as Tab, Enter or Back.

### Step 7. Use controllers in the HZOS XR shell

FlatXr currently uses gaze and Volume Down. Once the runtime reports controllers, add an OpenXR action set with bindings
for `/interaction_profiles/oculus/touch_controller`: aim pose, trigger, menu. Keep gaze as the fallback.

A v71 Settings controller page would need a small adapter that translates v71 call numbers to v2.10. Do that last.

## Done when

| Level | Proof |
| --- | --- |
| Paired | Two controllers in the HAL's `Paired Controllers:` list |
| Managed | `OVRRemoteService` found; both controllers stay connected for over 5 minutes with the display on |
| Tracked | Left and right under `Primary Remotes:`; the dump shows IMU samples instead of `No samples have been received` |
| Runtime | `GetNewConnectedRemotesList ... remotes 2`; `no controllers connected` no longer appears |
| App | Changing left and right aim poses with position valid, and trigger state, in an OpenXR client |
| Safe | No firmware update lines; both controllers still work after returning to stock |

## Risks

| Risk | Handling |
| --- | --- |
| Controller firmware rewritten | Property guard before start, log watch, pair under stock |
| Accidental unpairing through v71 Settings | Disable the package before CMS starts |
| CMS host cannot load its libraries | Offline `link_check` first; option B as fallback |
| CMS restarts disturb the sensors HAL | Restart the HAL and runtime together if head tracking stops. The one saved HAL abort (`Failed to leave streaming mode`) was during shutdown, so it is not a known fault |
| Extra load on the tracker | Compare head-tracking rate before and after |

## Still unknown

- Whether the controllers are paired now, and the exact `lshal debug` format.
- Whether pairing really survives in SyncBoss. The evidence is indirect.
- Whether the firmware guard covers the corrupt-firmware path.
- Whether CMS initialises without other Meta `system_server` services, such as the notification proxy.
- Whether Jedi pairing on the GSI needs the device certificate service.

## Appendix: libraries to add

From v2.10 `system_ext/lib64`, needed by `libcmsservice-headset.so` and not in `artifacts/xr/stage` today:

`libcmsservice-headset`, `libdeviceconfig`, `libmaintenancebootutils`, `libmbedtls`, `libnativewakelock`, `libnng`,
`libnotificationproxy_aidl-cpp`, `libodmparfaithelper`, `libovr_softerror_client`, `libpowermonitor`,
`libremotedeviceutils`, `libremoteservice`, `libsensorclientutils`, `libsensortelemetry`, `libsensorutils`,
`libtdigesttelemetry`, `libtelemetry`, `libtelemetryproto_hal`, `libtrackingvendorutils`, `libvrsensors-utils`,
`libwifirpc`, `parfait-aidl-V3-ndk`, `softerror-aidl-V1-ndk`, `vendor.meta.hardware.extension.light-V1-ndk`,
`vendor.meta.hardware.health-V1-ndk`, `vendor.oculus.hardware.maintenanceboot-V1-ndk`.

Libraries expected from the GSI (for example `libprotobuf-cpp-full`, `libstatssocket`, `android.hardware.light-V2-ndk`)
were not checked against the GSI image.

## Parent addendum: verification and first device run (2026-12-30/31)

**Offline verification.** Rechecked against `artifacts/ota/extracted/q2_52371960014100150/system_ext.img` with the repo's
`Ext4Image` reader: `CMSHeadset.apk` is 1,743,209 bytes, SHA-256
`73bc5b642a8867e3a90f0bc975cea38a94a15c381fb0df56f89ae69f8c055a2a`; `lib64/libcmsservice-headset.so` is 1,661,232 bytes,
SHA-256 `a0416a9ef079523eef8eb99aa62c85d10ba84ac1c0a8111856c0850224637b1c`; `bin/pairing_ctl` is 65,928 bytes, SHA-256
`1357d5d7a77d94a839756f1fc0809f9313e6db5a6bc628efa6098d3a0b275a6c`. Parsing `DT_NEEDED` recursively from
`libcmsservice-headset.so` gives 51 v2.10 `system_ext` libraries; 25 are already under `artifacts/xr/stage/system_ext/lib64`
and the remaining 26 are exactly the appendix list, 5,501,936 bytes total (5.5 MB). The 36 libraries not found in v2.10
`system_ext` (GSI/libc/HIDL/AIDL dependencies) remain unchecked against the GSI image.

**Script review.** `tracking/controller_diag.sh` passes `sh -n` on the device and is read-only (`dumpsys`, `lshal debug`,
`getevent`, read-only `sqlite3`, `service check`, `ps`, `logcat -d`). After the first run, the stdout preview of section 2
was changed to print `Paired controller entries: N` plus `[PairedControllerInfo ... <id> ...]` lines with the controller id
masked, and the verdict now reports the count; the full private dump still goes to the output directory. The `--press`
branch was exercised for 3 seconds with no button presses (so it timed out as designed with no key events); real
A/X/B/Y/trigger presses have not been tested by the parent.

**Device result on `<REDACTED_DEVICE_SERIAL>` (fresh GSI after one-shot DSU + temporary `fastboot boot`, runtime and FlatXr shell
running, display awake; all dumps kept private and not committed).**

- `lshal debug vendor.oculus.hardware.sensors@1.0::IControllerProvider/default` answered with `Paired Controllers:` and
  **two** `PairedControllerInfo` entries, both `JEDI`, `disconnected detached update-required mcnt=0 bat=-1 sn= fwver=
  expectedfwver=`. `IControllerPerceptionProvider` lists two JEDI devices, one `LeftHanded` and one `RightHanded`, both
  `ConstellationTracked`. **Pairing survived** the stock -> Kugel -> GSI DSU path, so step 1 lands on "two entries":
  step 2 (pair under stock) is not needed; continue at step 3.
- Controller manager side: `OVRRemoteService`, `cms_hmd_rpc`, `oculus.internal.power.IVrPowerManager/default` and
  `vrpowermanager` are all MISSING; no `com.oculus.os.cm` process. Hosted v71 Settings is running (disable before a
  v2.10 `OVRRemoteService` is published). `persist.ovr.skipctrlfwupdate` is empty. The HAL dump also shows
  `Has streaming session: 1. Has management session: 0`, empty `Streaming session details`, and zero IMU samples.
- Tracker/runtime side: `IControllerTrackingService/default` is found, `dumpsys tracking` shows empty `Primary Remotes:`
  in both blocks and `[Controller #0..#3] ... UNKNOWN, ID: 0x0 (Not Registered, Inactive)` with `IMU: No samples have
  been received`; logcat shows `HANDTRACKING going to hand mode since no controllers connected`. Preferences show hand
  tracking enabled; `bluetooth_on=1` (context only, not on this path).
- Both paired entries are `update-required` with empty `expectedfwver`, so the firmware risk in the safety rules applies
  directly. No pairing, unpairing, property, service, permission or firmware action was taken.

**Power-state constants (parent clarification).** The step 3 bullet that says "1 = STANDBY and 2 = RUNNING" refers to
libsensorclientutils' mapped `PowerState` values, not to the raw `IVrPowerManager` integers. The raw state delivered to
`IVrPowerManagerClient.onStateChange(int)` (filtered by stock `VrPowerManagerService.isClientExposedState`) is 1 =
`STATE_HEADSET_MOUNTED`, 2 = `STATE_HEADSET_UNMOUNTED`, 3 = `STATE_STANDBY`, 4 = `STATE_WAITING_FOR_SLEEP_MSG` (not
exposed; never delivered), 5 = `STATE_WARM_UP`. Disassembly of the libsensorclientutils relayer (`0xa730`, table
`.rodata 0x5dc4`) shows raw 1 and raw 5 map to `PowerState` 2 (RUNNING), raw 2 to `PowerState` 1 (STANDBY), raw 3 to
`PowerState` 0 (SLEEP), and raw 4 is unmapped/rejected (`SensorClientUtils` logs "Received power state from VRPM: %s").
The HZOS power service therefore publishes raw 1 while the display is interactive and raw 3 when it is off.

