# HZOS Settings app

## Decision

The Quest 2 v71 image contains Meta's Settings fork at
system_ext/priv-app/Settings/Settings.apk. It retains the AOSP package
com.android.settings and the standard
com.android.settings.homepage.SettingsHomepageActivity entry point. The manifest
includes Oculus permissions and a hand-tracking feature, so this is the v71/Meta
build, not the GSI's Settings APK.

The GSI already has its own system package named com.android.settings. Android cannot
install the debug-signed v71 copy alongside that package. The v71 APK also requests
android.uid.system and many privileged permissions, which a data app signed with the
HZOS debug key cannot receive. Renaming it for a parallel install would require
changing a wide set of package/component and permission references and still would
not grant platform permissions. Replacing the GSI's system Settings would require
image-level integration and the right privileged permission/signing setup.

**Runtime choice:** keep the GSI AOSP Settings app as the normal Android Settings
fallback. The existing Shell's **Settings** button opens the hosted v71
SettingsPanelApp through systemux://settings; its recovery card's **Android settings**
button dispatches Settings.ACTION_SETTINGS to the GSI Settings app. The v71 APK
built below is pinned, re-signed and useful for inspection/image integration, but
is not a sideload target for this GSI.

## Source and output

| Item | Value |
| --- | --- |
| v71 OTA | 51203760112800150 |
| Source path | artifacts/v71-ui/51203760112800150/files/system_ext/priv-app/Settings/Settings.apk |
| Source SHA-256 | 9225ddc4e0a65fa24ea0a22ae814e31dca3b556594dbd022a95b6f3e670614d2 |
| Package / version | com.android.settings / 12 (v71 image) |
| Built artifact | artifacts/hzos-settings/Settings-v71-resigned.apk |
| Output SHA-256 | 58562f3013739cdcef4334013c3f9e1b07063e861fe64edea4a840bc366dd322 |
| Signing key | ui/hzos-shell/build/debug.keystore, alias androiddebugkey |
| Entry verification | AndroidManifest.xml changed; all 2,430 other non-signature APK entries verified byte-identical |

The build refuses any source APK whose hash does not match the pinned v71 image. It
applies the shared v71 compatibility edits where they fit: native libraries are
marked optional if declared (this Settings APK has no uses-native-library
declarations), and com.oculus.os.platform is added as an optional shared library.
It removes android:sharedUserId="android.uid.system" and clears coreApp=true so the
copied manifest does not retain system-only package metadata. This addresses those
manifest constraints only; the package collision and privileged permission limits
remain.

The build zipaligns and signs with the HZOS Shell key, verifies the signature and
manifest with Android build tools, and compares each untouched source entry with
the output. The source APK's DEX, resources and assets remain unchanged.

## Build

From the repo root, with the local Android SDK and the Shell debug keystore:

~~~powershell
python -u -X utf8 ui\hzos-settings\build.py
~~~

The build is offline and does not call adb, fastboot or any device tool. It writes
the APK and build-manifest.json to ignored artifacts/hzos-settings/.

## Launcher and GSI compatibility findings

Static manifest inspection of the pinned source found:

- Package com.android.settings, matching the GSI system Settings package.
- Exported com.android.settings.homepage.SettingsHomepageActivity, with the
  android.settings.SETTINGS action. The launcher alias targets this activity and
  advertises MAIN / LAUNCHER.
- Root android:sharedUserId="android.uid.system" and coreApp=true in the original
  system APK.
- Privileged permissions including WRITE_SECURE_SETTINGS, DEVICE_POWER, REBOOT and
  NETWORK_SETTINGS, plus Oculus-specific declarations.

Removing the shared UID allows the artifact to pass that manifest constraint as a
data package, but does not make the APK launchable beside the installed GSI Settings.
Keeping the package name avoids an incomplete and misleading package-rename port.
No headset was accessed by this workstream.

For direct access to the GSI's AOSP Settings, use either the action already used by
HZOS Shell or the explicit home activity:

~~~powershell
adb shell am start -a android.settings.SETTINGS
adb shell am start -n com.android.settings/.homepage.SettingsHomepageActivity
~~~

## Parent integration and device test plan

Do not install Settings-v71-resigned.apk over or beside the GSI Settings package.
For the HZOS home surface, stage/install the existing hosted Settings panel build
and shell artifacts:

~~~powershell
adb install -r -d --no-incremental ui\hzos-shell\build\hzos-shell-debug.apk
adb install -r -d -g --no-incremental artifacts\hzos-panel-host\SettingsPanelApp-v71-hosted.apk
adb install -r -d -g --no-incremental artifacts\hzos-anytime\SystemUX-v71-hosted.apk
adb shell am start -n org.hzos.shell/.ShellActivity
~~~

Then test the two distinct Settings surfaces:

~~~powershell
adb shell am start -n org.hzos.shell/.ShellActivity -a org.hzos.shell.action.OPEN_ROUTE --es route systemux://settings
adb shell am start -a android.settings.SETTINGS
~~~

Expected results:

1. The Shell route shows the v71 Settings panel grid in both eye panes; the real
   panel service is supplied by SettingsPanelApp-v71-hosted.apk.
2. The Android Settings action opens the GSI's AOSP SettingsHomepageActivity as a
   normal Android activity.
3. The Navigator dock remains available while switching back to Shell. The existing
   v71 Shell host notes also cover the route and recovery-card path in
   docs/V71_SHELL_HOST.md.

For the AOSP path, a useful check is adb shell pm path com.android.settings
followed by the am start command above. Do not use the v71 standalone APK as a
substitute for SettingsPanelApp-v71-hosted.apk: they are different packages and
serve different surfaces.

## Risks and limits

- The v71 standalone APK has a package collision with GSI Settings and is not the
  installed runtime Settings for this GSI.
- The HZOS debug signature cannot grant the platform-only permissions the original
  system Settings expects. Wi-Fi, radio, reboot, lock and other privileged pages
  would need an image-level port with compatible platform signing/permission grants.
- The actual v71 Settings panel is separately hosted by HZOS Shell and retains the
  compatibility patches and known missing-service behavior documented in
  docs/V71_SHELL_HOST.md.
- Device validation remains the parent workstream's responsibility; no device tools
  were used here.

