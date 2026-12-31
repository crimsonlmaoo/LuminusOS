# Quest-UI reference archive (user-provided, v71 Horizon OS remake)

On 2026-12-30 the user supplied `Quest-ui.rar` from their Windows Downloads folder and asked for it to be
moved into the workspace, removed from Downloads, and used as a reference. This page records what it is and
how HZOS uses it.

## Where it lives

- Moved archive (ignored, not committed): `artifacts/quest-ui-ref/quest-ui.rar` (~2.6 GiB, RAR5, no password).
  It was moved out of `%USERPROFILE%\Downloads` (no copy left there).
- Extracted working copy (outside the repo, temp): `<LOCAL_USER_PROFILE>\AppData\Local\Temp\opencode\quest-ui-ref\quest-ui\`
  (extract with `"C:\Program Files\WinRAR\UnRAR.exe" x -o+ artifacts\quest-ui-ref\quest-ui.rar <dest>`).
- Small reference subset copied next to the archive (ignored): `artifacts/quest-ui-ref/remake/` — `web/`
  (self-contained `index.html`, icons, sounds, fonts), `tools/` (`build.py`, `src.html`, `axml.py`, `scene.py`,
  `refs.py`, `theme.py`, `who.py`, `arm.py`), `build.bak.py`, `src.bak.html` (~9.4 MiB).

All of it stays under ignored `artifacts/`: it is third-party material and proprietary firmware content, so it is
not tracked and must not be committed.

## What the archive contains

| Path | Contents |
|---|---|
| `web/index.html` | Single-file (8.35 MB) clean-room **web remake of Horizon OS v71**: boot animation, 3D-staged world (skybox, windows up to 3 hinged at 30°, dock 0.32 m below the eyes at 0.7 m tilted 25°), the bottom Navigator/dock, Settings pages, quick settings, QAM, etc. Open it in any desktop browser to see the intended v71 behaviour. |
| `tools/src.html`, `tools/build.py` | Source of the remake (HTML/CSS/JS + build script). `build.py` pulls strings, colours, icons, fonts, sounds, skyboxes and the boot logo out of the firmware APKs/images and fails if any is missing. `axml.py`, `scene.py`, `refs.py`, `theme.py`, `who.py` help. |
| `web/icons` (552), `web/snd` (36), `web/fonts` (6) | Extracted v71 OCUI icons, shell sounds and fonts used by the remake. |
| `apk/` | 14 firmware APKs: `VrShell`, `LibraryPanelApp`, `SettingsPanelApp`, `SystemUX`, `Settings`, `ShellEnv`, `VrDriver`, `Metacam`, `Store`, `SocialPlatform`, `ExploreApp`, `MetaSystemUI`, `SystemResource`, `EnvironmentNuxD`. Versions are v71 build `393100083500610` (patch+1: `71.0.0.586/589/579` etc.) — see version note below. |
| `img/` | `product.img`, `system.img`, `system_ext.img` for that build. |
| `ota/q3s_393100083500610.zip` | Source OTA (Quest 3S build `393100083500610`). |
| `res/*.txt`, `tmp/dex/**` | Resource/dex dumps used by the remake author (`Settings.txt` 41 MB, `SettingsPanelApp.txt`, `SystemUX.txt`, `VrShell.txt`, `LibraryPanelApp.txt`, …). |
| `tmp/env`, `tmp/nux`, `tmp/clay`, `tmp/boot`, `tmp/vrs` | Extracted v71 environment/Clay assets (skybox, `meta_gradient_anim`, `meta_grid`, OBB), NUX scene, boot animation pieces, VRS JSON. |
| `tmp/build.bak.py`, `tmp/edit.py`, `tmp/*.txt` | Earlier build/source iterations and layout notes. |

## Version note (important for HZOS provenance)

HZOS device files stay pinned to **our** v71 OTA `51203760112800150` (LibraryPanelApp `71.0.0.588.685`,
SystemUX `71.0.0.578.522`, SettingsPanelApp `9.0.0.627.532`, VrShell `71.0.0.585.529`). The archive is the same
v71 UI generation but from build `393100083500610` with one patch step more (e.g. LibraryPanelApp
`71.0.0.589.685`, SystemUX `71.0.0.579.522`). The archive's APKs/images are **reference only**; do not swap them
into the device staging without a new provenance check. The remake's own title is "Horizon OS v71".

## How HZOS uses it

1. **Navigator dock reference.** `tools/src.html` gives the dock composition and dp metrics, cited to the v71
   `anytime_bar_system_status` / `anytime_bar_view_app_tile` resources: 64 px bar, avatar `.pf` 48×48 (img 40,
   radius 40, margin 8, selected inset ring 2 px `ocRunningAppIndicator`), status capsule `.qs` 134×40 (radius 20,
   `ocSecondaryButtonBackground`, 16 px icons, 28 px battery), square buttons `.sb` 40×40 (radius 20, margin 6,
   20 px icons, last 24 px), spacer 72 px, divider 2×30 radius 2 at 25% opacity, selection `ocPressedOverlay`.
   This matches the user's reference screenshot of the original Navigator. It is the layout/colour yardstick for
   `ui/hzos-anytime` (AnytimeUI dock hosting) and any HZOS Shell dock integration.
2. **Full v71 UI behaviour reference.** Open `web/index.html` in a browser to check what the v71 Settings pages,
   quick settings, Library, dock and boot flow look like, including text pulled from firmware strings.
3. **Icons/sounds/fonts.** `web/icons`, `web/snd`, `web/fonts` are convenient pre-extracted v71 assets if a
   specific icon is needed for layout verification (our own pinned extraction remains the source for device
   builds).
4. **Possible interim UI.** Because `web/index.html` is fully self-contained it can also be shown inside an
   Android WebView as a faithful v71-styled surface if a native panel is unavailable — only as a fallback; native
   v71 panels remain the goal.

## Caveats

- Third-party clean-room remake, not a Meta release; licensing is unknown, so it is never committed or
  redistributed and is used only as an offline reference.
- Its `tools/build.py` expects the author's extracted `tmp/`/`apk/` layout; running it on another machine may
  need path fixes. The prebuilt `web/index.html` needs nothing.
- The archive's firmware dumps are from build `393100083500610` (see version note); do not treat them as
  byte-identical to our OTA.
