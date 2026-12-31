# Controller and hand tracking bring-up

This note adds an offline artifact review and a parent-side device test plan to
[`TRACKING.md`](TRACKING.md). The scripts in `tracking/` are diagnostic; they
do not change pairing, preference, property, or service state. No headset was
connected during this work.

## What the local stock artifacts establish

Evidence below was read from the v2.10 OTA extraction
`artifacts/ota/extracted/q2_52371960014100150` and the v71 UI extraction
`artifacts/v71-ui/51203760112800150`. Presence of a string or API establishes
that a name is in that build; it does not establish a live data path on HZOS.

| Area | Offline evidence | What it does and does not establish |
|---|---|---|
| v2.10 hand settings | `com.oculus.os.platform.jar` has `SettingsManager` keys `hand_tracking_enabled`, `hand_tracking_opt_in`, `hand_tracking_opt_in_v20`, and `hand_tracking_use_iot`. | These are the exact stock preference names; the strings do not prove each key is an independent tracker gate. |
| v71 hand settings | v71 `SettingsPanelApp.apk` and `SystemUX.apk` contain `hand_tracking_enabled`, `hand_tracking_opt_in`, `hands_hand_tracking`, and the route `systemux://settings/hands?setting=hands_hand_tracking`. v71 `VrShell.apk` reads `hand_tracking_enabled` and `hand_tracking_opt_in` with `com.oculus.os.PreferencesManager.getBoolean`. | The real v71 panel is the correct user-facing path. The preference is backed by Oculus `PreferencesManager`, not shown to be an Android `settings` namespace key. |
| Preference backend | v2.10 system_ext init files start `settingsserver` and create `/data/oculus/preferences/db`; the framework refers to `internal.horizonos.os.preferences.IPreferencesService`. | A panel that renders without the matching preference service may not persist or notify the tracker. Confirm the service on the GSI. Do not use `settings put global/system hand_tracking_enabled`: that writes a different store. |
| Native hand selectors | The v2.10 `trackingservice` string table includes `persist.ovr.tracking.handtracking.use_pal`, `persist.ovr.tracking.hand.injection_mode_enabled`, `persist.device_config.aconfig_flags.perception.hzos.perception.access.flags.hand_tracking_legacy_enabled`, and `persist.device_config.hzos_vendor_native.oculus_mobile_handtracking_pal_data_source`. It also includes PAL/legacy feature names in the system services framework. | These exact names are worth recording during a device test. Their presence is not a safe instruction to set them: allowed values, precedence, and effects were not established offline. No generic `handtracking.enable` property was found in the inspected ODM/vendor `build.prop`. |
| v2.10 controller type and runtime | Stock ODM `build.prop` sets `ro.device.feature.tracking.default_controller_type=JEDI`. `system_ext/etc/init/vrdevicemanagerserver.rc` defines init service `vrdevice` for `/system_ext/bin/vrdevicemanagerserver`. v2.10 `VrDriver.apk` is package `com.oculus.systemdriver`; its DEX has `com.oculus.action.OPEN_CONTROLLER_PAIRING` and XRS stream/observe permissions. | This is evidence that the stock system driver/runtime participates in device state and has a controller-pairing action. It does not prove the service is staged or the pairing action works on the HZOS GSI. |
| Vendor controller transport | The stock sensors HIDL includes `IControllerProvider` and `IControllerPerceptionProvider`; its generated strings include `getPairedControllers`, `getAdvertisingControllers`, `getPairingInfo`, `enterPairingMode`, and `pairController`. | The vendor HAL exposes controller-management operations. The actual user-facing pair flow and live GSI behavior still need testing. |
| Android input mapping | Stock ODM has `usr/keylayout/Vendor_2833_Product_5022.kl`, containing `304 BUTTON_A`, `305 BUTTON_B`, `306 BUTTON_C`, and `316 FORWARD`. | Only apply that key layout when `getevent -lp` reports that exact VID/PID. It is not evidence that Touch controllers currently enumerate as Android input devices, nor a complete Touch button mapping. |

No evidence found here establishes whether paired Touch input arrives as Linux
evdev, the Oculus controller/HIDL path, or both. The stock artifacts do not
show a need for an accessibility service. Do not copy a guessed key layout,
pair as generic HID, or synthesize key events to stand in for controller data.

## Parent-side device commands

Use the parent’s rooted ADB session and an explicit serial. From the repository
root in PowerShell:

```powershell
$serial = "<adb-serial>"
adb -s $serial root
adb -s $serial push tracking\controller_check.sh /data/local/tmp/controller_check.sh
adb -s $serial push tracking\handtracking_check.sh /data/local/tmp/handtracking_check.sh
adb -s $serial shell chmod 0755 /data/local/tmp/controller_check.sh /data/local/tmp/handtracking_check.sh
adb -s $serial shell /data/local/tmp/controller_check.sh
adb -s $serial shell /data/local/tmp/handtracking_check.sh
```

To capture live button/trigger events, run this while pressing every control
on both Touch controllers, then press Ctrl-C:

```powershell
adb -s $serial shell /data/local/tmp/controller_check.sh --watch
```

Record the device name, `bus/vendor/product/version`, key and ABS ranges from
`getevent -lp`, the corresponding `dumpsys input` device and sources, and
timestamped `getevent -lt` lines for each button/axis. Keep this output with
the controller pose result. Evdev events prove Linux input only; a controller
pose from the vendor CLI with no evdev event indicates the vendor tracking
path is live independently of Android key delivery.

For first-run tracking service wake-up, use the existing bounded opt-in check
once, then rerun the reports:

```powershell
adb -s $serial push tracking\health_check.sh /data/local/tmp/health_check.sh
adb -s $serial shell chmod 0755 /data/local/tmp/health_check.sh
adb -s $serial shell /data/local/tmp/health_check.sh --wake
adb -s $serial shell /data/local/tmp/controller_check.sh
adb -s $serial shell /data/local/tmp/handtracking_check.sh
```

The scripts call the official controller CLI when available and print service,
Bluetooth, InputReader, camera, shared-region, and relevant log state. They do
not restart the HAL or write settings. If the stock v71 Settings panel is
present, enable Hand Tracking through its Hands section and complete any
consent prompt before the second hand report. Do not use the candidate native
properties above as a substitute for the panel.

## Reading the result

### Controllers

- A `IControllerProvider` registration and named controller map regions alone
  are not a paired controller. Look for a paired/connected status in
  `dumpsys tracking` or the recent provider/tracking log lines, plus changing
  nonempty output from `trackinginterface_cli getcontrollertrackingdata`.
- If `getevent -lp` shows the controller, note its exact VID/PID. `dumpsys
  input` should show the same device and its key/joystick sources. If it is
  VID `2833`, PID `5022`, the stock layout above is a candidate to check;
  compare emitted Linux event codes before deciding what an app should receive.
- If the controller pose CLI advances but `getevent -lt` stays silent, the
  data is reaching the vendor tracking path, not necessarily Android
  InputReader. If Bluetooth reports paired but neither path reports activity,
  check the `vrdevice`/`com.oculus.systemdriver` state and vendor pairing logs.
- Do not assume AOSP Settings pairing is the stock Touch handshake. The
  v2.10 vendor HIDL provides pairing methods and the system driver contains a
  pairing action, but the end-to-end stock handshake remains unverified on GSI.

### Hands

- Use the actual Settings panel toggle and finish its consent flow. On this
  software, `hand_tracking_enabled` and `hand_tracking_opt_in` are stored via
  Oculus `PreferencesManager`; stock v2.10 has a dedicated `settingsserver`
  and preferences Binder backend. Check those services on the GSI if the
  toggle does not stick or does not change state.
- `IHandTrackingService/default` present, a `HandTrackingStream` mapping, or
  camera-provider registration is only structural evidence. Look for a
  running hand capability and advancing hand status/frame logs while the
  headset is worn and both hands are visible. `dumpsys media.camera` helps
  establish camera-service activity but is not proof that tracker frames are
  consumed.
- Existing `tracking/track_cli.py hand` intentionally has no raw decoder.
  Keep `data_available:false` until the vendor record ABI is established.
- Do not set `hand_tracking_use_iot`, PAL/legacy aconfig flags, or `persist.ovr`
  overrides from a guess. The exact strings were recovered, but accepted
  values and the correct GSI-side preference write channel still need live
  validation.

## Remaining device-only checks

The parent should verify that `settingsserver`/`IPreferencesService`,
`vrdevice`, `com.oculus.systemdriver`, the stock sensors HAL, and
`trackingservice` are actually present on the current GSI; then verify that
both settings survive a restart and that pairing produces live controller
pose. The HZOS flat shell's receipt of Android key or joystick events also
needs an app-level focused-input test. Offline artifact evidence does not
settle any of those results.


## Device verification (2026-12-30, parent, headset on GSI, display asleep, read-only)

Both scripts ran on the headset as root (display stayed asleep); outputs kept in
the temp device-test lane. Summary of what the live GSI reports:

**Controllers**
- `trackingservice` (pid 2598) and `vendor.oculus.hardware.sensors@1.0-service` (pid 1792) are running;
  vendor HIDL `IControllerProvider`, `IControllerPerceptionProvider`, `IControllerTrackingService` are registered.
- One virtual controller input device exists: `/dev/input/event2` named `Quest 2 Touch (stick-free)`,
  `bus=0x0006 vendor=0x2833 product=0x0002`, a KEYBOARD-class device currently exposing only
  `KEY_TAB`, `KEY_ENTER`, `KEY_BACK` (mapped through `Generic.kl`). This is what `trackingservice`/vendor
  exposes to Android when the controller stack is up; no other Touch evdev (no stick/trigger axes) appeared,
  consistent with the controllers being asleep/unpaired at check time (Bluetooth state OFF, `mEnableExternal=true`,
  Bluetooth service not connected; no recent pairing logs).
- `ro.device.feature.tracking.default_controller_type=JEDI`; `trackinginterface_cli` is NOT present on this
  GSI image (`/system_ext/bin/trackinginterface_cli`), so the vendor pose CLI section is empty.
- Interpretation: the vendor controller/tracking stack is alive on the GSI, but a controller must be paired
  and awake (BLE/Bluetooth from the headset UI/companion or the vendor pairing API) before full button/stick
  events appear on the Android input device. Not yet tested toggling Bluetooth on or pairing via the Settings
  panel on GSI.

**Hand tracking**
- `IHandTrackingService/default` is registered by trackingservice; tracking dump shows hand state
  `state_translator: CREATED`, `frequency_mode: zero`, `num_frames_received_hand: 0`, `valid_hand_poses: [0,0]`,
  `camera_fps: 0`, `color_camera_initialized: false`, `running_assets_initialized: false`, calibration not
  loaded; `HandTrackingStream` ashmem regions exist.
- All hand-related properties are unset (no `persist.ovr.tracking.handtracking.use_pal`, no device-config
  overrides). This matches the offline finding: hand tracking is gated by the Oculus `PreferencesManager`
  keys `hand_tracking_enabled` / `hand_tracking_opt_in` (v71 Settings -> Hands, route
  `systemux://settings/hands?setting=hands_hand_tracking`), not by system properties, and the tracker
  stays in CREATED/zero-frequency until that preference is enabled through a working preferences stack.
- Next parent step: with the display awake, open the hosted v71 Settings panel -> Hands and toggle hand
  tracking on, then rerun `handtracking_check.sh` and look for non-zero `frequency_mode`, camera fps and
  frame counters. (The v2.10 `hzxr_settingsserver` currently denies per-key permissions for the XR uid and
  `hzxr_prefs.so` breaks PrefStore upgrade, so preference writes to v71 keys still need the XR Preferences
  fix before this can be confirmed.)

## Offline runtime gate and controller-input analysis (2026-12-30)

This narrows the preference gate from the earlier artifact survey. The shipped
runtime and v71 Settings code expose these independent values:

| Preference / signal | Evidence and role | Bring-up value |
|---|---|---|
| `hand_tracking_enabled` | The v2.10 runtime schema in `VrDriver-hzos.apk!/r/bm.json` declares a boolean default of `false`. The runtime's `libvrruntimeservice.so` has initial-state listeners for it and logs `Tracking Service reports hands DISABLED/ENABLED`. | `true` |
| `hand_tracking_opt_in` | The v71 SettingsPanelApp reads it as a boolean with default `false`. The v2.10 runtime listens to it and logs that it clears stale `hand_tracking_enabled` when the user is not opted in. | `true` |
| `hand_tracking_opt_in_v20` | Declared by the framework SettingsManager, but no v2.10 runtime consumer was found in the inspected driver. | Leave as-is. |
| `hand_tracking_use_iot` | Read by the v2.10 runtime; this selects the tracking backend. It is not the user opt-in or global enable. | Leave at stock value. |
| `hand_tracking_opt_in_consent_decision_time` | Present in the v2.10 runtime preference schema and subscribed to by the runtime; offline evidence did not show it as the enable gate. | Leave at stock value. |
| `multimodal_hands_and_controllers_enabled` | v2.10 runtime preference for simultaneous hands and controllers. It is separate from controller pairing and basic hand enablement. | Leave at stock default for the first test; use `--multimodal` only when testing simultaneous mode. |
| `runtime/gk_bypass_bt_compat_check`, `runtime/gk_bypass_mm_bt_compat_check` | Runtime Gatekeeper signals for bypassing Bluetooth compatibility checks. | Do not set without a recorded compatibility rejection. |

The tracker daemon itself does not contain the Oculus preference-name strings.
It exposes `HandTrackingControl` and hand capability start/stop operations;
`ServiceInputManager` in the runtime owns the preference and opt-in decision.
The daemon also names configuration controls including
`persist.ovr.tracking.handtracking.use_pal`,
`persist.ovr.tracking.hand.injection_mode_enabled`,
`persist.device_config.aconfig_flags.perception.hzos.perception.access.flags.hand_tracking_legacy_enabled`,
and `persist.device_config.hzos_vendor_native.oculus_mobile_handtracking_pal_data_source`.
Their accepted values, precedence, and live effect on this GSI are not
established by static strings, so leave them unset. The first targeted test
should seed only the two `true` values above and see whether the existing
tracker starts its camera path.

Generate the SQL at a caller-selected path. By default it writes the two
required preference values; `--multimodal` adds the optional simultaneous-mode
preference:

```powershell
python tracking\gen_tracking_prefs_sql.py --output artifacts\xr\tools\seed_tracking_prefs.sql
# Optional, separate simultaneous-mode experiment:
python tracking\gen_tracking_prefs_sql.py --multimodal --output artifacts\xr\tools\seed_tracking_prefs.sql
```

Generate the file, then push it to the startup seed path:

```powershell
adb -s $serial push artifacts\xr\tools\seed_tracking_prefs.sql /data/local/tmp/hzxr/tools/seed_tracking_prefs.sql
```

The parent startup script must apply it after `seed_runtime_prefs.sql` and the copied v71 legacy rows,
but before `spawn settingsserver`. The generator is intentionally SQL-only;
do not apply its output while `hzxr_settingsserver` is already running, because
the service caches preference values and listeners. Reapply it on every start,
after the base schema seed. `preferences_check.sh` reads the live DB and the
tracking dump without writing either.

`hand_tracking_opt_in` is not in the v2.10 driver schema resource, so the
runtime-schema seed alone does not create its row. Import the v71 legacy row
before this SQL; the generated `preference_values` upsert has a foreign key and
will fail if that row is absent. Confirm both keys appear in
`preferences_check.sh` before treating the seed as applied.

### Parent hand-tracking test

With the SQL seed integrated in the start path:

```powershell
$serial = "<adb-serial>"
adb -s $serial root
adb -s $serial push tracking\preferences_check.sh /data/local/tmp/preferences_check.sh
adb -s $serial push tracking\handtracking_check.sh /data/local/tmp/handtracking_check.sh
adb -s $serial shell chmod 0755 /data/local/tmp/preferences_check.sh /data/local/tmp/handtracking_check.sh
adb -s $serial shell /data/local/tmp/preferences_check.sh
adb -s $serial shell /data/local/tmp/handtracking_check.sh
```

Run with the headset worn, display awake, and both hands visible to the tracking
cameras. The success evidence is a nonzero `frequency_mode`, `camera_fps` and
frame count in the full `dumpsys tracking` output, valid hand poses, and runtime
logs changing from `OSSDKTRACKING HANDTRACKING HANDS DISABLED` to
`OSSDKTRACKING HANDTRACKING HANDS ENABLED`. If only the runtime log changes but
the daemon stays at zero frames, investigate camera mux/permissions and the
PAL/legacy data source; do not add guessed properties to the SQL seed.
Capture those lines with `adb -s $serial logcat -d | Select-String 'OSSDKTRACKING|Tracking Service reports hands|HANDTRACKING'`.

### Controller pairing and input path

The OTA sets `ro.device.feature.tracking.default_controller_type=JEDI` and the
stock `trackingservice.cfg` enables self-tracked controllers. The vendor
sensors HIDL has controller-provider methods for paired/advertising controller
lists and entering/pairing mode. The v71 SettingsPanelApp contains a
`CONTROLLERS_CONTROLLER_PAIRING` item, and HZOS Shell maps
`systemux://settings/controllers` to that panel. Use the hosted controller
settings flow so it can invoke the vendor pairing path. Android Bluetooth must
also be on; enabling Bluetooth alone is not a Touch pairing operation. The
stock runtime declares `BLUETOOTH_ADMIN` and reads `Settings.Global.bluetooth_on`;
the hosted SettingsPanelApp declares `BLUETOOTH_CONNECT`, `BLUETOOTH_SCAN`, and
`BLUETOOTH_PRIVILEGED`. No controller-pairing preference was identified as a
prerequisite. Do not pair the Touch controllers as generic HID.

Enable Bluetooth and open the hosted controller page with the provided
on-device helper:

```powershell
adb -s $serial push tracking\enable_bluetooth_for_pairing.sh /data/local/tmp/enable_bluetooth_for_pairing.sh
adb -s $serial shell chmod 0755 /data/local/tmp/enable_bluetooth_for_pairing.sh
adb -s $serial shell /data/local/tmp/enable_bluetooth_for_pairing.sh
```

In the panel, choose **Pair Controller** and follow its on-screen instructions
for each Touch controller. Then capture the full Bluetooth state and tracking
dump to files, inspect the saved files, and watch Linux input while pressing
each control:

```powershell
adb -s $serial shell "dumpsys bluetooth_manager > /data/local/tmp/tracking-bluetooth.txt 2>&1"
adb -s $serial shell "dumpsys tracking > /data/local/tmp/tracking-after-pair.txt 2>&1"
adb -s $serial shell "grep -iE 'paired|connected|controller|hands|frequency_mode|camera_fps' /data/local/tmp/tracking-after-pair.txt"
adb -s $serial push tracking\controller_check.sh /data/local/tmp/controller_check.sh
adb -s $serial shell chmod 0755 /data/local/tmp/controller_check.sh
adb -s $serial shell /data/local/tmp/controller_check.sh --watch
```

`dumpsys tracking` must always finish into a file before any filtering; an
early-closing pipe can send SIGPIPE through the dump service and kill
`trackingservice`. `tracking/power_gate.sh` now follows the same rule.

The runtime's controller input path is OSSDK tracking data consumed by
`ServiceInputManager`, then exposed to OpenXR through the active interaction
profile and action state. `getevent` and `dumpsys input` show Android InputReader
events only. HZOS Shell can react to its existing virtual evdev's
`KEY_TAB`/`KEY_ENTER`/`KEY_BACK`; controller pose, trigger, and stick data do
not become Shell keys unless the vendor stack actually emits those Android
events. Confirm both paths separately: inspect controller status/pose and
runtime input logs, then compare with `dumpsys input` and `getevent -lt`. The
current `com.hzos.flatxr` world card is a pose test, not an OpenXR action-input
test; action-state verification needs an input-capable client or a runtime
input dump.

## Scope-correct hand preference seed after headset retest (2026-12-30)

The first headset test disproved the earlier instruction to put both
`hand_tracking_opt_in=true` and `hand_tracking_enabled=true` in `system.db`.
The runtime still reported hands disabled because it reads the opt-in from a
different database file than the one used by that test, then cleared
`hand_tracking_enabled` when the user-scoped value it saw was false.

The native runtime has direct preference registration paths for
`hand_tracking_opt_in` and `hand_tracking_enabled`. Its opt-in read has an
explicit error string, `failed to get initial state for preference
'hand_tracking_opt_in'`, and the stale-state message is emitted when the
runtime does not see opt-in. This is a PreferencesService-backed runtime
preference, not an Android `Settings.Global` value. `hand_tracking_use_iot` is
also read by the runtime, but selects a tracking backend and is not the
user-consent gate; leave its stock default. `hand_tracking_opt_in_v20` has no
direct v2.10 runtime listener in the inspected binary. The consent decision
timestamp is a separate string preference with user scope (`1`), so an
optional test of it also belongs in `user0.db`; its presence alone does not
show that it is required to start the tracker.
No Android settings-provider value or GK key appeared as the direct opt-in
source in this runtime path; the hand-related system properties in
`trackingservice` are backend/data-source selectors with unverified values.
In the stale-clear branch, the runtime checks the subscribed
`hand_tracking_enabled` value and calls the opt-in state helper; a false
opt-in result leads to clearing the enable value. This matches the headset
log that `hand_tracking_enabled` was cleared after opt-in was reported false.

The scope is the key finding. In the v71 PreferencesService database,
`hand_tracking_enabled` is boolean, system scope (`0`), while
`hand_tracking_opt_in` is boolean, crossUser scope (`2`). The v2.10
PreferencesService resolves system scope from `system.db` and user/crossUser
scope from the active user's `userN.db`. The runtime therefore reads
`hand_tracking_opt_in` from `/data/oculus/preferences/db/user0.db`; a true row
in `system.db` does not opt the user in. `hand_tracking_enabled=true` belongs
in `system.db`. The optional `multimodal_hands_and_controllers_enabled` key is
crossUser scope too, so the generator puts it in `user0.db` when
`--multimodal` is requested. The v71 schema also records the opt-in key as
owned by `oculus.preferences.service.legacy`; the generated SQL preserves
that definition and adds read permission for the registered systemdriver UID.

Generate one SQL file that updates both databases (the script is run against
`system.db` and attaches `user0.db`):

```powershell
python tracking\gen_tracking_prefs_sql.py --output artifacts\xr\stage\tools\seed_tracking_prefs.sql
# Optional simultaneous hands/controllers experiment:
python tracking\gen_tracking_prefs_sql.py --multimodal --output artifacts\xr\stage\tools\seed_tracking_prefs.sql
# Optional timestamp experiment; use a timestamp captured from the real Hands consent flow:
python tracking\gen_tracking_prefs_sql.py --consent-time "<captured-value>" --output artifacts\xr\stage\tools\seed_tracking_prefs.sql
```

The runtime UID package row must already exist, as it does after
`seed_runtime_prefs.sql`. `enable_handtracking.sh` applies the generated SQL
only while PreferencesService is stopped. For a manual retest, stop HZXR,
push the generated SQL and helper, apply the seed, then start HZXR again:

```powershell
$serial = "<adb-serial>"
adb -s $serial root
adb -s $serial shell sh /data/local/tmp/hzxr/tools/hzxr.sh stop
adb -s $serial push artifacts\xr\stage\tools\seed_tracking_prefs.sql /data/local/tmp/seed_tracking_prefs.sql
adb -s $serial push tracking\enable_handtracking.sh /data/local/tmp/enable_handtracking.sh
adb -s $serial push tracking\preferences_check.sh /data/local/tmp/preferences_check.sh
adb -s $serial shell chmod 0755 /data/local/tmp/enable_handtracking.sh /data/local/tmp/preferences_check.sh
adb -s $serial shell /data/local/tmp/enable_handtracking.sh /data/local/tmp/seed_tracking_prefs.sql
adb -s $serial shell sh /data/local/tmp/hzxr/tools/hzxr.sh start
adb -s $serial shell /data/local/tmp/preferences_check.sh
```

The current startup path stages this SQL at
`artifacts/xr/stage/tools/seed_tracking_prefs.sql`; `xr/scripts/hzxr.sh start`
applies it after the runtime schema seed and before `spawn settingsserver`.
`tracking/enable_handtracking.sh` is for a manual pre-start apply and refuses
to write while PreferencesService is active. Do not edit either DB while the
service is running; it caches values and registers listeners.

The check script prints the schema and current values in both DBs, the
`hand_tracking_opt_in` permission rows, a full tracking dump captured to a
file, and logcat lines for the initial-state error / stale clearing. Success
means `user0.db` says `hand_tracking_opt_in=true`, `system.db` says
`hand_tracking_enabled=true`, the runtime no longer clears the enable value,
and its log changes to `HANDS ENABLED`. Then verify `dumpsys tracking` reports
nonzero `frequency_mode`, `camera_fps`, and advancing frame counts with the
headset worn and hands visible. If the initial-state error remains, inspect
the legacy schema and current-user DB path before touching native properties.

Controller input remains a separate pairing path. Turn Bluetooth on with
`tracking/enable_bluetooth_for_pairing.sh`, open
`systemux://settings/controllers`, and use the hosted **Pair Controller** flow
so the vendor pairing API can pair Touch. No tracking preference/GK key was
identified as a controller-pairing prerequisite. Runtime controller poses and
buttons flow through OSSDK `ServiceInputManager` into OpenXR actions; Android
evdev/`dumpsys input` only shows events the vendor stack separately exports
(the current virtual device exposes Tab/Enter/Back). Confirm Bluetooth
connection, controller status/pose, OpenXR action state, and Android input
events as separate evidence.
