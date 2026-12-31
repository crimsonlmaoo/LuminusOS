#!/system/bin/sh
# Explicit, bounded IDomainPowerGate helper. Does not keep a wake loop alive.

PATH=/system/bin:/system/xbin:$PATH
SVC='oculus.internal.power.IDomainPowerGate/trackingserver'
DESC='oculus.internal.power.IDomainPowerGate'

usage() {
    cat <<'EOF'
Usage: power_gate.sh status|running|standby|cycle

Run as root on the Quest 2. "cycle" requests Standby, waits one second, then
requests Running. The script reports the Binder result and the tracking dump;
it does not claim a transition succeeded unless dumpsys shows the state.
EOF
}

if [ "$(id -u 2>/dev/null)" != 0 ]; then
    echo 'power_gate: run as root' >&2
    exit 77
fi

show_state() {
    echo '--- tracking state ---'
    if command -v dumpsys >/dev/null 2>&1; then
        dump="/data/local/tmp/tracking-power-gate-$(date +%s)-$$.txt"
        dumpsys tracking >"$dump" 2>&1
        rc=$?
        echo "dumpsys tracking exit=$rc file=$dump"
        grep -i -E 'Engine State|Power state|systemState|tracking' "$dump" || true
    else
        echo 'dumpsys unavailable'
    fi
}

call_gate() {
    code="$1"
    case "$code" in
        1) label=RUNNING ;;
        2) label=STANDBY ;;
        *) echo "power_gate: invalid transaction $code" >&2; return 2 ;;
    esac
    if ! service check "$SVC" >/dev/null 2>&1; then
        echo "power_gate: missing Binder service $SVC" >&2
        return 3
    fi
    echo "--- request $label (transaction $code) ---"
    service call "$SVC" "$code" s16 "$DESC" 2>&1
    rc=$?
    echo "Binder command exit=$rc"
    return "$rc"
}

case "${1:-}" in
    status)
        if service check "$SVC" 2>&1; then
            show_state
        else
            echo "power_gate: missing Binder service $SVC" >&2
            show_state
            exit 3
        fi
        ;;
    running)
        call_gate 1
        rc=$?
        show_state
        exit "$rc"
        ;;
    standby)
        call_gate 2
        rc=$?
        show_state
        exit "$rc"
        ;;
    cycle)
        call_gate 2 || exit $?
        sleep 1
        call_gate 1 || exit $?
        show_state
        ;;
    -h|--help|'') usage ;;
    *) usage >&2; exit 2 ;;
esac
