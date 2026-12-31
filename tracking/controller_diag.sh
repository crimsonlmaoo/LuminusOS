#!/system/bin/sh
# Read-only triage of the Touch controller chain. See docs/CONTROLLER_TRACKING_PLAN.md.

PATH=/system/bin:/system/xbin:$PATH
HAL=vendor.oculus.hardware.sensors@1.0
OUT=/data/local/tmp/controller-diag-$(date +%Y%m%d-%H%M%S)
press=0

usage() {
    cat <<'EOF'
Usage: controller_diag.sh [--press SECONDS]

Run from an adb root shell. Walks the chain controller radio -> sensors HAL ->
controller manager -> trackingservice -> runtime and names the first missing link.
It never pairs, unpairs, sets a property or starts a service. Every dump goes to
its own file before it is filtered.

--press N   also record evdev for N seconds; press A/X, B/Y and the triggers.
            Do not move the thumbsticks.

The output directory holds controller ids and serial numbers. Keep it private.
The paired list is shown with ids masked; other log snippets are not masked.
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --press)
            case "$2" in ''|*[!0-9]*) echo 'controller_diag: --press needs whole seconds' >&2; exit 2 ;; esac
            press="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "controller_diag: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'controller_diag: run this script in an adb root shell' >&2
    exit 77
fi
mkdir -p "$OUT" && chmod 0700 "$OUT" || exit 1

section() { echo; echo "===== $1 ====="; }
save() { # file command...
    file="$OUT/$1"; shift
    "$@" >"$file" 2>&1
    echo "[exit=$? file=$file]"
}
published() { service check "$1" 2>/dev/null | grep -q ': found'; }
state() { if published "$1"; then echo "found    $1"; else echo "MISSING  $1"; fi; }

section '1. controller radio: SyncBoss MCU (not Android Bluetooth)'
ls -l /dev/syncboss0 /dev/syncboss_stream0 /dev/syncboss_powerstate0 2>&1
save dmesg.txt dmesg
grep -iE 'syncboss_spi.*(awake|asleep|stream|magic|reset)|syncboss.*open' "$OUT/dmesg.txt" | tail -n 12

section '2. sensors HAL: controllers paired to this headset'
save hal-controllers.txt timeout 20 lshal debug "$HAL::IControllerProvider/default"
paired_count=$(grep -c 'PairedControllerInfo' "$OUT/hal-controllers.txt" 2>/dev/null)
echo "Paired controller entries: ${paired_count:-0}"
grep 'PairedControllerInfo' "$OUT/hal-controllers.txt" 2>/dev/null \
    | sed -E 's/^( *\[PairedControllerInfo [^ ]+ )[^ ]+/\1<id>/' | head -n 8
save hal-perception.txt timeout 20 lshal debug "$HAL::IControllerPerceptionProvider/default"

section '3. controller manager (stock package com.oculus.os.cm)'
for name in OVRRemoteService cms_hmd_rpc oculus.internal.power.IVrPowerManager/default vrpowermanager; do
    state "$name"
done
ps -A -o PID,USER,NAME,ARGS >"$OUT/ps.txt" 2>&1
grep -E 'com\.oculus\.os\.cm|cmsservice|ControllerServiceHost' "$OUT/ps.txt" || echo 'no controller manager process'
if grep -q 'com\.oculus\.panelapp\.settings' "$OUT/ps.txt"; then
    echo 'NOTE: hosted v71 Settings is running; stop it before a v2.10 OVRRemoteService is published.'
fi
echo "persist.ovr.skipctrlfwupdate=$(getprop persist.ovr.skipctrlfwupdate)"

section '4. trackingservice: registered controllers'
state oculus.internal.tracking.IControllerTrackingService/default
save tracking.txt dumpsys tracking
sed -n '/^Combined Controller Host Status/,/^State Manager:/p' "$OUT/tracking.txt" | head -n 40
sed -n '/^ControllerTrackerHost Status/,/^Tracking capability glue/p' "$OUT/tracking.txt" | head -n 40
grep -E '\[Controller #|IMU: |6DOF Valid|enable_controller_6dof' "$OUT/tracking.txt" | head -n 20

section '5. runtime'
save logcat.txt logcat -b all -d
grep -E 'GetNewConnectedRemotesList|no controllers connected|InputDevice_TrackedRemote' "$OUT/logcat.txt" | tail -n 8
grep -E 'ControllerManagement|ControllerGlue|RemoteService:|Registering primary controller|ConstellationTracked' \
    "$OUT/logcat.txt" | tail -n 30

section '6. preferences and Bluetooth (context only)'
for db in system user0; do
    file=/data/oculus/preferences/db/$db.db
    [ -r "$file" ] && command -v sqlite3 >/dev/null 2>&1 || continue
    echo "-- $db.db"
    sqlite3 -readonly "$file" "SELECT key, current_value FROM preference_values
        WHERE key LIKE '%controller%' OR key LIKE 'hand_tracking%' OR key LIKE 'cms_%';" 2>&1 \
        | sed -E 's/^(cms_[^|]*)\|.+/\1|<present>/'
done
echo "bluetooth_on=$(settings get global bluetooth_on 2>/dev/null)"

if [ "$press" -gt 0 ]; then
    section "7. evdev for ${press}s: press A/X, B/Y and the triggers now"
    save getevent.txt timeout "$press" getevent -lt
    grep -E 'KEY_(ENTER|TAB|BACK)' "$OUT/getevent.txt" | head -n 20
fi

section 'verdict'
if ! grep -q 'Paired Controllers:' "$OUT/hal-controllers.txt"; then
    echo "HAL: no 'Paired Controllers:' section; read $OUT/hal-controllers.txt"
elif [ "${paired_count:-0}" -gt 0 ]; then
    echo "HAL: answered. $paired_count paired controller(s) listed; see plan step 3."
else
    echo 'HAL: answered. Paired Controllers list is empty: no controller is paired to the headset (plan step 2).'
fi
if [ "$press" -gt 0 ]; then
    if grep -qE 'KEY_(ENTER|TAB|BACK)' "$OUT/getevent.txt"; then
        echo 'RADIO: key events seen. If they came from the project bridge device, a paired controller is streaming.'
    else
        echo 'RADIO: no key events. The radio may be idle or no controller is paired; not conclusive alone.'
    fi
fi
if published OVRRemoteService; then
    echo 'MANAGER: OVRRemoteService is published.'
    published oculus.internal.power.IVrPowerManager/default \
        || echo 'MANAGER: no IVrPowerManager; expect controllers to be put to sleep after a short wake.'
else
    echo 'MANAGER: OVRRemoteService is missing. Nothing reports controllers to trackingservice (plan step 3).'
fi
echo "all output: $OUT"
