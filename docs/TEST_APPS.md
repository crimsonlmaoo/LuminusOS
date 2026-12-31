# HZOS sample apps

These ten small, clean-room Android apps are ordinary user-installable examples for checking HZOS app discovery and launch. Each APK has a dark HZOS-style screen, a bright rounded-square launcher icon, one exported `MAIN`/`LAUNCHER` activity, min SDK 29, target SDK 34, and no declared permissions.

| Label | Package | What it does |
| --- | --- | --- |
| HZOS Calendar | `org.hzos.apps.calendar` | Current month grid and a sample day card |
| HZOS Clock | `org.hzos.apps.clock` | Live local time, date, and time zone |
| HZOS Contacts | `org.hzos.apps.contacts` | Searchable sample contacts |
| HZOS Messaging | `org.hzos.apps.messaging` | Sample conversations with a local demo composer |
| HZOS Phone | `org.hzos.apps.phone` | Interactive keypad; call button is a no-op demo |
| HZOS Notes | `org.hzos.apps.notes` | Sample note cards and in-screen note entry |
| HZOS Files | `org.hzos.apps.files` | Sample file and folder list, without storage access |
| HZOS Gallery | `org.hzos.apps.gallery` | Four simple color-study tiles |
| HZOS Music | `org.hzos.apps.music` | Mock player controls and progress |
| HZOS Calculator | `org.hzos.apps.calculator` | Basic arithmetic keypad |

## Build and install

Build from the HZOS repo root with the locally installed Android SDK:

```powershell
py ui/hzos-testapps/build.py
```

The build uses `<LOCAL_USER_PROFILE>\AppData\Local\Android\Sdk`, `javac`, `d8`, `aapt2`, `zipalign`, and `apksigner`. It signs with `ui/hzos-shell/build/debug.keystore` (alias `androiddebugkey`, password `android`), generating that keystore with `keytool` if it is missing. It has no Gradle or network step. APKs and their SHA-256 manifest are written to ignored `artifacts/hzos-testapps/`.

To install every APK later, run the one-line helper explicitly:

```powershell
powershell -ExecutionPolicy Bypass -File ui/hzos-testapps/install.ps1
```

The helper runs `adb install -r -d --no-incremental` once per APK. The build itself never invokes adb, fastboot, or any device tool.

## v71 Library behavior

After the APKs are installed as user apps, their labels and icons should appear in the v71 Library's **Unknown Sources** tab. They are not system apps, do not declare privileged permissions, and each contains a launcher intent.

Read-only source check: `PanelSession` forwards the panel's `launch ` command to `ShellActivity`, which reads `componentName` from the Library request and starts a normal explicit activity. If the request supplies only a package, Shell falls back to that package's launcher intent. The samples therefore use an exported launcher activity and the standard component name `org.hzos.apps.<app>/org.hzos.testapps.DemoActivity`; no app-side panel service or extra intent handler is needed. A real headset launch still needs verification by the parent.

## Known limits

- The apps use sample data and do not read contacts, messages, media, or files from the headset.
- Messaging, phone, and music controls are visual/local demos; they do not send messages, place calls, or play audio.
- These activities are standard Android windows. Their layout does not lock orientation and has not been checked on a dual-eye headset display.
- Offline checks cover APK metadata, launcher icons, signing, and zip alignment. Install and v71 Library launch behavior remain device checks.

## Device verification (2026-12-30, headset, one-shot DSU)

All ten APKs installed (`adb install -r -d --no-incremental`: Success x10; all `org.hzos.apps.*` packages
present). In the real v71 Library hosted by HZOS Shell 0.3 (night mode, guardian off, VrShell disabled),
the Unknown Sources sidebar icon lists HZOS Calculator, HZOS Calendar, HZOS Clock, HZOS Contacts, HZOS Files,
HZOS Gallery, HZOS Messaging, HZOS Music (Phone and Notes below the scroll) in both eyes. Evidence:
evidence/hzos-shell-0.3-unknown-testapps.png.

Tapping "HZOS Calculator" logged `LIBRARY > launch {"componentName":"org.hzos.apps.calculator/org.hzos.testapps.DemoActivity"}`
and ActivityTaskManager started it from uid 10141; `org.hzos.apps.calculator` rendered its dark Calculator
screen (title, display, keypad) full-panel. Evidence: evidence/hzos-testapp-calculator.png. As ordinary
Android activities the test apps draw one wide layout across the 3664x1920 panel rather than one pane per eye.
