# Quest 2 v71 notifications and HZOS

**Scope and confidence.** Offline inspection of the Quest 2 v71 OTA build `51203760112800150`, the current-stock v2.10 manifest, and HZOS source. Package manifests and source references below are static evidence. Where the call path depends on DEX behavior not fully reconstructed, it is marked as an inference. This work did not use ADB, fastboot, or the headset, and did not copy APK members or blobs into the repository.

## Architecture map

| Stage | v71 component and evidence | What can be concluded |
| --- | --- | --- |
| Android producer | Any Android app can post an ordinary `Notification` through Android's notification service. Meta apps also have their own provider/API path. | Standard Android notifications and Oculus VR feed items are related inputs, but they are not the same UI/API. |
| Android notification service | Android 12 `system_server` / NotificationManagerService is the normal source of `StatusBarNotification` records, ranking and channel state. The v71 `NotificationProxy.apk` contains references to `NotificationListenerService`, `StatusBarNotification`, and `NotificationManager`. | This is the likely standard Android → Meta bridge. The OTA contains no source for Android's framework service; exact v71 registration calls were not reconstructed. |
| Meta listener/bridge | `system_ext/priv-app/NotificationProxy/NotificationProxy.apk`, package `com.oculus.notification_proxy`, is `android.uid.system`, `persistent=true`, and runs as `com.oculus.micservice_notificationproxy`. Its DEX has `OculusNotificationListenerService`, `NotificationProxyBinder`, `INotificationProxy`, “Notification posted/removed”, “Failed to register a notification listener”, and “Broadcasting a notification/dismiss event to VrApi”. | Static names and messages strongly indicate it receives Android listener callbacks and forwards them into Meta's VR notification path. It is privileged system plumbing, not an ordinary data-app dependency. |
| VR service and banner/toast rendering | `VrShell.apk` declares `com.oculus.vrshell.VrNotificationService`, protected by `com.oculus.vrshell.VrNotificationServicePermission`, with action `com.oculus.vrshell.notifications.aidl.V2PROVIDER`. It also declares the protected waypoint-metric service. DEX names include `VrNotificationListenerService`, `VrNotificationFeedManager`, `VrNotifBuilder`, `AbstractVrNotifBuilder`, `ToastsPanelApp`, and `NotificationTimedDismissalHelper`. | VrShell owns a distinct VR feed/toast presentation path. The separate classes and custom AIDL action are not a replacement for Android's NMS. Exact ordering and action parcel format still need a runtime or DEX-level follow-up. |
| Notification center and Anytime dock | `SystemUX.apk` declares `NotificationsPanelService` and `NotificationsStandalonePanelService`, both using `com.oculus.vrshell.SHELL_MAIN`. Its `ThirdPartyNotificationService` exposes action `com.oculus.systemux.notification.api`. DEX/resource strings include notification feed sections and actions such as `AUI_NOTIFICATIONS_DISMISS_ACTION`, `AUI_NOTIFICATIONS_CLEAR_ALL`, `AUI_NOTIFICATIONS_LAUNCH_CONTENT_ACTION`, `AUI_NOTIFICATIONS_ACCEPT_ACTION`, and `AUI_NOTIFICATIONS_MARK_ALL_READ_ACTION`. | The feed is a SystemUX panel app. The dock/badge and notification center can use notification data even though they render in separate surfaces. The custom ThirdParty service is an Oculus API; its full contract is not established here. |
| Input and action dispatch | VrShell declares `AUINotificationReceiver`, guarded by `com.oculus.vrshell.RECEIVE_NOTIFICATION_DESTINATIONS`, for `AUI_NOTIFICATION_CTA` and `AUI_NOTIFICATION_DESTINATION_LAUNCH`. NotificationProxy declares protected `com.oculus.vrapi.NOTIFICATION_LARGE_ACTION`, `com.oculus.vrapi.NOTIFICATION_DISMISS`, and `com.oculus.vrshell.intent.action.NOTIFICATION_WAKE`. | v71 routes some CTA, launch, dismissal and wake events through protected Meta actions. The names establish the endpoints; they do not reveal every payload or how Android action PendingIntents are invoked. |
| AOD/doze and timed display | VrShell DEX contains `onDozeModeChanged`, `always_on`, `doze_mode_enabled`, `oculus_notifications:vr_notif_skip_doze_mode`, `NotificationTimedDismissalHelper`, and panel-open/closed events. | Notification display is doze-aware and some toasts time out. No separate AOD notification APK or complete AOD policy was identified in the inspected UI packages. Do not equate the continuously hosted Anytime dock with an AOD implementation. |

The Android app path is therefore:

`Android app → NotificationManagerService → NotificationProxy listener → VrApi/VrShell VR notification service → toast/banner`. The notification center is a separate SystemUX panel path backed by notification data; the v71 symbols connect the two subsystems, but the exact record-to-feed conversion is not traced here. Protected dismiss/CTA/launch handlers complete the interaction path.

This is an evidence-backed architecture map, not a confirmed execution trace. A decompiler was unavailable. I used Android SDK aapt2, the extraction manifest, and Python ZIP/DEX string inspection. Claims about exact binder registration or payload conversion remain unverified.

### Relevant v71 packages

Source paths are under `artifacts/v71-ui/51203760112800150/files/`; hashes are also recorded in that build's `manifest.json`.

| Package | OTA APK | Size | SHA-256 |
| --- | --- | ---: | --- |
| `com.oculus.notification_proxy` | `system_ext/priv-app/NotificationProxy/NotificationProxy.apk` | 627,642 | `ba01e7bfce74ae46c9e96615119bdaa21aeeb92f4a926fd80f528a539db19097` |
| `com.oculus.systemux` | `system_ext/priv-app/SystemUX/SystemUX.apk` | 26,840,887 | `0ace71fd132366b140f006fd5a6d6839d8432be58283da5d945da93770ded7bf` |
| `com.oculus.vrshell` | `system_ext/priv-app/VrShell/VrShell.apk` | 88,075,774 | `4e100b9fb2d5ac01f1d770a9c40e913184de2751e43e32c9e66007ca73e7e569` |
| `com.oculus.vralertservice` | `system_ext/priv-app/VrAlertService/VrAlertService.apk` | 1,986,081 | `fb82e7ecb12b995d4c2df4fca59ed474183b52f873654dd9a9f2c052007f4092` |
| `com.meta.systemui` | `system_ext/priv-app/MetaSystemUI/MetaSystemUI.apk` | 2,655,491 | `c1cd0f773f2d9137547ef90726df0781ab140ba851067481ca3b16905816a19b` |

`VrAlertService` is a separate critical-alert app, not the Android notification listener. Its manifest receiver handles `com.oculus.intent.action.battery_overheat`, `external_temp_overheat_warning`, `fan_malfunction`, and remote thermal shutdown; it has dedicated thermal and shutdown activities plus `res/raw/sys_overheat_ring.wav`.

The standalone v71 system notification sounds are under `product/media/audio/notifications/` (11 files: `Ariel.ogg`, `Carme.ogg`, `Ceres.ogg`, `Elara.ogg`, `Europa.ogg`, `Iapetus.ogg`, `Io.ogg`, `Rhea.ogg`, `Salacia.ogg`, `Tethys.ogg`, `Titan.ogg`). See `docs/V71_SOUNDS.md` for HZOS sound staging and its playback limits. Sound files alone do not connect Android notification records to a VR surface.

## v71 OTA versus the v2.10 HZOS runtime

The current-stock v2.10 manifest also contains `com.oculus.notification_proxy`, `com.oculus.systemux`, `com.oculus.vralertservice`, and `com.meta.systemui`, but with different Android 14 APKs and hashes. They are not missing from that OTA. For example, v2.10 `NotificationProxy.apk` is 595,701 bytes (SHA-256 `403a83e1c5e9baf595295658c152056edcc9435515ce3970f71cf5fb9699222f`), and `SystemUX.apk` is 18,579,012 bytes (SHA-256 `53d6d58a2f0141c5e6fc1936c694152bb2ad1f78719cfe44e908ad65b2c50561`). The full v2.10 package/path inventory is `artifacts/v71-ui/52371960014100150/manifest.json`.

The active HZOS `hzxr` stage is narrower than that OTA inventory:

- `xr/stage.py` stages the v2.10 `VrDriver.apk`, matched runtime libraries, `settingsserver`, `vrfocusserver`, `vrdevicemanagerserver`, `runtimeipcbroker`, `mrsystemservice`, compatibility shims and the framework jars it names. `hzxr.sh start` swaps in those runtime daemons and launches the XR runtime.
- It does **not** stage v2.10 `NotificationProxy`, `VrAlertService`, `SystemUX`, or `MetaSystemUI`. `tracking/vros/elf_trace.py` is a static ELF tracing helper, not a notification service.
- The separate `image/oculus_services/stage_oculus_v71.py` work stages v71 Settings/Focus daemons, VrShell and their dependencies; it does not stage the notification bridge. The v71 runtime notes explain that VrShell still needs a compatible VR runtime to draw.

Thus v2.10 runtime services can provide XR, preferences, focus and device-service support for a hosted UI, but they do not by themselves deliver Android notifications. The v71 `SystemUX-v71-hosted.apk` currently used by HZOS is a locally built, debug-signed v71 panel package; it is not the v2.10 notification pipeline. A later privileged integration must choose and audit one Android 14-compatible bridge and permission set instead of assuming the v71 NotificationProxy can run as a regular APK.

## HZOS status

**Already present**

- HZOS Shell hosts the v71 Anytime dock using `PanelSession`, surfaces and the v71 Messenger/socket panel protocol. The dock has a notifications/badge view in SystemUX.
- `ui/hzos-anytime/patch_anytime_host.py` includes `com.oculus.panelapp.notifications.NotificationsPanelService` in its 14 guarded panel services. The hosted SystemUX builder puts the HZOS signature permission on these shared-handler services.
- The hosted SystemUX patch only skips optional NUX setup if `SpatialMediaManager` is missing, disables the privileged active-media-session listener, and protects the v71 panel services. It does not implement Android notification listening or supply a notification provider.
- The existing dock path connects to v71 `NotificationDataSetService`; `docs/V71_ANYTIME_BAR.md` notes its provider connection uses action `com.oculus.vrshell.notifications.aidl.V2PROVIDER` and can remain unready if the provider is absent.

**Missing or not established**

- `ui/hzos-shell/AndroidManifest.xml` has no `NotificationListenerService`, notification-access service declaration, or notification event model. `ShellActivity` and `V71Panel` have no notification panel enum/route; current route mapping covers Library, Settings and Quick Settings.
- No HZOS component receives ordinary Android `StatusBarNotification` records, maintains a live list, renders their channel/app details, or dispatches their actions.
- The notification panel is inside SystemUX, not a separately staged `NotificationPanelApp.apk`. Its data dependency on the Oculus notification provider is not satisfied by `hzxr`.
- `NotificationsStandalonePanelService` is declared by v71 SystemUX, but it is **not** in `patch_anytime_host.py:PANEL_SERVICES`. Do not bind it through the current shared verifier bypass without inspecting its caller/security path and adding an explicit matching host-permission guard.
- The HZOS build currently has no Meta `NotificationProxy` or complete Meta VR feed/provider chain. The GSI still has Android NMS, but HZOS Shell does not subscribe to it.

## Ordered implementation and test plan

### 1. Establish the Android notification path in HZOS Shell

Add a clean HZOS-owned `NotificationListenerService` to Shell (or a small HZOS service package). Declare the standard listener action and `android.permission.BIND_NOTIFICATION_LISTENER_SERVICE` on that service. Have the user enable it through Android's notification-access UI; do not silently toggle notification access or depend on Meta's system UID. On Android 14, separately grant the test producer its normal `POST_NOTIFICATIONS` runtime permission.

In the listener, load `getActiveNotifications()` after connection, then handle posted, removed and ranking changes. Keep a Shell-owned notification model keyed by Android notification key. Preserve channel/app identity and group/update semantics. Use the original `contentIntent` for open and each original notification action `PendingIntent` for buttons. Dismiss one item with `cancelNotification(key)` and update the list on NMS callbacks. Respect notification visibility/redaction and do not show private text on a locked or dozing display.

### 2. Render a dependable HZOS surface

Add a Shell-owned notifications overlay or feed first, with a bell/count entry in the existing dock. This keeps basic Android notifications independent of missing Oculus providers. Exercise it on the ordinary HZOS Shell surface before coupling it to the Meta panel.

For a v71-looking feed, the current hosted SystemUX build already protects `NotificationsPanelService`; add an explicit HZOS Shell panel entry that binds this component through the existing `PanelSession` protocol. Use a Shell-owned route such as `systemux://notifications` only as a new HZOS route; the exact stock Anytime notification navigation route was not established from the static DEX strings. Verify that the v71 feed actually receives data before treating it as the Android notification UI. Do not substitute `NotificationsStandalonePanelService` without extending and validating its permission guard.

### 3. Add a Meta provider only if the v71 feed needs it

If the authentic v71 notification feed is a requirement, trace the v71 and v2.10 `NotificationProxy` registration and `NotificationDataSetService` contract first. The OTA manifests show `NotificationProxy` as persistent/system-UID and it requests `STATUS_BAR_SERVICE`, `WRITE_SECURE_SETTINGS`, `SUBSTITUTE_NOTIFICATION_APP_NAME`, custom VR display permission, and its own signature|privileged `ACCESS_NOTIFICATIONS`. A debug-signed data APK cannot acquire that role by package placement alone.

For local image-level experiments, prefer inspecting the matching v2.10 package plus its actual v2.10 permission/privapp and framework registrations before modifying `xr/stage.py`. Keep notification bridge packaging separate from the `hzxr` daemon start/stop path unless an audited Android 14 dependency requires it. The current v71 VrShell provider is not a safe assumption while VrShell cannot start its compositor path.

### 4. Parent-run device checks

First verify listener access and the normal Android notification record:

```powershell
adb shell am start -a android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS
adb shell settings get secure enabled_notification_listeners
adb shell dumpsys notification
adb shell dumpsys activity services org.hzos.shell
```

Post one test notification from a small local test producer with a channel, a content intent and one action. Check that the listener receives it once, the HZOS count/list updates, opening launches the producer's destination, the action reaches its target, and dismissing from HZOS removes the NMS record. Update the same key, cancel it from the producer, exercise a grouped item and a blocked channel, and restart Shell to confirm active-notification resynchronization. Keep the producer's ordinary permission/user grant path intact.

The HZOS Shell route `systemux://notifications` now opens the HZOS-owned feed, not the v71 SystemUX panel. The
hosted v71 panel still needs a separate route and an audited data provider before it can be tested as an Android
notification UI. Test banner timing and display-awake/doze behavior separately; do not claim AOD support from the
static strings alone.

Useful status checks are `adb shell dumpsys notification`, `adb shell dumpsys activity services com.oculus.systemux`, and logcat around `HzosNotifications`, `HzosShell`, `SystemUX`, `NotificationProxy`, `VrShell`, and `AndroidRuntime`. Avoid `dumpsys notification --noredact` in shared logs because it can expose app notification text.

## Offline validation

Run these from `$env:LUMINUSOS_ROOT`; they inspect local artifacts only:

```powershell
python -u -X utf8 ui\v71-port\list_ui_assets.py artifacts\v71-ui\51203760112800150\manifest.json --packages

$aapt2 = "$env:LOCALAPPDATA\Android\Sdk\build-tools\36.0.0\aapt2.exe"
$sysux = "artifacts\v71-ui\51203760112800150\files\system_ext\priv-app\SystemUX\SystemUX.apk"
$proxy = "artifacts\v71-ui\51203760112800150\files\system_ext\priv-app\NotificationProxy\NotificationProxy.apk"
$vrshell = "artifacts\v71-ui\51203760112800150\files\system_ext\priv-app\VrShell\VrShell.apk"

& $aapt2 dump badging $proxy
& $aapt2 dump xmltree --file AndroidManifest.xml $proxy
& $aapt2 dump xmltree --file AndroidManifest.xml $sysux
& $aapt2 dump xmltree --file AndroidManifest.xml $vrshell
Get-FileHash $proxy,$sysux,$vrshell -Algorithm SHA256
rg -n "NotificationListenerService|BIND_NOTIFICATION_LISTENER_SERVICE|NotificationDataSetService|NotificationsPanelService|V71Panel" ui\hzos-shell ui\hzos-anytime ui\hzos-panel-host
```

For future hosted-SystemUX source changes, rebuild it and run the focused offline regression suite
`python -u -X utf8 -m unittest discover -s ui/hzos-anytime/tests -p "test_*.py" -v`. That suite covers the pinned DEX
patch sites. The HZOS-owned Android notification path and feed are implemented in `ui/hzos-shell`; see the handoff
section below.

## Implementation status and parent handoff

Steps 1 and 2 are implemented in `ui/hzos-shell`:

- `org.hzos.shell.HzosNotificationListenerService` is declared with the standard Android listener action,
  `BIND_NOTIFICATION_LISTENER_SERVICE`, and `exported=true`. Android binds it after the user enables HZOS Shell
  under **Settings → Notifications → Device & app notifications** (or from the feed's Android settings button).
  The APK does not enable listener access itself.
- On connection, the listener loads `getActiveNotifications()`, then handles posted, removed/reason and ranking
  updates. The Shell model is keyed by Android notification key and retains app/package, channel, group/update,
  safe title/text, content intent and action PendingIntents, plus ranking data. Private content is hidden while the
  device is locked or non-interactive; a supplied public version can remain visible. Secret content is always hidden.
- The HZOS feed opens from its bell/count control over the dock or through
  `org.hzos.shell.action.OPEN_ROUTE` with `systemux://notifications`. It is drawn in the regular Shell view tree, so
  the same overlay works on the flat display and the XR Shell VirtualDisplay. Taps and action buttons send original
  PendingIntents; dismiss calls `cancelNotification(key)` through the listener.

Parent device test after building and installing the Shell APK:

```powershell
adb shell am start -a android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS
adb shell settings get secure enabled_notification_listeners
```

Enable **HZOS Shell notifications** in Android's UI, return to Shell, and confirm the bell/count opens the feed.
Post records from a local test producer with its ordinary `POST_NOTIFICATIONS` grant, channel, content intent and an
action. Check create/update by key, groups, content open, action dispatch, Shell dismissal, producer cancellation and
active-notification resync after restarting Shell. Lock the device and verify private title/text/actions are hidden;
verify public-version content remains safe and secret notifications have no title/text/actions. For a flat-display
route check and logs:

```powershell
adb shell am start -n org.hzos.shell/.ShellActivity -a org.hzos.shell.action.OPEN_ROUTE --es route systemux://notifications
adb logcat -v time -s HzosShell HzosNotifications AndroidRuntime
```

For XR, start the usual HZOS XR Shell mode and open the feed with its bell/count control. Confirm the feed is drawn
inside the already-running `.XrShellActivity` VirtualDisplay and its controls receive gaze-pointer input.

The HZOS feed is independent of the hosted v71 SystemUX panel. The panel still needs an audited notification data
provider and a distinct route; its content is not claimed as implemented or verified here. Device behavior, the
notification-access grant, producer PendingIntents and XR rendering remain for the parent to verify.


