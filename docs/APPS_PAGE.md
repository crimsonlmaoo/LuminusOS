# v71 Library Applications page on HZOS

## Root cause

The hosted v71 Library loads its **Apps** tab from the OCMS Library content provider. The call path is
`LibraryAppsOrchestrator.fetch()` → `LibraryFetcher.fetchHorizonAppsAsync()` →
`LibraryApiUtil.getApplicationsBlocking(Context)`, which queries
`content://com.oculus.ocms.library/apps` and converts the cursor with `AppConverter`.

When that provider is absent, `LibraryApiUtil` logs the query failure and returns an empty list. The fetcher catches
the failure, and the orchestrator drops empty results instead of notifying the Apps data supplier. As a result,
`LibraryAppsDataSupplier.isOcmsInitialized` remains false, so the All view keeps its loading tile and **All (0)**.

Unknown Sources has a separate package scan in `UnknownSourcesUtil`: it checks `com.oculus.vrshell.SHELL_MAIN`
services, launcher activities and installed applications through Android's `PackageManager`. Before the fix, it
subtracts the OCMS app list from that scan.

## Hosted fallback

`ui/hzos-panel-host/build.py` now adds `classes3.dex` with `LocalLibraryProvider` and declares it in the hosted
Library manifest under OCMS's expected authority. The provider returns rows in the v71 `AppConverter` schema for
installed, non-system packages with a launcher activity or `SHELL_MAIN` service. It supplies the package name,
label, installed status, version, target SDK, APK size and Android resource icon URI. It also notifies the Apps
observer when packages are added, replaced or removed. Every row carries a stable 64-hex `entitlement_hash`
(SHA-256 of `hzos-local:<packageName>`): the v71 `com.oculus.library.model.App` constructor rejects an empty hash
with `IllegalArgumentException: null entitlement hash`, which on the headset made `LibraryApiUtil.getApplicationsBlocking`
return nothing and kept the page loading. The hash is only an opaque row identity; nothing verifies it.

The hosted DEX changes the OCMS dedupe call inside `UnknownSourcesUtil` to an empty list. That keeps the local
provider's entries from being mistaken for Meta entitlements; Unknown Sources continues to use its own
PackageManager scan and should keep listing sideloaded apps.

The v71 Library source remains pinned to SHA-256
`fbb855e9d6d7ac27babd977488de3fbe00991657aa29d2903f6e5b6bb8f4317a`. The build changes only
`AndroidManifest.xml`, `assets/params_default.txt`, and `classes2.dex`, and adds `classes3.dex`; the other source
entries are verified byte-identical. The APK and output hash are recorded in
`artifacts/hzos-panel-host/build-manifest.json`.
The current rebuilt APK SHA-256 is `45e3fbd2177fda07d2a86729924a111b8b243f3459cbda70594ecc221f7b2cc9` (after the
device-tested `entitlement_hash` fix below; the first build `f31d7ffb…` returned rows but `AppConverter` threw
`IllegalArgumentException: null entitlement hash` on every one of them, leaving the page on its spinner).

## Build and offline regression checks

```powershell
python -u -X utf8 ui\hzos-panel-host\build.py --target library
python -u -X utf8 -m unittest discover -s ui\hzos-panel-host\tests -p "test_*.py" -v
python -u -X utf8 hzos.py validate
```

The panel-host tests check the pinned DEX call rewrite, new provider manifest entry, and the provider class in
`classes3.dex`. They also check that the local Apps list path and the Unknown Sources PackageManager path stay
separate.

## Headset test steps

Run on the headset only after HZOS Shell is installed and `com.oculus.vrshell` is disabled, as in
[`V71_SHELL_HOST.md`](V71_SHELL_HOST.md). Do not install or enable an OCMS APK alongside this fallback provider.

```powershell
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\LibraryPanelApp-v71-hosted.apk
adb shell am force-stop com.oculus.panelapp.library
adb logcat -c
adb shell am start -n org.hzos.shell/.ShellActivity
adb logcat -s HzosPanel PanelAppClient LibraryAppsOrchestrator LibraryFetcher AndroidRuntime
```

Pass conditions:

1. Open the default **Apps** page. The spinner clears, **All** shows a count above zero, and the grid contains
   installed user apps that have launchable activities or a `SHELL_MAIN` service.
2. Tap a launcher app such as an installed HZOS test app. HZOS Shell receives the Library launch request and starts
   the app.
3. Open **Unknown Sources**. It still lists the sideloaded user apps and tapping one still launches it.
4. Install or remove a test app while Library is open, return to the Apps page, and confirm the count/list refreshes.

## Limits and risks

- The fallback supplies local installed-app metadata only. It does not supply account entitlements, store downloads,
  update state, Meta artwork, cloud backup state or store actions. Some v71 filters, app details or context menus
  can therefore be empty or unavailable.
- System packages are left to v71's built-in tiles and HZOS Shell's Android-app list. The fallback includes
  non-system launcher apps and non-system `SHELL_MAIN` packages; a service-only app may not have a standard
  Android launcher intent for HZOS Shell to start.
- The provider claims `com.oculus.ocms.library`. If a real OCMS provider is later installed, the authority can
  conflict at package install time. Remove this hosted fallback and its `UnknownSourcesUtil` rewrite when OCMS is
  restored.
- Headset rendering, image URI loading, launch routing, empty-app behavior and package-change refresh have not
  been tested here. The parent agent should record the headset result after running the steps above.

## Device verification (2026-12-30, parent, headset GSI, dark theme, HZOS Shell 0.4 + v71 dock)

- Installed the rebuilt `LibraryPanelApp-v71-hosted.apk`, `am force-stop com.oculus.panelapp.library`, started
  `org.hzos.shell/.ShellActivity` (night mode `yes`), waited for the Library panel to load.
- First run (`f31d7ffb…`): still spinner and **All (0)**. `dumpsys activity providers` showed
  `com.oculus.panelapp.library/.hosted.LocalLibraryProvider` registered under `com.oculus.ocms.library`, and logcat
  showed `LibraryApiUtil.getApplicationsBlocking` throwing `IllegalArgumentException: null entitlement hash` from
  `AppConverter.extractNextAppFromCursor`. Fix: non-empty `entitlement_hash` per row (see above), rebuilt.
- Second run (`45e3fbd2…`): the Applications page loads in both eyes: **All (19)**, no spinner, grid rows of
  installed apps (HZOS Windows, Phone, Notes, Music, Messaging, Gallery, Files, Contacts, Clock, Calendar,
  Calculator, plus settings/other installed entries). Text labels render; most tiles have no artwork and one shows
  the generic Calendar icon, because only Android resource icons are supplied. Screenshot:
  `evidence/hzos-apps-page.png`.
- Tapping the HZOS Calculator tile thumbnail (full-screen coordinates 1156,1000 on the 3664x1920 display) launched
  `org.hzos.apps.calculator/org.hzos.testapps.DemoActivity` through HZOS Shell (`topResumedActivity` changed to the
  calculator, the HZOS sample calculator rendered full screen). Screenshot:
  `evidence/hzos-apps-page-launched-calculator.png`.
- Not re-run in this round: tapping Unknown Sources entries (unchanged code path; verified earlier with Shell 0.3),
  live install/remove refresh while the panel is open, scrolling to the last row.
