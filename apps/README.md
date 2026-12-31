# HZOS Apps Workstream (parent-owned)

Goal: take the apps already present on the user's current Quest 2 build
(`52371960014100150` / v2.10.0, Android 14) and prepare them for local HZOS integration.

This directory is **offline-only** and **local-only**:

- `collect_apps.py` scans an already-extracted stock build root (for example the current-build
  OTA extracted with `ota/extract_ota.py`, or a root snapshot pulled from the headset earlier)
  and produces a JSON manifest (package names, paths, ABIs, hashes, Horizon/privileged flags).
- Pass `--stage` to copy selected APKs into `artifacts/apps/current-headset/staged/` (ignored by
  git). **Never commit or redistribute the staged APKs** — they are Meta/Oculus proprietary
  software and are only staged for the user's own device.
- The tool never invokes adb/fastboot/USB and never downloads anything.

## Usage (once an extracted stock root exists)

```powershell
# Analyse only (no copy); default manifest goes to ignored artifacts/apps/
python -u -X utf8 apps\collect_apps.py --root artifacts\ota\extracted\current-stock

# Horizon/Meta apps only, staged into ignored artifacts for local experiments
python -u -X utf8 apps\collect_apps.py --root artifacts\ota\extracted\current-stock `
    --horizon-only --stage

# Optionally enrich package names from the OTA inventory JSON
python -u -X utf8 apps\collect_apps.py --root artifacts\ota\extracted\current-stock `
    --inventory artifacts\ota\inventory\current-stock.json --stage
```

Typical extracted-root layout (partition subdirectories):

```
current-stock/
  system/      app/ priv-app/ ...
  system_ext/  app/ priv-app/ ...
  product/     app/ priv-app/ ...
  odm/         ...
```

## Integration phases

1. **P2 (offline):** stage and classify apps from the current-build OTA; identify which are
   launchable on AOSP/HZOS, which need HorizonCompat/stock framework libraries, and which are
   replaced by HZOS Shell/native apps.
2. **P3+ (device, after approval):** install/verify staged apps in the DSU HZOS image, fix
   signature/permission requirements in the device tree product makefile, and record which
   apps require Google Play services / Meta account services.
3. Any app that is user-installed (not in the OTA) must be pulled from `/data/app` separately
   with the user's approval; this base-phase tooling only scans local directories.

## Tests

`python -u -X utf8 -m unittest discover -s apps\tests -p "test_*.py" -v`
