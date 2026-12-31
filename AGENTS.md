# AGENTS.md — LuminusOS Quest 2 agent rules

This repository is an experimental AOSP/LineageOS 21 (Android 14) source tree for Meta Quest 2
(hollywood, Snapdragon XR2 / SM8250). The full GSI has not been built. The base project records
device verification of the stock v2.10 XR runtime, 6DoF head tracking, and HZOS XR Shell; Touch
controller bring-up is incomplete. It also serves as a template for another Quest 2 source project:
see FORK_TEMPLATE.md.

## Read first

1. The local-only fork.md handoff, if present. It contains device state and private paths; never commit it. If absent, start from FORK_TEMPLATE.md and keep the filled copy local.
2. README.md for the public status table.
3. docs/WORKSTREAMS.md for the sanitized technical history and current workstream summary.
4. The topic document under docs/ for the task: controller tracking, XR runtime, shell/UI, or build setup.
## Roles and ownership

- **Parent / integrator** is the only process that runs `adb`, `fastboot`, Kugel, or anything
  that touches the headset; it is also the only one that commits, pushes, or merges. It reviews
  every agent-produced file before committing.
- **Offline agents** (parallel coders/researchers) work only on files in the repo, build/stage
  offline, and report back. They must not run `adb`, `fastboot`, or Kugel, must not touch the
  headset, and must not commit. Give them explicit "offline only" instructions.
- One USB owner at a time. Do not run device commands in parallel with another process.

## Hard safety rules (never break)

1. **Never flash `boot_a`, `boot_b`, `super`, or any GSI/test/HZOS/diagnostic image to a
   permanent partition.** Boot tests use only **one-shot DSU** (`gsi_tool install` +
   `gsi_tool enable -s` on stock) + a temporary `fastboot boot <image>` loaded into RAM. Keep
   slot `a` active; never relock the bootloader.
2. **Never write RPMB/RPMI, `misc`, `/persist`, or modem partitions; never rename
   `/metadata/gsi/dsu`.** If a stuck recovery needs `misc` BCB cleanup, zero only `misc[0:832]`
   using the proven bcbfix RAM boot image; never flash `misc`.
3. **Authentic auth/attestation only.** No spoofing verified boot, forging certificates or
   properties, bypassing Meta/Google auth/DRM, or faking key attestation. Compatibility patches
   for running stock userspace on the GSI are fine; identity spoofing is not.
4. **Touch controller firmware guards are mandatory before CMSHeadset loads:**
   - `setprop persist.ovr.skipctrlfwupdate true` and verify it prints `true` (CMS reads it once
     when `libcmsservice-headset.so` loads).
   - Disable and force-stop the hosted v71 Settings before v2.10 `OVRRemoteService` exists:
     `pm disable-user --user 0 com.oculus.panelapp.settings`, then confirm it is listed under
     disabled packages and `pidof com.oculus.panelapp.settings` is empty. (v71 Settings Binder
     call 9/20 would collide with v2.10 `unpairDevice`/`checkForUpdate`.)
   - **Stop CMS immediately** (`hzxr.sh cms stop`) if logs show `Started firmware update pass`,
     `Updating controller firmware from`, or `Firmware update progress`. Do not retry.
   - Do not fake controllers (`InjectionService`, `connectVirtualController`, fixed controller
     lists), do not set `persist.ovr.tracking.freepair`, do not alter secure pairing/auth, and
     never commit controller IDs, serials or dumps.
   - Pair controllers under stock Horizon OS if pairing is needed.
5. **Display hygiene:** keep the screen awake only while actively viewing/testing XR. Wake with
   `input keyevent 224`; finish with `svc power stayon false; input keyevent 223` and verify
   `mWakefulness=Asleep`. Do not leave `svc power stayon true` behind.
6. **Never pipe `dumpsys tracking` or power dumps through an early-closing filter** (`head`,
   etc.); write to a file on device first, then read/filter the file. Keep controller dumps
   private and delete them after use.
7. **No proprietary redistribution:** never commit `fork.md`, `src/fork.md`, `artifacts/`, OTA
   zips, extracted APKs, Meta `.so`/binaries, GSI/boot images, controller dumps, or third-party
   reference archives. They are gitignored; keep them local and pin hashes in docs instead.
8. **PowerShell/adb quoting:** avoid double quotes inside single-quoted `adb shell '...'`
   commands (they get stripped and break remote pipes). For anything complex, write a small
   script, push it, and run it.

## Offline-first workflow

```powershell
# from the repository root
git status --short --branch
python -u -X utf8 hzos.py doctor       # tools + local reference inputs (offline)
python -u -X utf8 hzos.py validate     # syntax, tracked-file checks, unit tests (no device)
python -u -X utf8 xr\stage.py libs cms # rebuild staged runtime libs + CMS files (artifacts/)
python -u -X utf8 xr\stage.py tools    # rebuild hzos-xr-tools.jar + hzxr.sh + seeds
python -u -X utf8 xr\stage.py          # everything (libs, apks, tools, cms)
```

`artifacts/` is the ignored staging/output tree: `artifacts/xr/stage/` holds `system_ext/`,
`tools/`, `hzlibs/`, `cms/`, `apks/`. `hzos.py validate` checks Python/JSON syntax, rejects
tracked `fork.md` / forbidden binaries, and runs all test groups. Never commit `__pycache__`.

Device loop (parent only, once per change set): build/stage offline → re-push only what changed
(`tools/`, `hzlibs/`, `cms/` to `/data/local/tmp/hzxr/` on the GSI) → run the guarded test from
`fork.md` + `docs/CONTROLLER_TRACKING_PLAN.md` → collect evidence/logs → update the relevant doc,
`docs/WORKSTREAMS.md` (new dated round with exact evidence) and `README.md` status → `hzos.py
validate` → commit explicit paths → push.

If an offline agent is used, review its diff/summary before committing; do not commit files
while an agent is still editing them. Keep device-specific facts in local `fork.md`, not in
tracked docs (put only sanitized, reproducible facts in tracked docs).

## Current focus (update as work completes)

- Luminus Home and the procedural room are implemented in source but have not been built or seen on a headset. Keep the visuals original and bundle no third-party game artwork.
- The public snapshot contains no proprietary runtime blobs or device images. Users must provision matching components locally under ignored rtifacts/.

- Touch controller bring-up: `xr/java/VrPowerManagerService.java` (raw Binder
  `oculus.internal.power.IVrPowerManager/default`, raw state 1 awake / 3 asleep) and
  `xr/java/CmsHost.java` (firmware-property guard, then hosts CMSHeadset via bare
  `ActivityThread`), plus guarded `hzxr.sh power` / `hzxr.sh cms [stop]` commands. First
  end-to-end device run and proof of controller tracking (`Primary Remotes:`, IMU samples,
  `remotes 2`, no `no controllers connected`) are still pending/being verified — check
  `docs/WORKSTREAMS.md` latest rounds and `docs/CONTROLLER_TRACKING_PLAN.md` for the actual
  state before acting.
- After controllers: hand tracking, notifications/settings writes/home environment, Wi-Fi
  join/DHCP/DNS, permanent Bluetooth path, authentic auth/attestation and account flows.

## Git rules

- Work on your fork's own remote/branch. Never rewrite pushed history or force-push without
  explicit user permission.
- `git add` **explicit paths only**; never blind `git add -A` / `git add .` from the root.
  Confirm with `git status --short` and `git diff --cached --stat` that no `fork.md`,
  `artifacts/`, APK, `.so`, image or dump is staged.
- `fork.md` and `src/fork.md` are intentionally gitignored. Do not `git add -f` them.
- Run `python -u -X utf8 hzos.py validate` before every commit.
- Never print, paste or commit access tokens; let Git Credential Manager prompt if auth is
  needed. If push auth fails, stop and tell the user.
- For LuminusOS initial publication, use only the new LuminusOS remote. Do not attach the previous project repository as an upstream because its old history contains device identifiers. For a separate fork, follow [FORK_TEMPLATE.md](FORK_TEMPLATE.md).



## Where things live

| Path | Contents |
|---|---|
| `xr/` | `stage.py` (runtime staging), `java/` (host tools incl. power + CMS host), `flatxr/` (OpenXR client + XR window manager/shell), `runtime/`, `shim/`, `scripts/hzxr.sh`, `tests/` |
| `tracking/` | Read-only controller diagnostics (`controller_diag.sh`) and tracking seeds |
| `ui/` | HZOS Shell, v71 panel host, Anytime dock, navbar, porting/build helpers |
| `boot/`, `kernel/`, `device/`, `vendor/`, `boot/init/` | Boot image tooling/init shims, kernel config, device/vendor trees |
| `horizon/`, `identity/`, `apps/` | HorizonCompat/identity scaffolding, HZOS sample apps |
| `manifests/`, `image/`, `ota/`, `scripts/`, `src/` | Android tree manifests, GSI image surgery, OTA fetch/extract, legacy wrappers |
| `docs/` | Architecture, runbooks, evidence-backed status for each workstream |
| evidence/ | Sanitized project status notes; do not add headset captures before review |
| `artifacts/` | Ignored local outputs, staged runtime, extracted OTAs, images, logs |
