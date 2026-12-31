#!/system/bin/sh
# Read-only controller and Android input survey. --watch streams raw evdev events.

PATH=/system/bin:/system/xbin:$PATH
watch=0

usage() {
    cat <<'EOF'
Usage: controller_check.sh [--watch]

Run from an adb root shell. The default pass inventories the stock controller
provider, tracking services, Bluetooth state, Linux input devices, Android
InputReader, and the vendor pose CLI. --watch runs getevent -lt after the
inventory; press each Touch control and Ctrl-C to stop it.
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --watch) watch=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "controller_check: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'controller_check: run this script in an adb root shell' >&2
    exit 77
fi

section() { echo; echo "===== $1 ====="; }
run() {
    label="$1"
    shift
    section "$label"
    "$@" 2>&1
    rc=$?
    echo "[exit=$rc]"
    return 0
}

run 'controller-related build properties' sh -c 'for n in ro.device.feature.tracking.default_controller_type persist.vendor.qcom.bluetooth.soc ro.vendor.bluetooth.hwworkaround; do printf "%s=" "$n"; getprop "$n"; done'
run 'tracking and VR service properties' sh -c 'for n in trackingservice vendor.oculus.sensors-hal-1-0 vrdevice settingsserver; do printf "init.svc.%s=" "$n"; getprop "init.svc.$n"; done'
run 'relevant processes' sh -c 'ps -A | grep -iE "trackingservice|sensors@1.0-service|vrdevicemanagerserver|systemdriver|settingsserver"'
run 'controller and tracking Binder services' sh -c 'service list | grep -iE "controller|tracking|vrdevice|preferences"'
run 'vendor controller HIDL providers' sh -c 'lshal 2>/dev/null | grep -iE "IControllerProvider|IControllerPerceptionProvider|IControllerStateProvider|sensors@1.0"'
run 'Bluetooth manager state' dumpsys bluetooth_manager
run 'Linux input devices and supported ranges' getevent -lp
run 'Android InputReader devices' dumpsys input

section 'vendor controller pose CLI'
if [ -x /system_ext/bin/trackinginterface_cli ]; then
    LD_LIBRARY_PATH=/system_ext/lib64:/odm/lib64:/vendor/lib64 \
        /system_ext/bin/trackinginterface_cli getcontrollertrackingdata 20 json 2>&1
    echo "[exit=$?]"
else
    echo 'trackinginterface_cli not found at /system_ext/bin/trackinginterface_cli'
fi

run 'tracking service summary' dumpsys tracking
run 'recent controller and pairing logs' sh -c 'logcat -d 2>/dev/null | grep -iE "controller.*(pair|connect|stream|track)|pair.*controller|ControllerTracking|ControllerProvider" | tail -n 160'

if [ "$watch" -eq 1 ]; then
    section 'live evdev events; press each control, Ctrl-C to stop'
    getevent -lt
fi

section 'interpretation'
echo 'A Linux event device proves only that evdev reports events; compare it with dumpsys input and the vendor pose CLI.'
echo 'No generic Bluetooth HID pairing or Android key mapping is assumed by this script.'
