#!/system/bin/sh
# HZOS XR bring-up control. Run as root from /data/local/tmp/hzxr. See docs/XR_BRINGUP.md.
#   flat [scale=0.36 shift=0 y=0]   head-locked flat desktop, no XR runtime needed
#   flat-stop
#   install     copy the staged libraries into the writable GSI system_ext (then: restart)
#   restart     restart Android without leaving the GSI
#   uninstall   remove exactly those files
#   check       is every prerequisite in place?
#   start       swap in the v2.10 daemons and start the runtime service
#   power       publish oculus.internal.power.IVrPowerManager/default (raw 1 awake / 3 asleep)
#   power-stop  stop the power service
#   cms [stop]  guarded start/stop of the v2.10 CMSHeadset host (requires persist.ovr.skipctrlfwupdate=true,
#               IVrPowerManager up, and com.oculus.panelapp.settings disabled + stopped)
#   client [desktop|world|shell]  start the OpenXR client (shell: HZOS Shell + dock in XR, world-locked)
#   status      processes, binder names, compositor layers
#   stop        stop the XR side and restore the v71 daemons
#   apex        optional: mount the stock com.meta.xr payload at /apex/com.meta.xr
HERE=/data/local/tmp/hzxr
SYSEXT=/system/system_ext
RUNTIME=com.oculus.systemdriver
SERVICE=$RUNTIME/com.oculus.vrruntimeservice.VrRuntimeService
LIST=$HERE/installed.txt
JAR=$HERE/tools/hzos-xr-tools.jar

[ "$(id -u)" = 0 ] || { echo "run as root (adb root)"; exit 1; }

running() { [ -f "$HERE/$1.pid" ] && kill -0 "$(cat "$HERE/$1.pid")" 2>/dev/null; }

spawn() { # name command...
    name=$1; shift
    running "$name" && { echo "$name already running"; return; }
    nohup "$@" >"$HERE/$name.log" 2>&1 </dev/null &
    echo $! >"$HERE/$name.pid"
    echo "$name pid $!"
}

halt() {
    running "$1" && kill "$(cat "$HERE/$1.pid")"
    rm -f "$HERE/$1.pid"
}

java_tool() { # name class args...
    name=$1; class=$2; shift 2
    spawn "$name" env CLASSPATH="$JAR" app_process /system/bin "$class" "$@"
}

cms_tool() { # apk data-dir lib-dir
    spawn cms env LD_LIBRARY_PATH=$HERE/hzlibs:$SYSEXT/lib64:/system/lib64:/vendor/lib64 \
        CLASSPATH=$JAR:$HERE/cms/CMSHeadset.apk:$HERE/cms/com.oculus.os.platform.jar:$HERE/cms/hzos-framework.jar \
        app_process /system/bin CmsHost "$@"
}

settings_disabled() { # the hosted v71 Settings declares OVRRemoteService too and must not compete with CMS
    pm path com.oculus.panelapp.settings >/dev/null 2>&1 || return 0
    pm list packages -d 2>/dev/null | grep -qx "package:com.oculus.panelapp.settings"
}

wait_service() {
    i=0
    while [ $i -lt 10 ]; do
        service check "$1" | grep -q ': found' && { echo "  $1: found"; return 0; }
        sleep 1; i=$((i + 1))
    done
    echo "  $1: MISSING"
    return 1
}

writable() { # system_ext can be a mount of its own
    mount -o remount,rw / 2>/dev/null
    mount -o remount,rw $SYSEXT 2>/dev/null
}

quest_model() {
    chmod 0755 "$HERE/tools/setro"
    if [ "$(getprop ro.product.model)" != "Quest 2" ]; then
        "$HERE/tools/setro" ro.product.model "Quest 2" && echo "ro.product.model is now '$(getprop ro.product.model)' until reboot"
    fi
    # The v2.10 mrsystemservice/libmrengine derives its MR device name from ro.product.device. On the GSI that is
    # "tdgsi_arm64_ab" -> "Unknown device name" fatal; "hollywood" is accepted and lets mrsystemservice start.
    if [ "$(getprop ro.product.device)" != "hollywood" ]; then
        "$HERE/tools/setro" ro.product.device "hollywood" && echo "ro.product.device is now '$(getprop ro.product.device)' until reboot"
    fi
}

case "$1" in
flat)
    shift
    java_tool flat FlatStereo "$@"
    sleep 2; cat "$HERE/flat.log"
    ;;
flat-stop) halt flat ;;

install)
    writable
    touch $SYSEXT/.hzxr 2>/dev/null || { echo "system_ext is not writable"; exit 1; }
    rm -f $SYSEXT/.hzxr
    (cd "$HERE/system_ext" && find . -type f) | sed 's|^\./||' >"$HERE/files.txt"
    # Only count the files that are new or changed: system_ext is small and re-installing an unchanged tree
    # otherwise fails the free-space check once the first copy is in place.
    need=0
    while read -r file; do
        src="$HERE/system_ext/$file"; dst="$SYSEXT/$file"
        if [ ! -e "$dst" ] || ! cmp -s "$src" "$dst"; then
            if [ ! -e "$dst" ] || grep -qx "$dst" "$LIST"; then
                size=$(stat -c %s "$src" 2>/dev/null || echo 0)
                need=$((need + (size + 4095) / 1024 + 4))
            fi
        fi
    done <"$HERE/files.txt"
    free=$(df -k $SYSEXT | tail -1 | awk '{print $4}')
    [ "$free" -gt "$((need + 2048))" ] || { echo "need ${need}K, only ${free}K free"; exit 1; }
    [ -f "$LIST" ] || : >"$LIST"
    copy() { # source target mode
        # Never replace something this script did not put there.
        if [ -e "$2" ] && ! grep -qx "$2" "$LIST"; then echo "kept existing $2"; return; fi
        # Identical files are left alone: saves flash and avoids "Text file busy" on running daemons.
        if [ -e "$2" ] && cmp -s "$1" "$2"; then return; fi
        mkdir -p "$(dirname "$2")"
        cp "$1" "$2" && chmod "$3" "$2" && chown 0:0 "$2" || { echo "copy failed: $2"; exit 1; }
        grep -qx "$2" "$LIST" || echo "$2" >>"$LIST"
    }
    while read -r file; do
        mode=0644; case "$file" in bin/*) mode=0755 ;; esac
        copy "$HERE/system_ext/$file" "$SYSEXT/$file" $mode
    done <"$HERE/files.txt"
    for file in "$HERE"/system_etc/*; do [ -f "$file" ] && copy "$file" "/system/etc/$(basename "$file")" 0644; done
    for file in "$HERE"/system_etc/init/*.rc; do
        [ -f "$file" ] && copy "$file" "/system/etc/init/$(basename "$file")" 0644
    done
    restorecon /system/etc/init/hzxr_memorybroker.rc 2>/dev/null
    # Lineage's GSI ships no android.software.activities_on_secondary_displays feature XML, so
    # ActivityTaskManagerService.mSupportsMultiDisplay is false and ActivityOptions.setLaunchDisplayId()
    # is rerouted to display 0. The HZOS XR shell needs org.hzos.shell/.XrShellActivity on FlatXr's
    # VirtualDisplay. The system ext4 image has no free data blocks (copied files become 0 bytes), so
    # keep the XML on /data and point a fast (inline) symlink at it. Takes effect after a reboot.
    perm=/system/etc/permissions/android.software.activities_on_secondary_displays.xml
    feature="$HERE/system_etc_permissions/android.software.activities_on_secondary_displays.xml"
    if [ -f "$feature" ]; then
        mkdir -p /data/local/hzos
        cp "$feature" /data/local/hzos/multidisplay.xml
        chmod 0644 /data/local/hzos/multidisplay.xml
        if [ ! -L "$perm" ] && [ -s "$perm" ]; then
            echo "kept existing $perm"
        elif [ ! -L "$perm" ] || [ "$(readlink "$perm")" != /data/local/hzos/multidisplay.xml ]; then
            rm -f "$perm"
            mkdir -p /system/etc/permissions
            ln -s /data/local/hzos/multidisplay.xml "$perm"
        fi
        restorecon "$perm" 2>/dev/null
        echo "secondary-display feature: $perm -> /data/local/hzos/multidisplay.xml (reboot to apply)"
    fi
    # The stock linker is patched to read system_ext's public.libraries-{meta,oculus}.txt; the GSI's bionic
    # only reads the standard /system/etc/public.libraries.txt. Without this block a data app (FlatXr ->
    # libopenxr_forwardloader.so -> OsSdkLoader) cannot dlopen libossdk.oculus.so / libripcmanager.oculus.so
    # by name even though they sit in /system/system_ext/lib64 (which is on the default search path).
    # "nopreload" is required: zygote (both the 32-bit and 64-bit instances) preloads every public library
    # unless told otherwise, and these exist only as 64-bit files; without it zygote crash-loops with
    # "Error preloading public library libhzos.meta.so ... not found" (device-tested 2026-12-30).
    # Zygote reads the list once, so a *reboot* is needed for a newly added block to take effect.
    if [ -f /system/etc/public.libraries.txt ] && ls "$HERE"/system_ext/etc/public.libraries-*.txt >/dev/null 2>&1; then
        # Drop every line belonging to a previous HZOS block (not only the markers): the old version left the
        # library lines behind, so each install duplicated ~20 lines until the 100%-full /system ext4 truncated
        # the file at a 4 KiB boundary (seen on device: 16 copies, cut mid-line). Rebuild GSI base + one block.
        cat "$HERE"/system_ext/etc/public.libraries-*.txt > "$HERE/hzos_libs.txt"
        awk 'NR==FNR { names[$1]=1; next } /^#/ { next } NF && !($1 in names) { print }' \
            "$HERE/hzos_libs.txt" /system/etc/public.libraries.txt > "$HERE/public.libraries.tmp"
        {
            cat "$HERE/public.libraries.tmp"
            echo '# HZOS XR public libraries'
            cat "$HERE"/system_ext/etc/public.libraries-*.txt | tr -d '\r' \
                | sed 's/[[:space:]]*$//' | grep -v '^#' | grep -v '^$' | sed 's/$/ nopreload/'
            echo '# end HZOS XR public libraries'
        } > /system/etc/public.libraries.txt
        restorecon /system/etc/public.libraries.txt 2>/dev/null
        echo "public.libraries.txt updated (takes effect after reboot)"
    fi
    sync
    echo "installed $(wc -l <"$LIST") files; now run '$0 restart' so zygote reads public.libraries-*.txt"
    ;;
restart)
    quest_model # before zygote, which caches Build.MODEL
    stop; sleep 2; start
    # apexd is a disabled one-shot in the v137 boot image; without it system_server blocks on apexservice.
    start apexd
    i=0
    while [ $i -lt 90 ] && ! service check package | grep -q ': found'; do sleep 2; i=$((i + 1)); done
    wait_service apexservice; wait_service package
    ;;
uninstall)
    [ -f "$LIST" ] || { echo "nothing installed"; exit 0; }
    writable
    while read -r file; do rm -f "$file"; done <"$LIST"
    rm -f "$LIST"; sync
    echo "removed; now run '$0 restart'"
    ;;

check)
    for file in $SYSEXT/lib64/libossdk.oculus.so $SYSEXT/lib64/libosndk.lazy.so $SYSEXT/lib64/log.so \
        $SYSEXT/bin/hzxr_runtimeipcbroker $SYSEXT/etc/public.libraries-oculus.txt; do
        [ -f $file ] && echo "ok       $file" || echo "MISSING  $file"
    done
    [ -d /system_ext/lib64 ] && [ -f /system_ext/lib64/libosndk.lazy.so ] && echo "ok       /system_ext resolves" \
        || echo "MISSING  /system_ext/lib64/libosndk.lazy.so (libossdk opens it by this path)"
    for package in com.hzos.xr.permissions $RUNTIME com.hzos.flatxr; do
        pm path $package >/dev/null 2>&1 && echo "ok       $package" || echo "MISSING  $package"
    done
    model=$(getprop ro.product.model)
    [ "$model" = "Quest 2" ] && echo "ok       ro.product.model" || echo "WARNING  ro.product.model is '$model'; the runtime expects 'Quest 2'"
    dumpsys package $RUNTIME | grep -E 'ACCESS_SURFACE_FLINGER|READ_SETTINGS' | sort -u
    getprop init.svc.vendor.oculus.sensors-hal-1-0; pidof trackingservice || echo "trackingservice is not running"
    ;;

start)
    # Meta composes through its own composer service unless this is set; the GSI only has SurfaceFlinger.
    setprop persist.oculus.strata.disable true
    # Stock value; the runtime and the framework classes in VrDriver gate features on it. It can only be set
    # while unset, lasts until reboot, and is why v71 apps should not be tested in the same boot.
    [ -n "$HZXR_KEEP_VERSION" ] || [ -n "$(getprop ro.vros.build.version)" ] || setprop ro.vros.build.version 210
    quest_model
    stop hzos_vrfocusserver; stop hzos_settingsserver
    # The v71 daemon owns /data/oculus/preferences; give the v2.10 one its own database.
    if [ ! -f /data/oculus/.hzxr ]; then
        [ -d /data/oculus/preferences ] && cp -a /data/oculus/preferences /data/oculus/preferences.v71
        mkdir -p /data/oculus/preferences/db /data/oculus/settings
        touch /data/oculus/.hzxr
    fi
    # The v2.10 preferences daemon checks PermissionCache::checkCallingPermission; preload our
    # shim so it recognises the named runtime process (com.oculus.vrruntimeservice) as
    # com.oculus.systemdriver instead of denying READ_SETTINGS.
    # hzxr_prefs.so answers the per-key permission lookup with Read&Write (2) so the runtime's
    # PreferencesManager can register. (It must return one row and take two parameters; see prefs.cpp.)
    # The GSI package manager never registers app schemas, so the runtime's keys are missing from the
    # preferences table: seed them from the runtime APK's own schema resources before the daemon opens it.
    if ! running settingsserver && [ -f "$HERE/tools/seed_runtime_prefs.sql" ] \
        && [ -f /data/oculus/preferences/db/system.db ]; then
        # The app data dir's owner is the runtime uid; dumpsys package output varies between builds.
        uid=$(stat -c %u /data/user/0/$RUNTIME 2>/dev/null)
        [ -n "$uid" ] || uid=$(dumpsys package $RUNTIME 2>/dev/null | sed -n 's/.*userId=\([0-9][0-9]*\).*/\1/p' | head -1)
        if [ -n "$uid" ]; then
            sed "s/__RUNTIME_UID__/$uid/g" "$HERE/tools/seed_runtime_prefs.sql" > "$HERE/seed_prefs.tmp.sql"
            if sqlite3 /data/oculus/preferences/db/system.db < "$HERE/seed_prefs.tmp.sql"; then
                echo "seeded runtime preference schema for uid $uid"
            else
                echo "WARNING: preference schema seed failed"
            fi
        else
            echo "WARNING: could not resolve $RUNTIME uid; preference schema not seeded"
        fi
    fi
    # Hand tracking: the v2.10 PreferencesService keeps system-scope values in system.db and
    # user/crossUser-scope values in user0.db (reading only system.db showed hand_tracking_opt_in=true
    # while the runtime still logged 'hands are not opted in' and cleared hand_tracking_enabled).
    # seed_tracking_prefs.sql (tracking/gen_tracking_prefs_sql.py) sets hand_tracking_enabled=true in
    # system.db, hand_tracking_opt_in=true in user0.db, and grants the runtime read access to the
    # legacy opt-in key. Apply it before settingsserver opens the database.
    if ! running settingsserver && [ -f "$HERE/tools/seed_tracking_prefs.sql" ] \
        && [ -f /data/oculus/preferences/db/system.db ]; then
        [ -f /data/oculus/preferences/db/user0.db ] || sqlite3 /data/oculus/preferences/db/user0.db \
            "CREATE TABLE IF NOT EXISTS preference_values (key TEXT NOT NULL PRIMARY KEY, current_value TEXT);"
        if sqlite3 /data/oculus/preferences/db/system.db < "$HERE/tools/seed_tracking_prefs.sql"; then
            echo "applied hand-tracking preference seed (hand_tracking_enabled / hand_tracking_opt_in)"
        else
            echo "WARNING: hand-tracking preference seed failed"
        fi
    fi
    # IMemoryBrokerService/default is normally registered by stock system_server (Oculus MemoryBrokerService).
    # At boot /system/etc/init/hzxr_memorybroker.rc starts hzxr_memorybroker at early-boot; if that did not happen
    # (e.g. installed after boot), spawn it now. It must exist before trackingservice's host connection registers.
    if ! service check oculus.internal.tracking.IMemoryBrokerService/default | grep -q ': found'; then
        spawn memorybroker $SYSEXT/bin/hzxr_memorybroker
        i=0
        while [ $i -lt 10 ] && ! service check oculus.internal.tracking.IMemoryBrokerService/default | grep -q ': found'; do
            sleep 1; i=$((i + 1))
        done
    fi
    spawn settingsserver env LD_PRELOAD=$SYSEXT/lib64/log.so:$SYSEXT/lib64/hzxr_prefs.so $SYSEXT/bin/hzxr_settingsserver; wait_service PreferencesService
    # hzxr_vrfocus_shim.so lets the hosted v71 SystemUX dock and Library panel call v2.10 VrFocusService
    # (registerVrTopActivityListener / getImmersiveApp) without the SecurityException that killed both
    # processes while the v2.10 runtime was up. Only v71 UI packages are granted; others use libbinder.
    spawn vrfocusserver env LD_PRELOAD=$SYSEXT/lib64/hzxr_vrfocus_shim.so $SYSEXT/bin/hzxr_vrfocusserver; wait_service vrfocus
    java_tool ipchelper RuntimeIpcHelper;                               wait_service runtimeipchelper
    # Stub for system_server's interoperable_volumetric_window (ClientMgr init waits on it forever on the GSI).
    # hzxr_memorybroker (early-boot) also registers this service natively so memorybroker::registerService() can
    # finish before trackingservice starts; only launch the Java stub if that did not happen.
    if ! service check interoperable_volumetric_window | grep -q ': found'; then
        java_tool vwrstub VolumetricStub;                               wait_service interoperable_volumetric_window
    fi
    spawn vrdevice $SYSEXT/bin/hzxr_vrdevicemanagerserver;              wait_service vrdevice
    spawn runtimeipcbroker $SYSEXT/bin/hzxr_runtimeipcbroker
    wait_service oculus.internal.IRuntimeIpcBroker/default || { tail -5 "$HERE/runtimeipcbroker.log"; exit 1; }
    dumpsys deviceidle whitelist +$RUNTIME >/dev/null
    input keyevent KEYCODE_WAKEUP # the compositor waits for a vsync, which an idle display does not produce
    logcat -c
    am start-service -n $SERVICE
    # Native init takes about 23 s, on its own thread (AsyncRuntimeAppFactory).
    i=0
    while [ $i -lt 60 ] && ! logcat -d -s HzosXrRuntime | grep -q finished; do
        sleep 1; i=$((i + 1))
        [ $i -gt 3 ] && [ -z "$(pidof com.oculus.vrruntimeservice)" ] && { echo "the runtime process died"; break; }
    done
    logcat -d -s HzosXrRuntime | tail -2
    # Mixed Reality system service (stock late_start user system): with ro.product.device=hollywood it starts,
    # registers oculus.internal.IMrSystemService and hosts the RuntimeIPC servers MrSystemServiceIPCServer /
    # MrServiceIPCServer / OpenXrSupportServer. Started after the runtime is up so its RuntimeServiceServer
    # client connects; the runtime picks up the server through the broker. libmrengine.so + libperfetto_telemetry.so
    # live in /data (hzlibs) because the system_ext image cannot take more data blocks.
    mkdir -p /data/misc/mrsystemservice
    chmod 0775 /data/misc/mrsystemservice
    chown system:system /data/misc/mrsystemservice
    spawn mrsystemservice env LD_LIBRARY_PATH=$HERE/hzlibs:$SYSEXT/lib64:/system/lib64:/vendor/lib64 $SYSEXT/bin/hzxr_mrsystemservice
    exec sh "$0" status
    ;;

client)
    dumpsys deviceidle whitelist +com.hzos.flatxr >/dev/null
    am force-stop com.hzos.flatxr
    if [ "$2" = desktop ]; then
        am start -n com.hzos.flatxr/.FlatXrActivity --ez desktop true
        echo "the display id is in the FlatXr lines below; then: am start --display ID -n <package/activity>"
    elif [ "$2" = world ]; then
        # test card anchored in LOCAL space (three quads at different depths) + head pose logging: 6DoF check
        am start -n com.hzos.flatxr/.FlatXrActivity --ez world true
    elif [ "$2" = shell ]; then
        # HZOS XR Shell: HZOS Shell + real v71 dock on a world-locked panel (LOCAL space) via the OpenXR compositor
        am start -n com.hzos.flatxr/.FlatXrActivity --ez shell true
    else
        am start -n com.hzos.flatxr/.FlatXrActivity
    fi
    sleep 5
    logcat -d -s FlatXr | tail -25
    ;;

power)
    java_tool power VrPowerManagerService
    wait_service oculus.internal.power.IVrPowerManager/default
    ;;
power-stop) halt power ;;

cms)
    if [ "$2" = stop ]; then halt cms; exit 0; fi
    if [ "$(getprop persist.ovr.skipctrlfwupdate)" != "true" ]; then
        echo "refusing CMS: set 'setprop persist.ovr.skipctrlfwupdate true' first"
        echo "(CMSHeadset reads it once when its library loads; without it the controller firmware updater may run)"
        exit 1
    fi
    if ! settings_disabled; then
        echo "refusing CMS: com.oculus.panelapp.settings is installed and still enabled"
        echo "run: pm disable-user --user 0 com.oculus.panelapp.settings"
        exit 1
    fi
    if pm path com.oculus.panelapp.settings >/dev/null 2>&1; then
        am force-stop com.oculus.panelapp.settings
        if [ -n "$(pidof com.oculus.panelapp.settings)" ]; then
            echo "refusing CMS: com.oculus.panelapp.settings is still running"
            exit 1
        fi
    fi
    service check oculus.internal.power.IVrPowerManager/default | grep -q ': found' \
        || { echo "refusing CMS: IVrPowerManager is not published (run '$0 power' first)"; exit 1; }
    for file in $HERE/cms/CMSHeadset.apk $HERE/cms/com.oculus.os.platform.jar $HERE/cms/hzos-framework.jar; do
        [ -f "$file" ] || { echo "missing $file (push the staged cms directory first)"; exit 1; }
    done
    mkdir -p $HERE/cms-data
    cms_tool $HERE/cms/CMSHeadset.apk $HERE/cms-data $HERE/hzlibs
    sleep 3
    tail -12 "$HERE/cms.log" 2>/dev/null
    ;;

status)
    for name in settingsserver vrfocusserver ipchelper vwrstub vrdevice runtimeipcbroker mrsystemservice; do
        running $name && echo "up    $name" || { echo "DOWN  $name"; tail -2 "$HERE/$name.log" 2>/dev/null; }
    done
    for name in power cms; do
        running $name && echo "up    $name" || echo "off   $name $(tail -1 "$HERE/$name.log" 2>/dev/null)"
    done
    pid=$(pidof com.oculus.vrruntimeservice)
    echo "com.oculus.vrruntimeservice pid: ${pid:-none}"
    service list | grep -iE 'PreferencesService|vrfocus|vrdevice|runtimeipc|tracking|IVrPowerManager|OVRRemoteService|cm_wifi|cms_hmd_rpc'
    echo "layers:"; dumpsys SurfaceFlinger --list | grep -iE 'vr_compositor|hzos_flat' || echo "  no vr_compositor layer"
    logcat -d -s HzosXrRuntime HzosXrSurface OsSdk RuntimeIpcManager RuntimeIpcBroker VrRuntimeService | tail -30
    ;;

stop)
    am force-stop com.hzos.flatxr; am stop-service -n $SERVICE >/dev/null 2>&1; am force-stop $RUNTIME
    for name in cms power mrsystemservice runtimeipcbroker vrdevice ipchelper vwrstub vrfocusserver settingsserver; do halt $name; done
    if [ -d /data/oculus/preferences.v71 ]; then
        rm -rf /data/oculus/preferences.v210; mv /data/oculus/preferences /data/oculus/preferences.v210
        mv /data/oculus/preferences.v71 /data/oculus/preferences
    fi
    rm -f /data/oculus/.hzxr
    start hzos_settingsserver; start hzos_vrfocusserver
    ;;

apex)
    # Read-only loop mount of the payload inside the stock file; /odm itself is not touched.
    mountpoint -q /apex/com.meta.xr && { echo "already mounted"; exit 0; }
    unzip -o -q /odm/apex/com.meta.xr.apex apex_payload.img -d "$HERE" || exit 1
    mkdir -p /apex/com.meta.xr
    nsenter -t 1 -m -- mount -t ext4 -o ro,loop "$HERE/apex_payload.img" /apex/com.meta.xr && ls /apex/com.meta.xr
    ;;

*) sed -n '2,17p' "$0" ;;
esac
