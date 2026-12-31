#!/system/bin/sh
# Read-only by default. Restart and power-gate operations require explicit flags.

PATH=/system/bin:/system/xbin:$PATH
restart=none
do_wake=0
show_inputs=0

usage() {
    cat <<'EOF'
Usage: health_check.sh [--restart tracking|sensors|both] [--wake] [--inputs]

Run from an adb root shell on the Quest 2. Default mode only reads service,
sensor, camera, process, and tracking state. --restart is opt-in and uses init's
ctl.restart property. --wake asks IDomainPowerGate for Standby then Running.
--inputs adds evdev/InputReader inventory; it does not inject input.
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --restart)
            [ "$#" -ge 2 ] || { usage >&2; exit 2; }
            restart="$2"
            shift 2
            ;;
        --wake) do_wake=1; shift ;;
        --inputs) show_inputs=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "health_check: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'health_check: run this script in an adb root shell' >&2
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

case "$restart" in
    none) ;;
    tracking)
        section 'explicit init restart: trackingservice'
        setprop ctl.restart trackingservice
        sleep 2
        ;;
    sensors)
        section 'explicit init restart: sensors HAL (its rc restarts tracking dependents)'
        setprop ctl.restart vendor.oculus.sensors-hal-1-0
        sleep 3
        ;;
    both)
        section 'explicit init restart: sensors HAL then trackingservice'
        setprop ctl.restart vendor.oculus.sensors-hal-1-0
        sleep 3
        setprop ctl.restart trackingservice
        sleep 2
        ;;
    *) echo "health_check: invalid --restart value: $restart" >&2; exit 2 ;;
esac

if [ "$do_wake" -eq 1 ]; then
    section 'explicit power-gate wake: Standby then Running'
    if service check 'oculus.internal.power.IDomainPowerGate/trackingserver' >/dev/null 2>&1; then
        service call 'oculus.internal.power.IDomainPowerGate/trackingserver' 2 s16 'oculus.internal.power.IDomainPowerGate' 2>&1
        sleep 1
        service call 'oculus.internal.power.IDomainPowerGate/trackingserver' 1 s16 'oculus.internal.power.IDomainPowerGate' 2>&1
        sleep 1
    else
        echo 'Power gate service is absent; wake request skipped.'
    fi
fi

run 'init service state' sh -c 'for n in trackingservice vendor.oculus.sensors-hal-1-0 calibration_svr sensorproxy mrsystemservice cameraserver; do printf "%s=" "$n"; getprop "init.svc.$n"; done'
run 'tracking process' sh -c 'ps -A | grep -E "trackingservice|sensors@1.0-service|mrsystemservice|sensorproxy|calibration_svr|cameraserver"'
run 'Binder tracking services' sh -c 'service list | grep -E "tracking|IDomainPowerGate|MemoryBroker|HandTracking|ControllerTracking|parfait"'
run 'HIDL sensors and camera-provider services' sh -c 'lshal 2>/dev/null | grep -E "sensors@2.0|vendor.oculus.hardware.sensors@1.0"'
run 'dumpsys tracking' dumpsys tracking
run 'dumpsys sensorservice' dumpsys sensorservice
run 'camera provider / cameraserver dump' dumpsys media.camera

section 'controller pose CLI'
if [ -x /system_ext/bin/trackinginterface_cli ]; then
    LD_LIBRARY_PATH=/system_ext/lib64:/odm/lib64:/vendor/lib64 \
        /system_ext/bin/trackinginterface_cli getcontrollertrackingdata 20 json 2>&1
    echo "[exit=$?]"
else
    echo 'trackinginterface_cli not found at /system_ext/bin/trackinginterface_cli'
fi

section 'head pose CLI'
if [ -x /system_ext/bin/trackinginterface_cli ]; then
    LD_LIBRARY_PATH=/system_ext/lib64:/odm/lib64:/vendor/lib64 \
        /system_ext/bin/trackinginterface_cli getHeadTrackingData 100 json 2>&1
    echo "[exit=$?]"
else
    echo 'trackinginterface_cli not found at /system_ext/bin/trackinginterface_cli'
fi

section 'hand service and shared-memory mappings'
service check 'oculus.internal.tracking.IHandTrackingService/default' 2>&1
pid="$(pidof trackingservice 2>/dev/null)"
if [ -n "$pid" ]; then
    echo "trackingservice pid=$pid"
    grep -E 'HandTrackingStream|TS_CONTROLLER_TRACKING|TrackingServiceHeadTracker' "/proc/$pid/maps" 2>&1 || \
        echo 'No matching named regions, or /proc maps access was denied.'
else
    echo 'trackingservice process not found; no maps can be inspected.'
fi

if [ "$show_inputs" -eq 1 ]; then
    run 'input device inventory' getevent -lp
    run 'Android InputReader state' dumpsys input
fi

section 'end'
echo 'No pose or hand/controller data is inferred from service presence alone.'
