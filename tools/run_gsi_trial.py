import subprocess, sys, time, base64, pathlib, os, shutil

ROOT = pathlib.Path(__file__).resolve().parents[1]
adb = os.environ.get("ADB") or shutil.which("adb")
fb = os.environ.get("FASTBOOT") or shutil.which("fastboot")
ser = os.environ.get("ANDROID_SERIAL")
KUGEL = pathlib.Path(os.environ.get("LUMINUS_KUGEL_BINARY", ROOT / "artifacts" / "kugel_q2"))
EVIDENCE = ROOT / "artifacts" / "evidence" / "prior-gsi-tests"
from root4444 import ensure_forward, root_run


def sh(args, t=15):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=t)
        return ((r.stdout or '') + (r.stderr or '')).strip(), r.returncode
    except Exception as e:
        return str(e), -1


def start_kugel_and_enable_dsu():
    for attempt in range(4):
        # make sure stock is booted
        out, _ = sh([adb, '-s', ser, 'shell', 'getprop', 'sys.boot_completed'])
        if out.strip() != '1':
            out_fb, _ = sh([fb, 'devices'])
            if 'fastboot' in out_fb:
                sh([fb, '-s', ser, 'continue'], 30)
            else:
                sh([adb, '-s', ser, 'reboot'], 15)
            time.sleep(20)
        sh([adb, '-s', ser, 'push', KUGEL, '/data/local/tmp/kugel_q2'], 30)
        sh([adb, '-s', ser, 'shell', 'chmod 755 /data/local/tmp/kugel_q2'], 10)
        sh([adb, '-s', ser, 'shell', 'setsid /data/local/tmp/kugel_q2 -l /data/local/tmp/kg.log </dev/null >/dev/null 2>&1 &'], 10)
        time.sleep(4)
        try:
            o, _ = root_run('id; export PATH=/system/bin:$PATH; gsi_tool enable 2>&1; gsi_tool status', timeout=30)
            if 'uid=0' in o and 'enabled' in o:
                print('DSU enabled OK via Kugel.', flush=True)
                return True
            print('DSU status not enabled yet:', o[:200], flush=True)
        except Exception as e:
            print('root retry:', e, flush=True)
        time.sleep(3)
    return False


def run_trial(boot_img, remote_log_path, tag, wait_s=120):
    if not adb or not fb or not ser:
        raise SystemExit("Set ADB, FASTBOOT, and ANDROID_SERIAL before running this headset helper")
    if not KUGEL.is_file():
        raise SystemExit(f"Kugel binary not found: {KUGEL}")
    print(f'=== TRIAL {tag} boot={boot_img} ===', flush=True)
    if not start_kugel_and_enable_dsu():
        raise SystemExit('Failed to enable DSU via Kugel on stock')

    sh([adb, '-s', ser, 'reboot', 'bootloader'], 20)
    time.sleep(10)
    out, rc = sh([fb, '-s', ser, 'boot', boot_img], 150)
    print('fastboot boot rc=', rc, out, flush=True)

    t0 = time.time()
    gsi_ok = False
    while time.time() - t0 < wait_s:
        a, _ = sh([adb, 'devices'], 8)
        lines = [l for l in a.splitlines()[1:] if l.strip().startswith(ser)]
        if lines:
            st = lines[0].split()[1]
            if st == 'device':
                fp, _ = sh([adb, '-s', ser, 'shell', 'getprop', 'ro.build.fingerprint'], 8)
                bc, _ = sh([adb, '-s', ser, 'shell', 'getprop', 'sys.boot_completed'], 8)
                print(f'[{int(time.time()-t0)}s] ADB device fp={fp[:45]} bc={bc}', flush=True)
                if bc == '1' and fp and not fp.startswith('oculus/'):
                    gsi_ok = True
                    break
            elif st == 'recovery':
                print(f'[{int(time.time()-t0)}s] recovery ADB -> reboot bootloader + continue', flush=True)
                sh([adb, '-s', ser, 'reboot', 'bootloader'], 15)
                time.sleep(10)
                sh([fb, '-s', ser, 'continue'], 40)
                time.sleep(10)
        time.sleep(4)

    if gsi_ok:
        print('SUCCESS GSI sys.boot_completed=1! Taking screenshot...', flush=True)
        time.sleep(3)
        focus, _ = sh([adb, '-s', ser, 'shell', 'dumpsys window | grep mCurrentFocus'], 15)
        print('Focus:', focus)
        p = subprocess.run([adb, '-s', ser, 'exec-out', 'screencap', '-p'], capture_output=True, timeout=30)
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        out_png = EVIDENCE / f"gsi-setup-{tag}-screenshot.png"
        open(out_png, 'wb').write(p.stdout)
        print('Saved screenshot:', out_png, len(p.stdout), flush=True)
        # Also save this log before any sleep/reboot
        try:
            b = base64.b64encode(f'ls -la {remote_log_path} 2>&1; cat {remote_log_path} 2>/dev/null'.encode()).decode()
            out, _ = root_run(f'echo {b} | base64 -d | sh', timeout=60)
            log_path = EVIDENCE / f"attempt-{tag}-log.txt"
            log_path.write_text(out, encoding="utf-8")
        except Exception as e:
            print('log read note on GSI:', e)
        sh([adb, '-s', ser, 'shell', 'input keyevent 223'], 10)
        print('Display sleep requested; stopping interaction per TESTING.md.', flush=True)
        return True

    # Recover to stock Meta (if still in ramdisk wrapper or fastboot or recovery)
    a, _ = sh([adb, 'devices'], 8)
    if 'fastboot' in sh([fb, 'devices'], 8)[0]:
        sh([fb, '-s', ser, 'continue'], 40)
        time.sleep(15)
    elif '\tdevice' in a and 'recovery' not in a and 'oculus' in sh([adb, '-s', ser, 'shell', 'getprop', 'ro.build.fingerprint'], 8)[0]:
        pass  # already stock
    else:
        sh([adb, '-s', ser, 'reboot', 'bootloader'], 15)
        time.sleep(10)
        sh([fb, '-s', ser, 'continue'], 40)
        time.sleep(15)

    # Wait for stock normal
    t0 = time.time()
    while time.time() - t0 < 120:
        a, _ = sh([adb, 'devices'], 8)
        if ser + '\tdevice' in a:
            bc, _ = sh([adb, '-s', ser, 'shell', 'getprop', 'sys.boot_completed'], 8)
            if bc == '1':
                break
        time.sleep(4)

    sh([adb, '-s', ser, 'push', KUGEL, '/data/local/tmp/kugel_q2'], 30)
    sh([adb, '-s', ser, 'shell', 'chmod 755 /data/local/tmp/kugel_q2'], 10)
    sh([adb, '-s', ser, 'shell', 'setsid /data/local/tmp/kugel_q2 -l /data/local/tmp/kg.log </dev/null >/dev/null 2>&1 &'], 10)
    time.sleep(4)
    b = base64.b64encode(f'ls -la {remote_log_path} 2>&1; cat {remote_log_path} 2>/dev/null'.encode()).decode()
    out = ''
    for i in range(5):
        try:
            out, _ = root_run(f'echo {b} | base64 -d | sh', timeout=60)
            if len(out) > 40:
                break
        except Exception:
            pass
        time.sleep(2)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    lp = EVIDENCE / f"attempt-{tag}-log.txt"
    open(lp, 'w', encoding='utf-8').write(out)
    print('Saved trace to', lp, 'chars=', len(out), flush=True)
    kl = [l for l in out.splitlines() if l.strip()]
    print('--- LAST 90 LINES ---', flush=True)
    for l in kl[-90:]:
        print(l[:250], flush=True)
    return False


if __name__ == '__main__':
    run_trial(sys.argv[1], sys.argv[2], sys.argv[3])
