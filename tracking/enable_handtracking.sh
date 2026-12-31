#!/system/bin/sh
# Apply the generated split-scope preference seed before PreferencesService starts.
# Usage: enable_handtracking.sh /path/to/seed_tracking_prefs.sql

PATH=/system/bin:/system/xbin:$PATH
SYSTEM_DB=/data/oculus/preferences/db/system.db
USER_DB=/data/oculus/preferences/db/user0.db
SEED=${1:-}

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'enable_handtracking: run from an adb root shell or the root hzxr.sh startup path' >&2
    exit 77
fi
if [ -z "$SEED" ] || [ ! -r "$SEED" ]; then
    echo 'usage: enable_handtracking.sh /path/to/seed_tracking_prefs.sql' >&2
    exit 2
fi
if [ ! -r "$SYSTEM_DB" ] || [ ! -r "$USER_DB" ]; then
    echo "enable_handtracking: expected both $SYSTEM_DB and $USER_DB to exist" >&2
    exit 3
fi
if [ "$(getprop init.svc.settingsserver 2>/dev/null)" = running ]; then
    echo 'enable_handtracking: PreferencesService is running; stop hzxr first or call before spawn settingsserver' >&2
    exit 4
fi
if ! command -v sqlite3 >/dev/null 2>&1; then
    echo 'enable_handtracking: sqlite3 is not installed on this GSI' >&2
    exit 127
fi

echo "applying split-scope tracking seed from $SEED"
sqlite3 "$SYSTEM_DB" <"$SEED"
rc=$?
if [ "$rc" -ne 0 ]; then
    echo "enable_handtracking: sqlite3 failed with exit=$rc" >&2
    exit "$rc"
fi
echo 'seeded hand_tracking_opt_in=true in user0.db and hand_tracking_enabled=true in system.db'
echo 'start hzxr next, then run preferences_check.sh to inspect the active state'
