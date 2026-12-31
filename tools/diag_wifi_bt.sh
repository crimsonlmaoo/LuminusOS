#!/system/bin/sh
# Read-only Wi-Fi and Bluetooth survey for the HZOS GSI. See docs/WIFI_BLUETOOTH.md.
# Changes no setting, property, mount or radio state. MAC addresses, SSIDs and device names are redacted.

PATH=/system/bin:/system/xbin:/vendor/bin:$PATH
OUT=/data/local/tmp/hzos-radio

case "$1" in
    '') ;;
    -h|--help)
        echo 'Usage: diag_wifi_bt.sh'
        echo "Run from an adb root shell. Prints a layer by layer verdict; details go to $OUT."
        exit 0 ;;
    *) echo "diag_wifi_bt: unknown argument: $1" >&2; exit 2 ;;
esac

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'diag_wifi_bt: run this script in an adb root shell' >&2
    exit 77
fi

mkdir -p "$OUT" && rm -f "$OUT"/*.txt || exit 1

redact() {
    sed -E -e 's/([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}/xx:xx:xx:xx:xx:xx/g' \
        -e 's/(SSID|ssid)([:=] ?)("[^"]*"|[^, ]*)/\1\2<redacted>/g' \
        -e 's/connected to "[^"]*"/connected to <redacted>/g' \
        -e 's/^( *(name|mName|Name)[:=]).*/\1 <redacted>/'
}
# Dumps always finish into a file before they are filtered: an early-closing pipe can kill the dumped service.
save() { # file command...
    file="$OUT/$1.txt"; shift
    timeout 20 "$@" 2>&1 </dev/null | redact >"$file"
}
section() { echo; echo "===== $1 ====="; }
show() { # file pattern [lines]
    grep -aE "$2" "$OUT/$1.txt" | tail -n "${3:-20}"
}
prop() { echo "$1=$(getprop "$1")"; }

bad=0
verdict() { # id ok|bad|note text
    case "$2" in ok) mark=PASS ;; bad) mark=FAIL; bad=$((bad + 1)) ;; *) mark=NOTE ;; esac
    printf '%-4s %-4s %s\n' "$mark" "$1" "$3"
}
check() { # id text-if-good text-if-bad command...
    id=$1; good=$2; wrong=$3; shift 3
    if "$@" >/dev/null 2>&1; then verdict "$id" ok "$good"; else verdict "$id" bad "$wrong"; fi
}
registered() { service check "$1" 2>/dev/null | grep -q ': found'; }
running() { [ "$(getprop "init.svc.$1")" = running ]; }
in_file() { grep -aqE "$2" "$OUT/$1.txt"; }

save dmesg dmesg
save logcat logcat -d -b main,system,crash
save mounts cat /proc/mounts
save lshal lshal --types=b -i -p
save bluetooth dumpsys bluetooth_manager
save wifi cmd wifi status
save apps pm list packages -f
save features pm list features
save btpackage dumpsys package com.android.bluetooth
save link ip -o link

section 'image'
for name in ro.build.fingerprint ro.vendor.build.fingerprint sys.boot_completed ro.apex.updatable apexd.status bpf.progs_loaded; do prop $name; done
sed 's/ (.*#/ ... #/' /proc/version
echo "selinux=$(getenforce) date=$(date -u '+%F %T') UTC"

section 'kernel and firmware'
grep -E '^wlan ' /proc/modules || echo 'wlan module is not loaded'
ls -lZ /dev/wlan /dev/btpower /dev/ttyHS0 2>&1
for node in /sys/class/rfkill/rfkill*; do
    [ -e "$node/type" ] && echo "$(basename "$node"): $(cat "$node/name") type=$(cat "$node/type") soft=$(cat "$node/soft") hard=$(cat "$node/hard")"
done
ls -l /vendor/firmware_mnt/image/qca6390 /vendor/bt_firmware/image 2>&1
echo "wlan_mac.bin: $([ -r /persist/wlan_mac.bin ] && echo readable || echo missing), BT NV: $([ -r /mnt/vendor/persist/bluetooth/.bt_nv.bin ] && echo readable || echo missing)"
show mounts ' (/persist|/vendor/firmware_mnt|/mnt/vendor/persist) '
show dmesg 'nosymfollow|could not find firmware for (wlan|qca)|disagrees about version|Unknown symbol|version magic|wlan: Loading driver|cnss: (Completed event: REGISTER|Calibration completed|Doing idle|Failed|Received QMI WLFW FW init)|bt_(ioctl|configure_gpios|vreg_enable).*(pwr_cntrl|successful|fail)' 30

section 'interfaces'
sed -E 's/^([0-9]+: [^:]+: <[^>]*>).* state ([A-Z]+).*/\1 state \2/' "$OUT/link.txt"
[ -e /sys/class/net/wlan0 ] && ip -o addr show dev wlan0 | awk '{print $2, $3, "address assigned"}'

section 'services'
for name in insmod_sh cnss-daemon vendor.wifi_hal_legacy wpa_supplicant wificond wifisighelper \
    vendor.oculus.wifi-hal-1-0 vendor.bluetooth-1-0-qti hwservicemanager netd bpfloader; do prop init.svc.$name; done
for name in vendor.all.modules.ready wlan.driver.status vendor.wlan.driver.version vendor.wlan.firmware.version \
    persist.vendor.qcom.bluetooth.soc ro.vendor.bluetooth.hwworkaround ro.bluetooth.ble_start_timeout_delay; do prop $name; done
show lshal 'bluetooth|vendor.oculus.hardware.(wifi|sensors)'
grep -HE 'LD_PRELOAD|^service' /odm/etc/init/vendor.oculus.hardware.wifi@1.0-service.rc /odm/etc/init/odm.trackingservice.rc 2>&1

section 'framework'
show features 'android.hardware.(wifi|bluetooth)'
show apps 'com.android.(bluetooth|wifi|networkstack)'
ls -d /apex/com.android.btservices /apex/com.android.btservices/app/*/*.apk /apex/com.android.wifi 2>&1
ls /system/apex 2>/dev/null | grep -E 'btservices|wifi'
grep -hE 'btservices|wifi' /linkerconfig/apex.libraries.config.txt 2>/dev/null
show wifi '.' 25
show bluetooth '^ *(enabled|state|time since enabled|mEnable|mBinding|mUnbinding|Bluetooth Service)|crashed|not connected' 25
echo "settings bluetooth_on=$(settings get global bluetooth_on) (a request, not the adapter state) wifi_on=$(settings get global wifi_on)"

section 'recent errors'
show logcat 'CANNOT LINK.*(wifi|bluetooth|wpa|hostapd)|Fail to bind to: .*IBluetooth|Bluetooth.*(timeout|crash)|bluetooth_jni|vendor.qti.bluetooth.*(E |[Ff]ail)|WifiNative.*(E |[Ff]ail)|HalDevMgr.*(E |[Ff]ail)|SupplicantSta.*(E |[Ff]ail)|WifiVendorHal.*(E |[Ff]ail)|DhcpClient' 40

section 'verdict'
check W1 'wlan module loaded' 'wlan module missing: see W1 in the document' grep -q '^wlan ' /proc/modules
if in_file dmesg 'Completed event: REGISTER_DRIVER.*ret: 0'; then verdict W2 ok 'firmware ready, driver registered'
elif in_file dmesg 'cnss: '; then verdict W2 bad 'no successful REGISTER_DRIVER in dmesg'
else verdict W2 note 'cnss lines have left the kernel log; judge by W4 and W7'; fi
check W3 'wlan_mac.bin readable' '/persist is not mounted: wlan_mac.bin is missing' test -r /persist/wlan_mac.bin
if in_file dmesg 'could not find firmware for wlan/qca_cld/wlan_mac.bin'; then verdict W3 note '... but it was missing when the driver probed'; fi
check W4 'IWifi HAL registered' 'IWifi/default is not registered' registered android.hardware.wifi.IWifi/default
check W5 'feature android.hardware.wifi present' 'feature missing: WifiService is not started' in_file features '^feature:android.hardware.wifi$'
check W6 'WifiService registered' 'service wifi is missing' registered wifi
check W10 'feature android.hardware.wifi.direct present' 'feature missing: WifiP2pService is not started' in_file features '^feature:android.hardware.wifi.direct$'
check W11 'WifiP2pService registered' 'service wifip2p is missing' registered wifip2p
if in_file wifi 'Wifi is enabled'; then
    check W7 'wlan0 exists' 'Wi-Fi is enabled but wlan0 is missing' test -e /sys/class/net/wlan0
    check W8 'supplicant registered' 'wpa_supplicant is not registered' registered android.hardware.wifi.supplicant.ISupplicant/default
else verdict W7 note 'Wi-Fi is off: enable it, then run this again'; fi
running vendor.oculus.wifi-hal-1-0 || verdict W9 note 'ODM Wi-Fi extension HAL is not running (expected on v137; not needed for Wi-Fi itself)'

# apexd exits when idle, so a missing apexservice is only a fault when init cannot start it again on demand.
check A1 'apexd.rc declares apexservice' 'no "interface aidl apexservice" in apexd.rc: apexd is not restarted on demand' \
    grep -qE '^[[:space:]]+interface aidl apexservice[[:space:]]*$' /system/etc/init/apexd.rc
if registered apexservice; then verdict A2 ok 'apexservice registered'
else verdict A2 note 'apexservice is not registered: idle if A1 passed, otherwise run "start apexd"'; fi

check B1 'btpower and UART nodes present' '/dev/btpower or /dev/ttyHS0 missing' test -c /dev/btpower -a -c /dev/ttyHS0
check B2 'QTI Bluetooth HAL running' 'vendor.bluetooth-1-0-qti is not running' running vendor.bluetooth-1-0-qti
check B3 'IBluetoothHci registered' 'IBluetoothHci is not in lshal' in_file lshal 'android.hardware.bluetooth@1.0::IBluetoothHci/default'
check B4 'com.android.bluetooth installed' 'com.android.bluetooth is NOT installed: the adapter can never turn on' in_file apps '[=]com.android.bluetooth$'
if in_file apps '[=]com.android.bluetooth$'; then
    if in_file btpackage 'android.permission.(READ|WRITE)_CONTACTS: granted=false'; then
        verdict B8 bad 'contacts permissions denied: BluetoothPbapService crashes the app (default grants did not run)'
    else verdict B8 ok 'contacts permissions granted'; fi
fi
check B5 'JNI library exported from the APEX' 'btservices missing in /linkerconfig/apex.libraries.config.txt' grep -q 'libbluetooth_jni.so' /linkerconfig/apex.libraries.config.txt
check B6 'bluetooth_manager registered' 'bluetooth_manager is missing' registered bluetooth_manager
if in_file bluetooth '^ *state: ON'; then verdict B7 ok 'adapter state ON'
else verdict B7 note 'adapter is not ON: enable it, then run this again'; fi
if ! in_file lshal 'vendor.oculus.hardware.sensors@1.0::IControllerProvider'; then
    verdict C1 note 'IControllerProvider is missing: the ODM sensors HAL is down'
elif registered OVRRemoteService; then verdict C1 ok 'Touch controller pairing service is up; it does not use Bluetooth'
else verdict C1 note 'OVRRemoteService is missing: Touch pairing has no host (stock: CMSHeadset), whatever Bluetooth does'; fi

echo
echo "$bad failed. Details: $OUT"
