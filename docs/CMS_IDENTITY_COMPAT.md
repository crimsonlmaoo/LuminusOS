# CMSHeadset host: package identity on the GSI

Offline analysis, 2026-12-31. No headset was used. Evidence tags: **[D]** seen in a saved device capture, **[V]** verified
in the GSI, CMS or kernel files, **[I]** inferred, **[?]** needs the device.

## Answer

`ConnectivityService` rejects CMS because no package named `com.oculus.os.cm` is installed. The uid is not the main
problem: uid 0 is already exempt from the ownership test, but the name it gives must still exist.

- **Running as uid 1000 alone does not fix it.** The same check fails, one step earlier.
- **Fix: give the context the op package name Android itself uses for our uid.** That is `root` for uid 0 (and `android`
  for uid 1000). `ContextImpl.createAppContext` has a third parameter for exactly this.
- The helper is `xr/java/CmsCompat.java`. It replaces one call in `CmsHost.createContext()`; see
  [the change](#the-change). The process stays uid 0, and the firmware guard and all controller code are untouched.

The same change clears a second, identical check that startup would hit next, in `WifiServiceImpl`.

## Failure chain

| Step | Where | Evidence |
| --- | --- | --- |
| 1 | `P2PGroupLeader.<init>` line 319 calls `registerConnectivityManagerNetworkCallbackForStaState()`, which calls `registerNetworkCallback` for a Wi-Fi transport at line 632 | [D][V] |
| 2 | `ConnectivityManager` sends `mContext.getOpPackageName()`, here `com.oculus.os.cm` | [D] |
| 3 | `ConnectivityService.listenForNetwork` (7777) → `ensureSufficientPermissionsForRequest` (7355) → `AppOpsManager.checkPackage(callingUid, callingPackageName)` | [D][V] |
| 4 | `AppOpsManager.checkPackage` (8694) calls `IAppOpsService.checkPackage`; any non-zero result throws `"Package " + name + " does not belong to " + uid` (8695) | [D][V] |

Why `mOpPackageName` is `com.oculus.os.cm`: the two-argument `createAppContext` passes null as the op package, so the
`ContextImpl` constructor falls back to `LoadedApk.mPackageName` (lines 3440, 3449 and 3453) [V].

`WifiP2pManager.initialize` got through earlier only because `WifiP2pServiceImpl.getMessenger` skips `checkPackage` when
`WifiPermissionsUtil.isSystem()` cannot find the package (lines 937 and 938) [V].

## What this GSI checks

From `services.gsi.jar` (SHA-256 `a89d9750...`), `AppOpsService` [V]:

```text
checkPackage(uid, name)                                  line
  verifyAndGetBypass(uid, name, null, -1, null, true, true)    2529   a SecurityException here returns 2 (MODE_ERRORED)
  if (resolveNonAppUid(name) == uid) return 0                  2532
  if (isPackageExisted(name)
      && !filterAppAccessUnlocked(name, userId(uid))) return 0 2533-2534
  return 2

verifyAndGetBypass(uid, name, ...)
  if (uid == 0) return <ok>                                    3906   root: ownership is not checked
  owner = "com.android.shell" ? 2000 : resolveNonAppUid(name)  3949-3954
  if (owner == -1) owner = appId of the installed package, or -1    3984-3988
  if (owner != uid) throw SecurityException                    3966, 4020

resolveNonAppUid(name)                                         6212
  root=0  shell,dumpstate=2000  media=1013  audioserver=1041  cameraserver=1047  otherwise -1
```

Results for the cases that matter:

| Caller uid | Op package | Result | Reason |
| --- | --- | --- | --- |
| 0 | `com.oculus.os.cm` | **refused** [D] | Not a special name, and not installed |
| 0 | `root` | allowed | Special name for uid 0 |
| 0 | any installed package | allowed | Root skips the ownership test. Do not use this; see option B |
| 1000 | `com.oculus.os.cm` | **refused** | Not installed, so owner is -1, not 1000 |
| 1000 | `android` | allowed | `framework-res` declares `package="android"`, `sharedUserId="android.uid.system"` |

So: uid 0 is exempt from ownership but not from existence. Uid 1000 has no exemption and needs a package that
PackageManager has registered to 1000.

Android already defines the right names. `AppOpsManager.resolvePackageName(int uid, String name)` (7697-7710) returns
`root` for uid 0 whatever name is passed, and `android` for uid 1000 when the name is null [V].

The unknown name also has a silent effect. `AppOpsService.isIncomingPackageValid` (3745-3758) returns false for a package
that does not exist, and an app-op check then just returns the default mode of that op (2427) [V].

## What else in CMS depends on identity

`P2pWifi`, `HeadsetWifiRpc` and the Wi-Fi classes serve self-tracked controllers. Quest 2 Touch uses the SyncBoss radio
([CONTROLLER_TRACKING_PLAN.md](CONTROLLER_TRACKING_PLAN.md)), so a Wi-Fi feature that is degraded, but does not throw, is
acceptable for this bring-up.

### Checked during startup

| Step | Depends on | Result after the fix |
| --- | --- | --- |
| `P2PGroupLeader` 319, network callback | op package | Passes. The callback asks for location info, and `LocationPermissionChecker` (156-161) repeats `checkPackage`, then accepts `NETWORK_SETTINGS`, which root has [V] |
| `P2PGroupLeader` 320-321, `ControllerManagementService` 173, `PreShutdownTaskReceiver` 104: `registerReceiver` | attached `IApplicationThread` | **Does not throw.** `registerReceiverWithFeature` (13884-13887) logs `registerReceiverWithFeature: no app for ...` and returns null. The broadcasts never arrive [V] |
| `ControllerManagementService` 158, `NotificationProxyConnector` | nothing at construction | Binding happens later and catches `SecurityException` [V] |
| `ControllerManagementService` 160, `nativeInit(filesDir)` | writable data directory | Unchanged from today; untested on the device [?] |
| `ControllerManagementService` 169, `registerActiveCountryCodeChangedCallback` | op package | **Would have been the next failure**: `WifiServiceImpl` (4604-4608) calls `checkPackage`, then requires location permission. Passes with `root` [V] |
| `addService` for `cms_hmd_rpc` and `cm_wifi` | uid, SELinux domain | uid 0 in `su` is expected to be accepted [I] |

### Checked later

| Item | Finding |
| --- | --- |
| `getPackageName()` | `P2pWifi.getResourceIdentifier` uses it for resource lookup, so it **must stay** `com.oculus.os.cm`. The fix does not change it [V] |
| `PackageManager` queries | No Java class in `com/oculus/os/cm` calls `getPackageManager()` or `getPackageInfo()`. The only caller is `MessageQueueDoctorInitializer`, used by the provider, which the host does not start [V] |
| `getCallingUid` | Used only in error text. `checkCallingPermission` in `ControllerManagementService`, `HeadsetRpc` and `HeadsetWifiTestRole` checks the **client** for `android.permission.DUMP`, and skips calls from its own pid [V] |
| `libremoteservice.so` | Checks clients of `OVRRemoteService` for `horizonos.permission.READ_CONTROLLER_STATUS`, `MODIFY_CONTROLLER_STATUS` and `DUMP`. It is not a check on CMS itself [V] strings, [I] use |
| `PAIRED_CONTROLLERS_CHANGED` and thermal broadcasts | `broadcastIntentWithFeature` (15419-15432) accepts an unknown caller and uses the Binder uid, so sending works for uid 0. A "non-protected broadcast" log line is possible [V]/[I] |
| `DeviceConfig` | Needs `SettingsProvider`. `getContentProvider` first checks the op package (139-141), then throws `Unable to find app for caller` (181) because the process is not attached. `GkCacheStorage.get` catches it and uses the default. `GkCacheStorage.isGkAvailable` and `PermissivePairingUtils.isEmployeeGK` do not catch it, but are reached only from gatekeeper sync and secure pairing, not from startup [V] |
| `bindService` | Always throws `Unable to find app for caller ... when binding service` (`ActiveServices` 3583). Affects the notification proxy and bug report service only [V] |
| Provider `com.oculus.os.cm.provider.messagequeue.doctor` | Not started by the host, not exported, message-queue diagnostics only [V] |
| Shared user | Only matters to PackageManager. No Java class in `com/oculus/os/cm` reads its own uid [V] |

`PreShutdownTaskReceiver` also handles `CONTROLLER_UPDATE_BEFORE_SHUTDOWN`, which can start a controller update. That
broadcast cannot reach an unattached process. This is a side effect, **not** a replacement for the firmware guard.

## Can the APK be installed?

**As shipped, no.** [V]

| | Signer certificate SHA-256 |
| --- | --- |
| `CMSHeadset.apk` (v3 only, no rotation lineage), `CN=AOSP_Platform_Pub, O=Oculus` | `55ba763637d4af13f7a0434a4111bc78fc5653e67e4a15769f48cb361536d557` |
| GSI `framework-res.apk`, AOSP test platform key | `c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8` |

The manifest asks for `sharedUserId="android.uid.system"`. `PackageManagerServiceUtils.verifySignatures` calls
`canJoinSharedUserId` (632). With unrelated certificates it throws error -8 (shared user incompatible),
`Package ... has no signatures that match those in shared user android.uid.system; ignoring!` (652). Being placed in
`/system_ext/priv-app` does not change that comparison.

This GSI also carries a TrebleDroid patch: `doesSignatureMatchPHH` skips the signature checks for APKs signed with one
built-in key (575). Meta's certificate is not that key. Do not use this path; it is a signature-check bypass.

Only a copy **re-signed with the GSI platform key** could join the shared user. That is a modified package from our own
OS build, as is already done for `VrDriver-hzos.apk`.

## Options

### A. Run as uid 1000

Stock runs CMS as uid 1000, so this is closest to stock and drops privilege. It is honest, but on its own it does **not**
fix this failure; it still needs option B with `android`.

Keep it as the fallback if a HAL or `trackingservice` turns out to reject uid 0 [?]. If it is needed:

- Drop the uid **before** the real process starts, not inside `CmsHost`. By the time `main()` runs, ART and Binder
  threads exist, and bionic's `setuid` changes only the calling thread [I]. The process would be left with mixed uids.
- On our 4.19.325 kernel source, Binder reports the current uid of the main thread (`binder.c` 3306 and 5506) but passes
  SELinux the credentials from when Binder was opened (5508). An in-process change would therefore look right to Java
  services while other threads still act as root on files [V] source; the exact tree match to the running build is not confirmed.
- No `su` or `setpriv` file is in the GSI image [V]. A small root step can call `Os.setgid(1000)`, `Os.setuid(1000)`,
  then `Os.execve("/system/bin/app_process", ...)` as the first thing in `main()`, before loading anything. This order
  matters: after `setuid` the process can no longer change its gid. `Os` has no `setgroups`, so adb's extra groups remain.
- `cms-data` and its existing contents must be owned by 1000, and the APK, jars and `hzlibs` readable by it. The process
  loses root's capabilities, so device nodes and services need a fresh check.

### B. Set the op package to the platform's name for our uid (recommended)

`root` for uid 0. This is truthful: the process really is a root process, and `root` is how Android records one. It
grants nothing new, because uid 0 already passes the permission checks. No system file or service changes.

It becomes spoofing if the name belongs to somebody else. At uid 0, `checkPackage` accepts **any** installed package, so
`android`, `com.android.settings` or a Meta app would also "work" while blaming another app for our calls. `CmsCompat`
takes no name as input for that reason. It asks `resolvePackageName` and stops if the uid has no platform name.

### C. Install or register a package

- *Re-signed CMS package:* acceptable later as a proper system app (option B in the tracking plan). It would also bring
  a real process record, so receivers, providers and service binding would work. It is not minimal, and it is riskier
  now: once installed, Android can start CMS by itself, **outside the `CmsHost` firmware guard**. Any such package needs its
  own guard first.
- *Empty stub that claims `com.oculus.os.cm`:* avoid. It tells every app that Meta's package is present when it is not,
  only to satisfy a check that option B satisfies truthfully.

### D. Patch the service or the call

- *Weakening `ConnectivityService` or `AppOpsService`:* reject. It removes a caller check for every app, needs a modified
  `system_server` or APEX, and would have to be repeated in `WifiServiceImpl`.
- *Replacing the `IConnectivityManager` proxy inside our process:* no better than B, more fragile, and per service.
- *Skipping `P2PGroupLeader` or catching its exception:* reject. It leaves `ControllerManagementService` half built.

| Option | Fixes this failure | Honest | Verdict |
| --- | --- | --- | --- |
| A, uid 1000 only | No | Yes | Fallback, only together with B |
| **B, platform name for own uid** | **Yes** | **Yes** | **Do this** |
| B with another app's name | Yes | No | Forbidden |
| C, re-signed real package | Yes | Yes, as our build | Later, with its own guard |
| C, stub package | Yes | No | Avoid |
| D, patch the services | Yes | No, disables a check | Reject |

None of these touch controller data, pairing, certificates or attestation. Those rules stay as they are in `AGENTS.md`.

## The change

`xr/stage.py tools` compiles every `xr/java/*.java`, so `CmsCompat.java` needs no build change. `CmsHost.java` calls it:

```diff
     private static Context createContext(Object thread, Object loadedApk) throws Exception {
-        Method create = method(Class.forName("android.app.ContextImpl"), "createAppContext", thread.getClass(),
-                loadedApk.getClass());
-        Context context = (Context) invoke(create, null, thread, loadedApk);
+        Context context = CmsCompat.createAppContext(thread, loadedApk);
```

and in `run()`, so that the log shows it:

```diff
-        log("context ready: package " + context.getPackageName() + ", bool/config_P2pEventsToTelemetry = 0x"
+        log("context ready: package " + context.getPackageName() + ", op package " + context.getOpPackageName()
+                + ", bool/config_P2pEventsToTelemetry = 0x"
```

Order to keep: `requireGuard()` → `preloadRuntimeLibraries()` → `Looper.prepareMainLooper()` → ActivityThread → LoadedApk →
**`CmsCompat.createAppContext()`** → load `HeadsetApplication` → `attach()` → `onCreate()`. The name must be set when the
context is created: it is copied into the `AttributionSource` (3455, 3463) and into derived contexts such as
`createDeviceProtectedStorageContext()` (3429), and each manager CMS creates reads it from its context.

`CmsCompat` asks `AppOpsService` the same question first. If the answer is no, the host exits before any CMS class loads.

### Device check

Rebuild with `python -u -X utf8 xr\stage.py tools`, push `tools/`, then use the normal guarded `hzxr.sh power` and
`hzxr.sh cms` sequence.

| Look for | Meaning |
| --- | --- |
| `context ready: package com.oculus.os.cm, op package root` | The fix is active |
| No `does not belong to 0` | This failure is gone |
| `registerReceiverWithFeature: no app for ...` | Expected and harmless here |
| `P2PGroupLeader() - OK` | The constructor finished (debug log level) |
| `HeadsetApplication.onCreate() returned` | Startup finished; then check `service check OVRRemoteService`, `cm_wifi`, `cms_hmd_rpc` |
| `AppOpsService refuses root for uid 0` | This analysis is wrong for the running build. Stop and capture `dumpsys appops` to a file |
| Any `Started firmware update pass`, `Updating controller firmware from`, `Firmware update progress` | Run `hzxr.sh cms stop` at once and do not retry |

## Limits after the fix

- CMS gets no broadcasts: Wi-Fi state changes, P2P changes and pre-shutdown tasks. It reads the Wi-Fi state once at startup.
- `DeviceConfig` reads fail and fall back to defaults where CMS catches the error. Secure pairing of a new controller
  can reach the uncaught `isEmployeeGK` path. Pair under stock, as the tracking plan already says, and do not set that flag.
- Whether `nativeInit`, the sensors HAL and `IControllerTrackingService` accept a uid 0 client is still unknown [?]. If
  one refuses, that is the reason to add option A.

## How this was checked

- `services.gsi.jar`, `gsi-framework.jar` and the CMS `classes.dex` were dumped with `dexdump -d` from build-tools 36.0.0.
  The saved `svc_dex` files have the same hashes as the ones in `services.gsi.jar`.
- `service-connectivity.jar`, `service-wifi.jar`, `framework-wifi.jar` and `core-libart.jar` were read from
  `artifacts/gsi/hzos-gsi-test2.img`.
- Line numbers are from the dex debug tables. The `ConnectivityService`, `AppOpsManager` and CMS numbers match the
  attempt 3 stack trace, which confirms the device runs the same code.
- Certificates were read with `apksigner verify --print-certs` and `apksigner lineage`.
