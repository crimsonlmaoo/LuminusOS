#!/system/bin/sh
# Read-only hand tracking, camera, preference-service, and stream survey.

PATH=/system/bin:/system/xbin:$PATH

usage() {
    cat <<'EOF'
Usage: handtracking_check.sh

Run from an adb root shell. This reports service, camera, property, stream,
and log state. It does not write preferences or change system properties.
EOF
}

if [ "$#" -gt 0 ]; then
    case "$1" in
        -h|--help) usage; exit 0 ;;
        *) echo "handtracking_check: no such option: $1" >&2; usage >&2; exit 2 ;;
    esac
fi

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'handtracking_check: run this script in an adb root shell' >&2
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

run 'tracking and settings service properties' sh -c 'for n in trackingservice vendor.oculus.sensors-hal-1-0 settingsserver; do printf "init.svc.%s=" "$n"; getprop "init.svc.$n"; done'
run 'hand-related stock properties and device-config overrides (read only)' sh -c 'for n in ro.device.feature.tracking.default_controller_type persist.ovr.tracking.handtracking.use_pal persist.ovr.tracking.hand.injection_mode_enabled persist.device_config.aconfig_flags.perception.hzos.perception.access.flags.hand_tracking_legacy_enabled persist.device_config.hzos_vendor_native.oculus_mobile_handtracking_pal_data_source persist.device_config.hzos_vendor_native.oculus_hybrid_hand_controller_transition persist.vendor.ovr.tracking.hybrid_hand_controller_transition; do printf "%s=" "$n"; getprop "$n"; done'
run 'relevant tracking and preference processes' sh -c 'ps -A | grep -iE "trackingservice|sensors@1.0-service|settingsserver|preferences"'
run 'tracking, hand, and preference Binder services' sh -c 'service list | grep -iE "tracking|hand|memorybroker|preferences|settings"'
run 'hand tracking Binder service' service check 'oculus.internal.tracking.IHandTrackingService/default'
run 'tracking state' dumpsys tracking
run 'camera provider and cameraserver state' dumpsys media.camera

section 'tracking shared-memory region inventory'
pid="$(pidof trackingservice 2>/dev/null)"
if [ -n "$pid" ]; then
    echo "trackingservice pid=$pid"
    grep -E 'HandTrackingStream|TrackingServiceHeadTracker' "/proc/$pid/maps" 2>&1 || \
        echo 'No matching named region, or /proc maps access was denied.'
else
    echo 'trackingservice process not found; no maps can be inspected.'
fi

section 'official head pose CLI (wakes are not requested here)'
if [ -x /system_ext/bin/trackinginterface_cli ]; then
    LD_LIBRARY_PATH=/system_ext/lib64:/odm/lib64:/vendor/lib64 \
        /system_ext/bin/trackinginterface_cli getHeadTrackingData 100 json 2>&1
    echo "[exit=$?]"
else
    echo 'trackinginterface_cli not found at /system_ext/bin/trackinginterface_cli'
fi

run 'recent hand-tracking and camera logs' sh -c 'logcat -d 2>/dev/null | grep -iE "HANDTRACKING|HandTracking|hand tracking|handtracking|Camera.*(stream|provider)|TrackingService" | tail -n 200'

section 'interpretation'
echo 'Service or region presence does not prove hand samples are advancing.'
echo 'This CLI has no verified hand decoder; do not read HandTrackingStream as raw bytes.'
echo 'Use the v71 Settings panel to change the documented hand preference, then rerun this report.'
