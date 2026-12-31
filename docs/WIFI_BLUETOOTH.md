# Wi-Fi and Bluetooth on the HZOS GSI

**Status (2026-12-30):** offline analysis by the research agent plus a parent device run on Quest 2
`<REDACTED_DEVICE_SERIAL>` (see [Parent device run](#parent-device-run-quest-2-1wmhhb66cg1417)). The agent's offline text is
kept intact; the device addendum at the end records what was actually observed and where it differs. Each claim
says where it comes from; "untested" means exactly that.

## Summary

| | Wi-Fi | Bluetooth |
|---|---|---|
| Hardware, kernel, firmware | **Works on earlier GSI boots.** `wlan.ko` loads, firmware reaches `FW_READY`, driver registers | Chip powers on, same sequence as stock |
| Vendor HAL | **Runs** (`android.hardware.wifi-service`) | **Runs** (`android.hardware.bluetooth@1.0-service-qti`) |
| Framework | Should start. Nobody has recorded a scan or `wlan0` on the GSI | **Broken: the app `com.android.bluetooth` is not installed**, so the adapter cannot turn on |
| Likely work left | Turn it on and test. Possibly nothing to port | Make PackageManager see the flattened `com.android.btservices` APEX. No kernel or vendor work |

**Device-run update:** Wi-Fi enables and scans on the headset (join still untested). For Bluetooth, `ro.apex.updatable=false`
in RAM makes PackageManager see the app, and after also granting its denied Android runtime permissions the adapter reaches
`state: ON` (`diag` 0 failed). Joining Wi-Fi and pairing over Bluetooth remain untested. Details in the addendum.
Later changes and what is left are in [Implementation status](#implementation-status-2026-12-31-offline).

Three findings change the plan:

1. **The Wi-Fi HAL that the boot wrapper removes is not the Wi-Fi HAL.** It strips `vendor.oculus.wifi-hal-1-0`, an
   Oculus extension for coexistence and P2P tuning. The HAL that Android uses, `vendor.wifi_hal_legacy`, is untouched.
2. **`bluetooth_on=1` proves nothing.** It is the stored request, not the adapter state. The successful check in
   `tracking/enable_bluetooth_for_pairing.sh` and the "Bluetooth enabled" notes rest on it.
3. **Bluetooth is not what Touch controller pairing waits for.** Controllers use a separate radio behind SyncBoss.
   See [Controllers](#controllers-do-not-use-android-bluetooth).

## Hardware and stock stack

QCA6390 ("Hastings"): Wi-Fi on PCIe (`17cb:1101`), Bluetooth on the UART `/dev/ttyHS0`, power through `/dev/btpower`.
Paths below are from the v2.10 build `52371960014100150`, whose vendor and odm partitions the GSI uses. The v71 build
is not relevant for the radios.

| Part | Stock file or service | On the GSI |
|---|---|---|
| WLAN module | `/vendor/lib/modules/wlan.ko` (qcacld 2.0.81.3G, SHA-256 `7207f8e2...`), loaded on `early-boot` by `init.hollywood.rc`: `modprobe -a -d /vendor/lib/modules/ wlan country_code=0`. It is in `modules.blocklist` so that `insmod_sh` does not load it | Loads, exit status 0 (v117, v121) |
| Built-in drivers | `CNSS2`, `CNSS_QCA6390`, `CFG80211`, `MSM_BT_POWER`, `BT_SLIM_QCA6390`, `RFKILL`, `UHID` | Same in the stock and the HZOS kernel (`artifacts/kernel/hollywood/config`) |
| WLAN firmware | `qca6390/{amss20.bin,m3.bin,regdb.bin,bdwlan.elf}` on the **modem partition**, mounted at `/vendor/firmware_mnt/image` | Mounted from `sde4`; all four load |
| WLAN configuration | `/vendor/firmware/wlan/qca_cld/WCNSS_qcom_cfg.ini` -> `/vendor/etc/wifi/`; `read_mac_addr_from_mac_file=1` | Loads |
| WLAN MAC address | `/vendor/firmware/wlan/qca_cld/wlan_mac.bin` -> `/persist/wlan_mac.bin` | **Missing when the driver probes**, see [/persist](#persist-is-mounted-late) |
| Firmware helper | `cnss-daemon -n -l` | Running |
| Wi-Fi HAL | `vendor.wifi_hal_legacy` = `/vendor/bin/hw/android.hardware.wifi-service`, AIDL `android.hardware.wifi.IWifi/default` | Running (v121 to v127) |
| Supplicant, hostapd | `/vendor/bin/hw/{wpa_supplicant,hostapd}`, AIDL V2 and V1, `disabled oneshot`, started on demand | Untested. All libraries and symbols resolve offline |
| Wi-Fi extension HAL | `vendor.oculus.wifi-hal-1-0` = `/odm/bin/hw/vendor.oculus.hardware.wifi@1.0-service`, HIDL | **Removed** by the wrapper; without that it cannot link |
| Signal helper | `/vendor/bin/wifisighelper` | Running |
| Bluetooth HAL | `vendor.bluetooth-1-0-qti`, HIDL `android.hardware.bluetooth@1.0::IBluetoothHci/default`, implementation `android.hardware.bluetooth@1.0-impl-qti.so` | Running |
| Bluetooth firmware | `/vendor/bt_firmware/image/{htbtfw10,htbtfw20}.tlv`, `{htnv10,htnv20}.bin` | Present (part of vendor) |
| Bluetooth address | `/mnt/vendor/persist/bluetooth/.bt_nv.bin` through `libbtnv.so` | Readable once `/persist` is mounted |
| VINTF | `/vendor/etc/vintf/manifest.xml` and `manifest/android.hardware.wifi*.xml` | Used. v121: `Found android.hardware.wifi.IWifi/default in device VINTF manifest` |
| Features | `android.hardware.{wifi,wifi.direct,wifi.rtt,bluetooth,bluetooth_le}` in `/product/etc/permissions` | `bluetooth` and `bluetooth_le` in the GSI; the wrapper adds `wifi`. No `wifi.direct` |
| Framework | Stock `com.android.btservices.apex`, `com.android.wifi.apex` | `com.android.wifi.capex` (real APEX); **`com.android.btservices` only as a flattened directory** |
| Properties | `persist.vendor.qcom.bluetooth.soc=hastings`, `ro.vendor.bluetooth.hwworkaround=2` (vendor, odm) | Present. Stock's `ro.bluetooth.ble_start_timeout_delay=10000` (system) is absent |

SELinux types, for a later enforcing build: `hal_wifi_default_exec`, `hal_wifi_supplicant_default_exec`,
`hal_wifi_hostapd_default_exec`, `hal_oculus_wifi_default_exec`, `hal_bluetooth_default_exec`, `wcnss_service_exec`,
`wifisighelper_exec`; devices `wlan_device`, `bt_device`, `hci_attach_dev`; data `vendor_wifi_data_file`,
`wpa_data_file`, `persist_bluetooth_file`, `persist_cal_file`. The GSI runs permissive, so labels are not a cause today.

## What earlier GSI boots show

Logs are in `<QUEST2_ANDROID_ROOT>\evidence\prior-gsi-tests`. They ran Meta's kernel with the same vendor partition.

| Evidence | Meaning |
|---|---|
| `attempt-v121-rawring.log`: `cnss: Calibration completed successfully`, `Received QMI WLFW FW initialization done indication`, `Completed event: REGISTER_DRIVER(7) ... ret: 0/0` | Firmware and driver are up on the GSI |
| Same log, 12.2 s: state `0x107`; 23.3 s: `Doing idle shutdown` | Driver probed, then powered down because nothing opened the interface. Normal for Wi-Fi off |
| `attempt-v122-logcat_main-r1.txt`: `Wifi Hal is booting up...`, `cnss-daemon: WLFW service connected`, nl80211 replies | HAL, daemon and driver talk to each other |
| `attempt-v117-rawring.log`: `Could not find android.hardware.wifi.IWifi/default in the VINTF manifest`, then signal 6 every 5 s | An old fault: servicemanager could not read the VINTF data. Gone in v121 |
| `attempt-v121-rawring.log`: `BT_CMD_PWR_CTRL pwr_cntrl:1`, `Turn Bt On`, `bt_gpio= 1121 on: 1 is successful` | The same power sequence as in the stock log |
| v123: `com.android.bluetooth is allowlisted but not present`; v125, v126: `Package not found: com.android.bluetooth` | The Bluetooth app is missing |

**Not shown by any log:** `wlan0`, a scan, a connection, or Bluetooth ON on the GSI. Also,
`artifacts/device-tests/kernel-test-step7.txt` (HZOS kernel on stock) lists six interfaces and no `wlan0`. That list may
have been cut and Wi-Fi may have been off, but it means **Wi-Fi with the HZOS kernel is unproven**. All 27 modules match
its symbol CRCs, so a failure would be a surprise.

## Causes

### Bluetooth: the APEX is invisible to PackageManager

Confirmed in the files, not yet on a v137 boot:

1. `hzos-gsi-test2.img` has 20 `.capex` files in `/system/apex`. `com.android.btservices` is not among them. It exists
   only as `/system/system_ext/apex/com.android.btservices/`, with `app/Bluetooth@UQ1A.240205.004/Bluetooth.apk`.
2. The v137 helper bind-mounts that directory to `/apex/com.android.btservices`. That is enough for the Java libraries,
   so `BluetoothManagerService` starts and `dumpsys bluetooth_manager` works.
3. PackageManager takes APEX apps from `ApexManager`. `ApexManager$1.create()` in the GSI's `services.jar` picks the
   implementation from `ro.apex.updatable`. The GSI's init forces it to `true`
   ([IMAGE_SURGERY.md](IMAGE_SURGERY.md#boot-image-requirement-roapexupdatable)), so the list comes from the real
   `apexd`, which only knows real APEX files.
4. Without the app, enabling has nothing to bind to. Expected log: `BluetoothManagerService: Fail to bind to: Intent {
   act=android.bluetooth.IBluetooth }`. This fits the parent's result (state OFF, service not connected).

The same bytecode holds the way out: with `ro.apex.updatable=false` it uses `ApexManagerFlattenedApex`, which lists the
directories in `/apex`. That is experiment [B1](#b1-bluetooth-app-ram-only).

The unmodified APK is the right one to use. Its certificate (`a6ccc500...`) is the one that the GSI's
`plat_mac_permissions.xml` maps to `seinfo=bluetooth`, and `seapp_contexts` needs that match for user `bluetooth`. A
re-signed APK, or the one from Meta's APEX, would not match. `apex_manifest.pb` names `libbluetooth_jni.so` as JNI library,
so `linkerconfig` should export it. The stack has a HIDL client and finds the stock `@1.0` HAL that way.

### Wi-Fi: no known blocker

The framework needs the `android.hardware.wifi` feature (present), the declared AIDL HAL (present), `com.android.wifi`
(a real APEX), `com.android.wifi.resources` (seen in `evidence/xr-memorybroker-headpose-log.txt`), `wificond`, NetworkStack
(`/system/priv-app/NetworkStack`), netd and `bpf.progs_loaded=1` (v127). So the first step is to switch it on.
[KERNEL_BOOT.md](KERNEL_BOOT.md) says that v137 "cannot confirm Wi-Fi"; that follows from the mix-up in finding 1.

Two things can look like a Wi-Fi fault after a successful connection. The GSI boots with an old clock (logs show 2 January
and 20 December), and TLS fails until the time is set. Meta sign-in is outside this document: a network connection does not
make those services accept the device, and nothing here tries to change that.

### /persist is mounted late

Stock mounts `/persist` at `early-init` with `nosymfollow`. Meta's `libfs_mgr` knows the option, the GSI's does not and hands
it to ext4, which answers `Invalid argument`. The helper has a fix for this that never takes effect in time:
`ensure_ext4_data()` in `apex_setup.c` returns at `userdata_gsi dm not found` in the bootstrap run, *before* it reaches the
`fstab.persist` block. The second run patches the file about 3 s after init needed it.

v134 and v137 cover this with `claude-xr-postboot.sh`, which mounts `/persist` read-only after boot. That is enough for the
calibration and for Bluetooth: `libbtnv` reads with `O_RDONLY`. It is too late for Wi-Fi, because the driver asks for
`wlan_mac.bin` about 12 s after power-on:

```
ueventd: firmware: could not find firmware for wlan/qca_cld/wlan_mac.bin
```

The driver still registers, so this does not block Wi-Fi. The base address is then not the factory one (which one the driver
picks is not known). `boot/profiles` does not handle `fstab.persist` at all, so the HZOS boot shim images would not have
`/persist`, including the camera calibration.

### The Oculus extension HAL

`vendor.oculus.hardware.wifi@1.0-service` manages blocked frequencies, MCC time shares, transmit power and P2P. It passes the
Wi-Fi channel to `IControllerProvider` (`setWirelessFreqBlocklists`) so that the controller radio avoids it. Android Wi-Fi
works without it. It matters for controller latency on 2.4 GHz and for Air Link style P2P.

It lacks two symbols on the GSI: `__android_log_buf_assert` (via `libvrsensors-hidlwrapper.so`) and
`EventFlag::createEventFlag(int, long, EventFlag**)` (via `libeventflaghelper.so`). **It needs both preload libraries**, like
`trackingservice`. The line for `vendor_wifi=1` in `boot/profiles/common/services.cfg` preloads only the first one and
would fail.

### Controllers do not use Android Bluetooth

- `getPairedControllers`, `pairController` and `syncboss_input_unpair` are in the ODM sensors HAL, which links
  `libsyncboss.so` and `libxrcontrollertal.so`. It creates the input device through `/dev/uhid`.
- `/odm/firmware` has separate radio firmware for the controllers (`jedi-app.hex`, `jedi-rf-tester.hex`) and for SyncBoss.
- The pairing calls (`scanAndPairDevice`) belong to the binder service `OVRRemoteService` in `libremoteservice.so`. Neither
  that library, the sensors HAL, nor the app that hosts it contains the word "bluetooth".
- That app is `/system_ext/priv-app/CMSHeadset/CMSHeadset.apk` (`com.oculus.os.cm`, `android.uid.system`, persistent). **No
  file in this repository mentions or stages it.** Stock also has a command line client, `/system_ext/bin/pairing_ctl start`.

So the missing host service is the more likely pairing blocker. What Bluetooth is needed for: gamepads, keyboards, audio, and
the phone companion app. The v71 Settings page may still want Bluetooth on before it shows the pairing entry (untested).
[TRACKING_BRINGUP.md](TRACKING_BRINGUP.md) states that Bluetooth "must also be on"; no evidence for that was found.

## Plan

All steps run on one GSI boot with v137 or `hzos-kernel-diagnostic-gsi.img`. The wrapper restarts the headset after one hour.
A reboot returns to stock and discards every RAM-only change. Change one thing at a time, and run the script before and after.

### 0. Read-only survey

[tools/diag_wifi_bt.sh](../tools/diag_wifi_bt.sh) checks each layer and prints PASS, FAIL or NOTE. It changes nothing. It
redacts MAC addresses, SSIDs and device names, but read `/data/local/tmp/hzos-radio` before committing any of it.

```powershell
adb -s $serial push tools\diag_wifi_bt.sh /data/local/tmp/diag_wifi_bt.sh
adb -s $serial shell sh /data/local/tmp/diag_wifi_bt.sh
```

| ID | Good | If not |
|---|---|---|
| W1 | `wlan` in `/proc/modules` | `getprop vendor.all.modules.ready`; `dmesg` for `disagrees about version`. Repeat with v137 (Meta's kernel). If only the HZOS kernel fails, it is a kernel problem |
| W2 | `REGISTER_DRIVER ... ret: 0` | Look for `could not find firmware for qca6390`; check `/vendor/firmware_mnt` and `cnss-daemon` |
| W3 | `wlan_mac.bin` readable | Check `/data/local/tmp/xr_boot.log`. Not a blocker, see P1 |
| W4 | `IWifi/default` found | `getprop init.svc.vendor.wifi_hal_legacy`. Signal 6 means the VINTF fault of v117 |
| W5, W6 | Feature and service `wifi` present | The wrapper's feature bind failed. Needs a `restart` after it is fixed |
| W10, W11 | Feature `wifi.direct` and service `wifip2p` present | Image without the `wifi.direct` feature (v137 and older) |
| W7, W8 | After enabling: `wlan0`, supplicant registered | See the Wi-Fi step |
| A1, A2 | `apexd.rc` declares `apexservice` | v137 lacks the line: run `start apexd` after every framework restart |
| B1 to B3 | Nodes, HAL process, `IBluetoothHci` in `lshal` | `logcat` for `vendor.qti.bluetooth` |
| **B4** | `com.android.bluetooth` installed | **Expected to FAIL on v137.** Do step B1 |
| B8 | Contacts permissions granted (checked only if B4 passes) | The app was not there on the first boot, so the default grants skipped it |
| B5 | `libbluetooth_jni.so` in `apex.libraries.config.txt` | B1 would fail with `UnsatisfiedLinkError`; use a real APEX (P2) |
| C1 | `OVRRemoteService` registered | Expected NOTE. Controller pairing needs its host, not Bluetooth |

For a manual look: `rfkill` state is under `/sys/class/rfkill`, and `ip link`, `lsmod`, `service list | grep -iE
'wifi|blue'` and `dumpsys wifi` work as usual. Write dumps to a file before filtering.

### W. Wi-Fi

```sh
cmd wifi set-wifi-enabled enabled; sleep 8
cmd wifi status                          # Wifi is enabled
ip link show wlan0                       # present, UP
getprop init.svc.wpa_supplicant          # running
cmd wifi start-scan; sleep 5; cmd wifi list-scan-results | wc -l   # more than the header line
```

Join a network in the Settings app (`am start -a android.settings.WIFI_SETTINGS`), so that the password does not end up in a
shell command or log. Then:

```sh
ip addr show wlan0 | grep -c 'inet '     # 1
ping -c 3 1.1.1.1; ping -c 3 example.com # route, then DNS
date -u                                  # correct within a minute or so of connecting
```

| Result | Next |
|---|---|
| Scan works, joining works | Test off/on, display sleep and wake, and 10 minutes of traffic. Then repeat on the other kernel |
| Enable fails at once | `logcat -d -s WifiHAL WifiNative WifiVendorHal HalDevMgr android.hardware.wifi-service` |
| `wlan0` present, supplicant missing | `logcat -b crash`; `ls -lZ /data/vendor/wifi/wpa` must belong to `wifi` |
| Scan is empty or lacks 5 GHz | `cmd wifi get-country-code`. For the test, `cmd wifi force-country-code enabled XX` with the country you are really in |
| Joined but no address | `logcat -d -s DhcpClient IpClient NetworkStack`, `getprop bpf.progs_loaded` |
| Address but no HTTPS | Check the clock first |

### B1. Bluetooth app, RAM only

`setro` is already staged by `xr/stage.py` and only changes the property in memory. This runs unmodified AOSP code paths.

```sh
T=/data/local/tmp/hzxr
grep btservices /linkerconfig/apex.libraries.config.txt     # must name libbluetooth_jni.so
$T/tools/setro ro.apex.updatable false; getprop ro.apex.updatable      # false
[ -n "$(getprop ro.bluetooth.ble_start_timeout_delay)" ] || setprop ro.bluetooth.ble_start_timeout_delay 10000
sh $T/hzxr.sh restart        # "apexservice: MISSING" is expected in this mode
pm path com.android.bluetooth                               # /apex/com.android.btservices/app/...
```

If the package is there:

```sh
for p in CONNECT SCAN ADVERTISE; do pm grant com.android.bluetooth android.permission.BLUETOOTH_$p; done
cmd bluetooth_manager enable
cmd bluetooth_manager wait-for-state:STATE_ON
dumpsys bluetooth_manager > /data/local/tmp/bt.txt; grep -E 'enabled|state|crashed' /data/local/tmp/bt.txt
```

Success is `state: ON` from `dumpsys`, a running `com.android.bluetooth` process with user `bluetooth`, and a device found in
the Settings app. The `pm grant` lines are a precaution: default permissions are only given on a first boot or an upgrade.

**Device result (see addendum):** the package becomes visible and the adapter starts, but on the GSI the Bluetooth app's
runtime permissions are all denied. `BluetoothPbapService` then crashes the process with a `SecurityException`
(`requires READ_CONTACTS or WRITE_CONTACTS`). Grant the denied runtime permissions as well as the Bluetooth permissions
before expecting `STATE_ON`. `wait-for-state:STATE_ON` should then print `Success` and `dumpsys` should show `state: ON`.

| Result | Meaning |
|---|---|
| Package still missing | `getprop` again, then `logcat -d \| grep -iE 'btservices\|PackageManager.*(Bluetooth\|apex)'` |
| `UnsatisfiedLinkError` | The APEX namespace was not linked. Go to P2 |
| `selinux_android_setcontext` or zygote abort | `seinfo` mismatch: the APK is not the original one |
| App starts, then a start timeout | Read `vendor.qti.bluetooth` lines (firmware download, UART). Compare with stock before blaming the GSI |
| System server does not come up | Reboot. This returns to stock |

Side effects while it is off: system services that APEXes declare in their manifest are not started
(`getApexSystemServices()` returns an empty list), APEX updates are unavailable, and apps of the other flattened APEXes
(`devicelock`, `healthfitness`, `rkpd`) also appear. Rollback: reboot (on the device run, restoring `true` and doing a
framework-only `hzxr.sh restart` left `package`/`apexservice` missing; see addendum).

### O. Oculus extension HAL (after W works)

```sh
grep LD_PRELOAD /odm/etc/init/odm.trackingservice.rc       # shows the two shim paths of this boot
LD_PRELOAD="/odm/bin/vrsensorsctl /odm/bin/display_tool" \
  /odm/bin/hw/vendor.oculus.hardware.wifi@1.0-service >/data/local/tmp/owifi.log 2>&1 &
lshal | grep 'vendor.oculus.hardware.wifi@1.0::IWifi'
```

Use the paths that the first command prints. Pass: it stays up and Wi-Fi still works. Do this after pairing controllers,
otherwise it has no visible effect.

### P. Permanent changes, for the parent to apply

None of these is applied; the files belong to other workstreams.

**P1. Mount `/persist` in time, read-only.** In `patch_helper()` of `tools/device/build_diagnostic_gsi_boot.py`, move the
`fstab.persist` block of `apex_setup.c` into its own function and call it at the start of `main()`, before
`ensure_ext4_data()`. Replace the option in place:

```c
char *pos = strstr(pbuf, "nosymfollow,");
if (pos) { memcpy(pos, "ro,", 3); memmove(pos + 3, pos + 12, strlen(pos + 12) + 1); }
```

Tested offline on the stock file: `noatime,noexec,nosuid,nodev,ro,barrier=1,sync`. The existing code removes 11 of 12
characters and leaves an empty option. `ro` keeps the GSI from writing factory data; init's `mkdir` and `restorecon` calls on
`/persist` then fail harmlessly, as they do now. For the boot shim, the same in `boot/profiles/common/vendor.cfg`:

```
?replace /vendor/etc/fstab.persist nosymfollow, => ro,
```

Pass: no `could not find firmware for wlan/qca_cld/wlan_mac.bin`, and `/persist` is `ro` in `/proc/mounts`.

**P2. Bluetooth in the image**, once B1 has worked:

| Option | How | Assessment |
|---|---|---|
| a. Property | Put `setro` in the GSI and add an rc file in `/system/etc/init`: `on post-fs-data` / `exec u:r:su:s0 root root -- /system/bin/hzos_setro ro.apex.updatable false`. It runs after `perform_apex_config` and before zygote | Smallest step and the same state as B1, with its side effects |
| b. Real APEX | Build `com.android.btservices` from the GSI's own directory with `apexer` and a local test key into `/system/apex` | Cleanest, no side effects. The helper only skips `<name>.capex`, so it must also skip `.apex` |
| c. System app | Copy the APK to `/system/app/Bluetooth` with `lib/arm64/libbluetooth_jni.so` and the allowlist XML | Last resort. `libstatssocket.so` and `libnativehelper.so` are not in `/system/lib64`, so linking is uncertain |

**Updated 2026-12-31:** go straight to (b), see [Bluetooth (B4)](#bluetooth-b4-recommended-change). The original advice was:

Use (a) first, then (b). Do this in `image/build_hzos_gsi.py`: on the headset the system partition was reported full
(`hzxr.sh`). A full HZOS build with normal APEXes does not have this problem. Whichever option is chosen, the B1 device run
also requires the Bluetooth app's denied runtime permissions to be granted at boot (see addendum), otherwise
`BluetoothPbapService` crashes the process before the adapter reaches `ON`.

**P3. Extension HAL.** Give `vendor_wifi=1` in `boot/profiles/common/services.cfg` the same two-library `LD_PRELOAD` as the
sensors HAL. Set it to 1 only after step O.

**P4. Corrections.** `tracking/enable_bluetooth_for_pairing.sh` should wait for `STATE_ON`. `proprietary-files.txt` lists
`vendor/firmware/qca6390/*`, which matches no file: that firmware is on the modem partition. A full HZOS image needs
`android.hardware.wifi.xml`, because `boot/profiles/hzos` has `wifi_feature=0`.

### C. Controllers

Separate task: bring up `com.oculus.os.cm` in the way `VrDriver.apk` was (AOSP test platform key, missing framework classes),
then check `service check OVRRemoteService` and run `pairing_ctl start`. Not analysed further here.

## Risks

- **Partitions.** Nothing here flashes, or writes `/persist`, `misc` or the modem partition. Never edit or replace
  `wlan_mac.bin` or `.bt_nv.bin`; use the headset's own addresses.
- **Restarting Android** (B1) ends the XR session. Run `hzxr.sh start` again afterwards.
- **Unloading `wlan.ko`** to pick up the MAC address late is not recommended. Fix the mount order instead.
- **Shared chip.** The kernel log shows Wi-Fi waiting for the Bluetooth enable pin. Test Wi-Fi again with Bluetooth on.
- **SELinux.** All of this assumes permissive. With `audit=0`, missing denials say nothing about enforcing.
- **Privacy.** Scan lists, SSIDs, addresses and passwords do not belong in `evidence/`.

## Success criteria

| Milestone | Criteria |
|---|---|
| Wi-Fi works | Scan shows networks, joins WPA2 or WPA3, gets an address, DNS and HTTPS work, clock is set, reconnects after off/on and after sleep, on both kernels |
| Bluetooth works | `state: ON` within 10 s, three off/on cycles without a crash, a gamepad or keyboard pairs and shows in `getevent`, Wi-Fi keeps working |
| Permanent | Both survive a fresh GSI boot without manual commands, and `wlan_mac.bin` loads |
| Coexistence | Extension HAL stays up with paired controllers |

## How this was checked

Files were read from the ext4 images with `xr/tools/ota_get.py`. The link check resolved every undefined global symbol of the
radio binaries against vendor, odm and the GSI's VNDK v34, runtime and `/system/lib64`. It does not model linker namespaces.
Only the extension HAL had unresolved symbols. `services.jar` was read with `dexdump`. The script passed a syntax check and a
run against stubbed Android commands; it has not run on the headset.

## Parent device run (Quest 2 `<REDACTED_DEVICE_SERIAL>`)

The parent ran `tools/diag_wifi_bt.sh` and the B1 experiment on the headset on 2026-12-30 local time (device clock 2026-12-20 03:27-03:31).
Boot observed by the diagnostic: GSI fingerprint
`google/lineage_arm64_bvN/tdgsi_arm64_ab:14/UQ1A.240205.004/eng.crossg.20261220.101305:userdebug/test-keys`,
kernel string `4.19.325-cip132-st16-g023a62479ec4`, `ro.apex.updatable=true`, permissive SELinux. No OTA, partition or
`/persist` writes were made. All changes below were RAM-only except Android's normal runtime-permission database, and those
test grants were revoked afterwards.

### Read-only survey (before changes)

`sh /data/local/tmp/diag_wifi_bt.sh` printed W1-W8 **PASS**, W9 **NOTE**, B1/B2/B3/B5/B6 **PASS**, **B4 FAIL**
(`com.android.bluetooth is not installed`), B7 **NOTE** (`adapter is not ON`), C1 **NOTE** (`OVRRemoteService` missing).
This confirms the offline diagnosis:

- `pm path com.android.bluetooth` returned nothing; `dumpsys bluetooth_manager` showed `enabled: false`, `state: OFF`,
  and `BluetoothManagerService: Fail to bind to: Intent { act=android.bluetooth.IBluetooth }`.
- `settings get global bluetooth_on` was `1` while the adapter was OFF, confirming that `bluetooth_on=1` does not prove
  Bluetooth works.

### Wi-Fi

- `cmd wifi status` printed `Wifi is enabled` and `Wifi is not connected`; `cmd wifi start-scan` followed by 6 s gave 19
  lines from `cmd wifi list-scan-results`. No SSIDs were logged.
- `wlan0` existed with no carrier and no IPv4 address (`wlan0_inet_count=0`). The driver log showed `wlan: Loading driver
  v2.0.81.3G`, `REGISTER_DRIVER(7) ... ret: 0/0`, and `ueventd: firmware: loading 'wlan/qca_cld/wlan_mac.bin'` completing in
  0 ms at ~12.03 s. W1-W8 PASS and the scan show the framework, supplicant and vendor HAL working on this boot.
- **Still untested:** joining a network (deliberately not attempted without user credentials via Settings), DHCP, DNS,
  HTTPS, off/on, sleep/wake, a second kernel, and MAC timing (`/persist` still mounted `ro` only post-boot).

### B1: Bluetooth app, RAM only, via `ro.apex.updatable=false`

Exact sequence on device:

1. `$T/tools/setro ro.apex.updatable false` (RAM only); set `ro.bluetooth.ble_start_timeout_delay=10000`;
   `sh $T/tools/hzxr.sh restart`. The adb shell disconnected during the restart; after it came back, `sys.boot_completed=1`,
   `ro.apex.updatable=false`, and `service check apexservice: not found` as expected.
2. `pm path com.android.bluetooth` then returned
   `package:/apex/com.android.btservices/app/Bluetooth@UQ1A.240205.004/Bluetooth.apk`. **B4 PASS.**
3. `pm grant` for `BLUETOOTH_CONNECT`, `BLUETOOTH_SCAN`, `BLUETOOTH_ADVERTISE` returned rc 0. `cmd bluetooth_manager enable`
   returned `Success` and started `com.android.bluetooth` (uid 1002), and `BluetoothAdapterService: onBind()` connected to
   `BluetoothManagerService`. But `cmd bluetooth_manager wait-for-state:STATE_ON` failed (`status=-1`) and `dumpsys` stayed in
   `state: BLE_TURNING_ON`.
4. `logcat -b crash` showed why the process kept dying: `BluetoothPbapService.start` threw
   `java.lang.RuntimeException: Unable to start service com.android.bluetooth.pbap.BluetoothPbapService ...:
   java.lang.SecurityException: Permission Denial: opening provider com.android.providers.contacts.ContactsProvider2
   ... requires android.permission.READ_CONTACTS or android.permission.WRITE_CONTACTS`.
   `BluetoothManagerService` logged `MESSAGE_BLUETOOTH_SERVICE_DISCONNECTED`, restarted the app, and it crashed again.
5. `dumpsys package com.android.bluetooth` explained it: all build/privileged permissions were `granted=true`, but the runtime
   permissions were `granted=false`: `READ_CONTACTS`, `WRITE_CONTACTS`, `READ_CALL_LOG`, `WRITE_CALL_LOG`, `READ_SMS`,
   `RECEIVE_SMS`, `SEND_SMS`, `GET_ACCOUNTS`, `ACCESS_FINE_LOCATION`, `ACCESS_COARSE_LOCATION`, `POST_NOTIFICATIONS`,
   `READ_EXTERNAL_STORAGE`, `WRITE_EXTERNAL_STORAGE`.
6. After granting those runtime permissions with `pm grant` (test-only) and running `cmd bluetooth_manager disable` then
   `enable`: `cmd bluetooth_manager wait-for-state:STATE_ON` returned **`Success`**; `dumpsys bluetooth_manager` showed
   `enabled: true`, `state: ON`, `com.android.bluetooth` running as `bluetooth`; `diag_wifi_bt.sh` returned **B4 PASS, B7 PASS,
   0 failed** (C1 still NOTE). `cmd wifi status` still showed `Wifi is enabled`.

### What this changes in the plan

- **B1 works, but needs the runtime permissions too.** `ro.apex.updatable=false` is necessary and sufficient to make
  PackageManager see the flattened APEX app; it alone is not sufficient to turn the adapter on. On this GSI the Bluetooth
  app has no runtime grants, and PBAP crashes the whole process without `READ_CONTACTS`/`WRITE_CONTACTS` (the other denied
  permissions were granted in the same batch and are not individually isolated). **P2 must include granting the Bluetooth
  app's runtime permissions** (boot-time `pm grant`, `default-permissions` XML, or a stock-style first-boot default grant) in
  addition to the property/real-APEX change.
- The `ro.bluetooth.ble_start_timeout_delay=10000` stock value was set during this run; it was not tested separately from
  the property and permission changes.
- Adapter ON is **not** controller pairing: `OVRRemoteService`/`CMSHeadset` (C1) is still missing, as the offline plan
  predicted. Three off/on cycles, pairing a gamepad/keyboard, and Wi-Fi while Bluetooth is on were not tested.
- **Cleanup and rollback caveat.** On device after the run: `cmd bluetooth_manager disable` (state OFF), all 13 test runtime
  permissions revoked, `ro.apex.updatable` restored to `true`, and `ro.bluetooth.ble_start_timeout_delay` cleared with
  `setro`. `hzxr.sh restart` after restoring `ro.apex.updatable=true` did **not** bring `package`/`apexservice` back on this
  helper boot: `system_server` waited for `apexservice`, and manually starting `apexd` ran the helper, which logged
  `exec real apexd failed 2` because `/dev/claude-real-apexd` was no longer present. A clean one-shot DSU + temporary
  `fastboot boot` reboot fixed it. A normal `adb reboot` also hung while `system_server` was stuck (the property
  `sys.powerctl=reboot,shell` was set but init did not reboot); writing `1` to `/proc/sys/kernel/sysrq` and then `s` and `b`
  to `/proc/sysrq-trigger` rebooted the kernel, after which the stock -> Kugel -> one-shot DSU -> `fastboot boot` sequence
  brought up a fresh GSI. Fresh boot verified: `ro.apex.updatable=true`, `pm path com.android.bluetooth` empty again,
  `diag_wifi_bt.sh` back to **B4 FAIL / 1 failed** with adapter `state: OFF`, test permissions gone from the package (package
  absent), XR runtime and FlatXr shell relaunched (`quads=2`, `XrShellActivity` top on the XR display), accessibility key
  filter enabled, debug props cleared, and device asleep (`mWakefulness=Asleep`, `mStayOn=false`). **To undo B1, prefer a
  full reboot over `hzxr.sh restart`.**

## Implementation status (2026-12-31, offline)

Nothing in this section has run on the headset. The checks were made on the sources, the GSI files and test builds.

| Item | State | Where |
|---|---|---|
| `wifi.direct` feature, both wrappers | **Implemented** | `src/wrapper/compat.c`; `boot/profiles/gsi/overlay.cfg` (`wifi_feature=1`) |
| `wifi.direct` in the v137-type image | **Needs the [builder patch](#builder-patch-for-the-parent)** | `tools/device/build_diagnostic_gsi_boot.py` |
| `interface aidl apexservice` | Already in the source rc, but **the builder strips it. Needs the same patch** | `src/assets/claude-apexd.rc`, `patch_rc()` in the builder |
| Bluetooth package (B4) | **Not implemented.** Recommendation: P2 option b, a real APEX in the GSI image | [below](#bluetooth-b4-recommended-change) |
| New checks W10, W11, A1, A2, B8 | **Implemented** | `tools/diag_wifi_bt.sh` |

**The repository's `compat.c` is not what v137 runs.** The builder compiles
`<QUEST2_ANDROID_ROOT>\src\diagnostic-boot-v134\compat.c`, a newer file with `SENSORS_HAL_FIX_MODE == 3` (sensors HAL and
`trackingservice`). Do not point `--source-dir` at `src/wrapper` to pick up the Wi-Fi change: that file has no mode 3, so the
image would lose tracking. The builder patch makes the same edit to the v134 source instead.

### Wi-Fi Direct

Parent evidence (2026-12-31): with a hand-made
`/system/etc/permissions/android.hardware.wifi.direct.xml -> /data/local/hzos/wifi_direct.xml` and a framework restart,
`service check wifip2p` printed `found`.

The wrapper now puts `android.hardware.wifi.direct` into the generated `/dev/claude-bt-plus-wifi.xml`, next to
`android.hardware.wifi`, and binds that over `android.hardware.bluetooth.xml` as before. A separate
`android.hardware.wifi.direct.xml` is not possible this way: no XML in the GSI declares a Wi-Fi feature, and a bind mount needs
an existing target. The bind happens at the same point as the Wi-Fi feature that already passes W5, long before
`system_server` reads the directory. `compat_with_ldpreload_variant.c` has no feature block and no build uses it, so it is
unchanged.

### `apexservice` restart

- The GSI's own `/system/etc/init/apexd.rc` has `interface aidl apexservice` directly under `service apexd`, with `oneshot` and
  `disabled`. The v134 image has the line too. In the v137 image and in `hzos-kernel-diagnostic-gsi.img`, which is derived from
  it, the line is gone.
- The reason given for removing it, that the real `apexd` registers the service, does not hold. `apexd` uses
  `LazyServiceRegistrar` and exits when idle. `servicemanager` then asks init for it with `ctl.interface_start`, and init
  finds the service only through that `interface` line. Without it, `start apexd` is the only way back.
- With the line restored, an on-demand start runs the bound helper again. As written, the helper would stack another set of
  bind mounts on `/apex` and overwrite `/apex/apex-info-list.xml` with the flattened modules only; a manual `start apexd` does
  this today. The patch therefore makes the helper exec the real `apexd` at once when `apexd.status` is `activated` or `ready`.
- Risk: v134 booted with the line, but the line together with the v137 helper is new. A request for `apexservice` before
  `late-fs` would start the helper early, in the bootstrap namespace. Stock AOSP has the same exposure.
- The patch does not explain the missing `/dev/claude-real-apexd` of the B1 rollback. No script in the repository removes it.

### Builder patch, for the parent

`tools/device/` was outside this task's files, so this is not applied. `git apply --check` accepts it. A build from a patched
temporary copy passed `bootimg verify`; compared with v137 the kernel is identical and only `init`, `claude-apex-setup.elf` and
`claude-apexd-v114.rc` differ.

```diff
--- a/tools/device/build_diagnostic_gsi_boot.py
+++ b/tools/device/build_diagnostic_gsi_boot.py
@@ -33,8 +33,9 @@
    namespace for early boot.
 
 The staged init rc (claude-apexd-v114.rc) is adjusted so `apexd-snapshotde`
-runs the real apexd (/dev/claude-real-apexd --snapshotde) and `apexd` no longer
-declares `interface aidl apexservice` (the real apexd registers it).
+runs the real apexd (/dev/claude-real-apexd --snapshotde). `apexd` keeps
+`interface aidl apexservice`, as in AOSP: apexd exits when idle and servicemanager
+restarts it through that line. The helper then execs the real apexd directly.
 
 Tested result (2026-12-30): GSI boots to sys.boot_completed=1 in ~22 s with
 HZOS Shell as HOME, all four Oculus framework jars visible, and a re-signed
@@ -101,6 +102,14 @@
   int bootstrap = (argc > 1 && argv[1] && strcmp(argv[1], "--bootstrap") == 0);
   if (argc > 1 && argv[1] && strcmp(argv[1], "--snapshotde") == 0) return 0;
   klog("entered main hzos apex helper", bootstrap ? 1 : 0, 0);
+  /* On-demand restart after boot: the APEXes are mounted, only the binder service is needed. */
+  char status[PROP_VALUE_MAX] = {0};
+  __system_property_get("apexd.status", status);
+  if (!bootstrap && (!strcmp(status, "activated") || !strcmp(status, "ready"))) {
+    execl("/dev/claude-real-apexd", "apexd", (char*)NULL);
+    klog("exec real apexd failed", errno, 0);
+    return 1;
+  }
   if (!bootstrap) g_skip_compressed = 1;
   setup_apexes();
   mask_devicelock_feature();
@@ -129,7 +138,15 @@
     return bytes(b)
 
 
+WIFI_FEATURE = r'"    <feature name=\"android.hardware.wifi\" />\n"'
+WIFI_DIRECT_FEATURE = r'"    <feature name=\"android.hardware.wifi.direct\" />\n"'
+
+
 def patch_compat(text: str) -> str:
+    if WIFI_DIRECT_FEATURE not in text:
+        if text.count(WIFI_FEATURE) != 1:
+            raise SystemExit("compat.c wifi feature line not found exactly once")
+        text = text.replace(WIFI_FEATURE, WIFI_FEATURE + " " + WIFI_DIRECT_FEATURE, 1)
     anchor = '''      fsync(out); close(out); chmod("dev/claude-apex-setup", 0755);
       compat_note("dev/claude-apex-setup staged OK", access("dev/claude-apex-setup", X_OK));
     } else compat_note("dev/claude-apex-setup open failed", errno);
@@ -164,11 +181,10 @@
 def patch_rc(data: bytes) -> bytes:
     old_snap = b"service apexd-snapshotde /system/bin/apexd --snapshotde"
     new_snap = b"service apexd-snapshotde /dev/claude-real-apexd --snapshotde"
-    old_iface = b"service apexd /system/bin/apexd\n    interface aidl apexservice\n"
-    new_iface = b"service apexd /system/bin/apexd\n"
-    if data.count(old_snap) != 1 or data.count(old_iface) != 1:
+    iface = b"service apexd /system/bin/apexd\n    interface aidl apexservice\n"
+    if data.count(old_snap) != 1 or data.count(iface) != 1:
         raise SystemExit("claude-apexd-v114.rc anchors not found exactly once")
-    return data.replace(old_snap, new_snap).replace(old_iface, new_iface)
+    return data.replace(old_snap, new_snap)
 
 
 def main(argv=None) -> int:
```

```powershell
python -u -X utf8 tools\device\build_diagnostic_gsi_boot.py --output artifacts\boot\hzos-diagnostic-v138-radio.img
python -u -X utf8 tools\device\build_hzos_kernel_gsi_boot.py --template artifacts\boot\hzos-diagnostic-v138-radio.img --output artifacts\boot\hzos-kernel-diagnostic-v138-gsi.img
```

After it is applied, item 3 of the list in [IMAGE_SURGERY.md](IMAGE_SURGERY.md#boot-image-requirement-roapexupdatable) needs a
correction as well.

### Bluetooth (B4): recommended change

**Use P2 option b, a real `com.android.btservices.apex` in `/system/apex`, and skip option a.** This replaces the order given
under P2.

Why the property is not the fix: init forces `ro.apex.updatable=true` for every property file, so `false` is only reachable by
rewriting a read-only property in memory. Then `ApexManagerFlattenedApex` treats every directory in `/apex` as a flattened APEX
and `getApexSystemServices()` returns an empty list. `false` also describes the image wrongly, because it ships 20 real
(compressed) APEXes.

Why the APEX is: `ApexManagerImpl` asks `apexd` for the active packages, and `apexd` knows only `.apex` and `.capex` files. The
base image never had one for `com.android.btservices`; image surgery did not remove it. `/apex/com.android.btservices` is
mounted, but by the helper, and `apexd` does not report that mount to PackageManager.

**No permission grant should be needed, and none should be added.** `DefaultPermissionGrantPolicy` in the GSI's `services.jar`
grants the requested runtime permissions to packages with an app ID below 10000; Bluetooth has 1002.
`PackageManagerService.systemReady()` runs it when `isPermissionUpgradeNeeded()` is true, which in AOSP is the case for a new
`/data` or a changed build fingerprint. In the B1 run the package appeared only after the first boot, when the policy had
already run without it. That would account for the 13 denied permissions. With the APEX in the image from the first boot the
usual AOSP grants should apply. This is read from the bytecode; the device has to confirm it.

Steps, untested:

1. Build the payload from `/system/system_ext/apex/com.android.btservices` with AOSP's `apexer` (`--payload_type image
   --payload_fs_type ext4`) and `avbtool`. Leave `apex_manifest.pb` and `apex_pubkey` out of the input directory and pass the
   manifest with `--manifest`. Keep `Bluetooth.apk` byte for byte: its certificate selects `seinfo=bluetooth`. Keep the
   library symlinks. `canned_fs_config`, `file_contexts` and the APEX's own `AndroidManifest.xml` are not in the flattened
   directory; `com.android.wifi.capex` shows the expected manifest (package name, version code, `hasCode=false`).
2. Use a local key. The matching public key goes into the APEX; a preinstalled APEX brings its own. Align to 4096 and sign the
   container with `apksigner`. This is the GSI's AOSP module with a test key, not a copy of Meta's.
3. Add the file in `image/build_hzos_gsi.py` as `/system/apex/com.android.btservices.apex`, mode 0644. The regular files are
   20.7 MB in total, and `hzos-gsi-test2.img` has 158 MiB free. The "partition full" note is about the installed DSU, so do not
   push the file on the headset.
4. In `patch_helper()` of the boot builder, skip a module when `/system/apex/<name>.apex` exists, not only `.capex`. Otherwise the
   helper's mount blocks the one from `apexd`. Do this in the same change as step 3.
5. Install the image with a new DSU `/data`, so that the default grants run.

Not done here because `apexer`, `avbtool` and `e2fsdroid` are not installed, the files belong to other workstreams, and an APEX
that `apexd` rejects would leave `/apex/com.android.btservices` empty. Its jars are on the boot and system server class paths, so
such an image might not boot. Rollback is a reboot to stock.

`ro.bluetooth.ble_start_timeout_delay=10000` is a stock value. It belongs in the image's `build.prop` if it is needed, but test
without it first: it has never been tested on its own.

### Checks run offline

| Check | Result |
|---|---|
| NDK clang, `claude-overlay-init.c` with modes 1 and 2, `-Wall` | Compiles. One warning in mode 2, for a function that only mode 1 uses |
| `$env:HZOS_WSL_TESTS='1'; python -X utf8 -m unittest discover -s boot\init\tests` | 8 passed; the profile test now requires both features in the GSI profile and none in `hzos` |
| `python -X utf8 -m unittest discover -s boot\tests` | 14 run, 2 skipped, no failures |
| `sh -n` and `dash -n` on `tools/diag_wifi_bt.sh`; run with stubbed Android commands | New verdicts correct for v137, fixed and denied-permission cases |
| `python -u -X utf8 hzos.py validate` | PASS |

### Remaining device checks

Remove the hand-made symlink first, or W10 and W11 prove nothing:
`rm /system/etc/permissions/android.hardware.wifi.direct.xml`.

1. Boot the patched image. `sys.boot_completed=1`, `apexd.status=ready`, tracking still works, `dmesg | grep claude-compat` shows
   `wifi feature XML bind applied OK`. (The repository wrapper prints `wifi+wifi.direct`.)
2. `diag_wifi_bt.sh`: W5, W6, W10, W11 and A1 pass. B4 still fails until the APEX is in the image.
3. `wc -l < /proc/mounts` and `grep -c '<apex-info ' /apex/apex-info-list.xml`. Then `stop; sleep 2; start` **without**
   `start apexd`. `service check package` must be found again and both numbers must be unchanged.
4. Wi-Fi scan and join as before, to see that P2P does not disturb the station interface.
5. With the APEX image on a new DSU: B4 and B8 pass without any `pm grant`, then `cmd bluetooth_manager enable` reaches
   `state: ON`.
