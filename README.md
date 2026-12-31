# HZOS Shell — LuminusOS home surface

`org.hzos.shell` remains the Android package name for compatibility. Its shell route now uses the original **Luminus Home** dashboard and bottom dock. The legacy v71 Library, Settings, Quick Settings, AnytimeUI dock, and skybox can still be hosted when compatible user-provided Quest components are available; they are no longer required to draw the Luminus home layout.

The home provides a greeting, featured app, recent launches, a paged installed-app grid, and navigation for Home/Apps/Settings. App labels and icons are read from the installed system. See [Luminus Home](../../docs/LUMINUS_HOME.md) for the data model and limits.

| Class | Role |
|---|---|
| `ShellActivity` | Shell surface routing, XR panel/dock layout, launch bridge, and optional legacy panel hosting |
| `LuminusHome` / `LuminusHomeView` | Home and Apps pages, available navigation, recent row, and app grid |
| `LuminusApps` | Installed launcher/VR apps, icons, package-change refresh, private shell launch history |
| `LuminusDockView` / `LuminusStyle` | Bottom dock, reusable controls, color and size tokens |
| `PanelSession`, `PanelWire`, `V71Panel` | Optional v71 panel host and compatibility routes |
| `PanelView`, `PanelKeyboard` | v71 panel pixels, pointer and text input |
| `DockGeometry` | Bottom placement and pointer mapping for the cropped XR dock layer |
| `EnvironmentView`, `UiSounds` | Optional user-supplied v71 skybox and sounds |

## Build on Windows

Requirements: JDK 17 or newer, Android SDK platform 35, and Android build-tools 34 or newer. The script uses `ANDROID_SDK_ROOT` / `ANDROID_HOME` when set, otherwise it checks the standard per-user Windows SDK location.

```powershell
python -u -X utf8 ui\hzos-shell\build.py
```

The debug APK and local debug keystore are written under the ignored `ui/hzos-shell/build/` directory. The script may stage an optional skybox and sounds from user-supplied v71 extraction under ignored `artifacts/`; Luminus Home's own layout and vector icons do not need those assets. A local debug APK is not a release build.

## AOSP/LineageOS integration

`Android.bp` defines the `HzosShell` `android_app` module (system_ext, platform certificate, minSdk 29). The Quest product files include it when the shell project is present in the Android tree. The default system HOME selection still needs to be confirmed in a source-built image.
