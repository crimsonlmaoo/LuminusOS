#!/system/bin/sh
# Enable the Android Bluetooth stack and open HZOS's hosted controller settings.
# Preference values are seeded by the generated SQL during hzxr.sh start.

PATH=/system/bin:/system/xbin:$PATH

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'enable_bluetooth_for_pairing: run from an adb root shell' >&2
    exit 77
fi

echo '===== enabling Bluetooth ====='
svc bluetooth enable 2>&1
sleep 2
bt="$(settings get global bluetooth_on 2>/dev/null)"
echo "Settings.Global.bluetooth_on=${bt:-unavailable}"
if [ "$bt" != 1 ]; then
    echo 'Bluetooth did not report ON; inspect dumpsys bluetooth_manager before pairing.' >&2
    dumpsys bluetooth_manager >/data/local/tmp/tracking-bluetooth-manager.txt 2>&1
    echo 'full Bluetooth dump: /data/local/tmp/tracking-bluetooth-manager.txt'
    exit 5
fi

echo '===== opening hosted v71 Controller settings ====='
am start -n org.hzos.shell/.ShellActivity \
    -a org.hzos.shell.action.OPEN_ROUTE \
    --es route systemux://settings/controllers 2>&1
echo 'Select Pair Controller and follow the on-screen Touch pairing instructions.'
echo 'After pairing, run controller_check.sh and hold each control during --watch.'
