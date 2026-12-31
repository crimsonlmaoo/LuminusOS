#!/system/bin/sh
# Read-only survey of hand-tracking preference scope, values, permissions, and runtime status.

PATH=/system/bin:/system/xbin:$PATH
SYSTEM_DB=/data/oculus/preferences/db/system.db
USER_DB=/data/oculus/preferences/db/user0.db

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'preferences_check: run from an adb root shell' >&2
    exit 77
fi
if [ ! -r "$SYSTEM_DB" ]; then
    echo "preferences_check: database is not readable: $SYSTEM_DB" >&2
    exit 2
fi
if ! command -v sqlite3 >/dev/null 2>&1; then
    echo 'preferences_check: sqlite3 is not installed on this GSI' >&2
    exit 127
fi

echo '===== PreferencesService ====='
service list 2>&1 | grep -iE 'PreferencesService|preferences' || true

echo '===== system.db schema and values ====='
sqlite3 -header -column "$SYSTEM_DB" "
SELECT p.key,
       p.type,
       p.scope,
       COALESCE(p.default_value, '<NULL>') AS default_value,
       COALESCE(v.current_value, '<NULL>') AS system_db_value
FROM preferences AS p
LEFT JOIN preference_values AS v ON v.key = p.key
WHERE p.key IN (
  'hand_tracking_enabled',
  'hand_tracking_opt_in',
  'hand_tracking_opt_in_v20',
  'hand_tracking_use_iot',
  'hand_tracking_opt_in_consent_decision_time',
  'multimodal_hands_and_controllers_enabled',
  'hand_tracking_transition_user_preference'
)
ORDER BY p.key;"

echo '===== systemdriver and legacy permission rows ====='
sqlite3 -header -column "$SYSTEM_DB" "
SELECT key, package_uid, package_name, permission
FROM permissions
WHERE key IN ('hand_tracking_opt_in', 'hand_tracking_enabled')
ORDER BY key, package_name, package_uid;"

echo '===== user0.db values (scope 1/2) ====='
if [ -r "$USER_DB" ]; then
    sqlite3 -header -column "$USER_DB" "
SELECT key, current_value
FROM preference_values
WHERE key IN (
  'hand_tracking_opt_in',
  'hand_tracking_opt_in_v20',
  'hand_tracking_opt_in_consent_decision_time',
  'multimodal_hands_and_controllers_enabled',
  'hand_tracking_transition_user_preference'
)
ORDER BY key;"
else
    echo "user database missing: $USER_DB"
fi

echo '===== full tracking dump captured to file ====='
dump="/data/local/tmp/tracking-preferences-$(date +%s)-$$.txt"
dumpsys tracking >"$dump" 2>&1
rc=$?
echo "dumpsys tracking exit=$rc file=$dump"
grep -iE 'state_translator|frequency_mode|num_frames|camera_fps|valid_hand_poses|hands (ENABLED|DISABLED)|hand tracking status' "$dump" || true

logdump="/data/local/tmp/tracking-preferences-logcat-$(date +%s)-$$.txt"
logcat -d >"$logdump" 2>&1
echo "full logcat captured to $logdump"
grep -iE "failed to get initial state for preference 'hand_tracking_opt_in'|Tracking Service reports hands|clearing stale hand_tracking_enabled|HANDS (ENABLED|DISABLED)" "$logdump" || true
