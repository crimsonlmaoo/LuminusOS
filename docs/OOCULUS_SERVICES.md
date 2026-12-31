# Oculus Binder services for v71 VrShell

## Summary

The two names currently retried by VrShell are published by separate native daemons:

| ServiceManager name | Publisher | Binder interface | v71 init behavior |
|---|---|---|---|
| `PreferencesService` | `/system_ext/bin/settingsserver` | `vros.preferences.IPreferencesService` | Started explicitly at `post-fs-data` by `preferencesserver.rc`; the init service itself is named `settingsserver`. |
| `vrfocus` | `/system/bin/vrfocusserver` | `oculus.internal.IVrFocusService` | Started with init class `late_start`. |

These are native Binder services, not HIDL services. Neither appears in the v71 VINTF manifests. Their names are resolved by `servicemanager` using `/system_ext/etc/selinux/system_ext_service_contexts`.

`oculuspreferences` is a separate 114,280-byte executable that links the preferences client stubs. No v71 init rc starts it, so it is not the daemon VrShell is waiting for. `settingsserver` is the publisher: it references `OVR2OS::PreferencesService`, `ServiceHost`, and the literal `PreferencesService`.

The fastest first experiment is to stage `settingsserver` and its private dependency closure, then `vrfocusserver` and its private dependency closure. The GSI already has the common Android 14 libraries (`libbinder`, `libutils`, `libbase`, `libcutils`, `libjsoncpp`, etc.); keep those versions. The v71 binaries are AArch64 PIEs marked Android API 32, while the GSI is Android 14/API 34, so a clean link does not establish C++ ABI compatibility.

## v71 init and labels

The entries below were read from the v71 `system.img` and `system_ext.img` directly.

| rc file | init service / executable | class, identity and permissions | Trigger and setup |
|---|---|---|---|
| `/system_ext/etc/init/preferencesserver.rc` | `settingsserver /system_ext/bin/settingsserver` | `class core`, `user system`, `group system`, `disabled`; no args, socket, or capability declaration | `on post-fs-data` creates `/data/oculus`, `/data/oculus/settings`, and `/data/oculus/preferences` as `0750 system:system`, then runs `start settingsserver`. |
| `/system/etc/init/vrfocusserver.rc` | `vrfocus /system/bin/vrfocusserver` | `class late_start`, `user root`, groups `root` and `system`; no args, socket, or capability declaration | Class start launches it; an additional `on factorytest` explicitly starts it. |
| `/system_ext/etc/init/vrdevicemanagerserver.rc` | `vrdevice /system_ext/bin/vrdevicemanagerserver` | `class late_start`, `user system`, groups `system readproc`, capability `SYS_NICE`, task profiles `ProcessCapacityHigh HighPerformance` | Class start. This is the next likely platform service after the pair above. |
| `/system_ext/etc/init/mrsystemservice.rc` | `mrsystemservice /system_ext/bin/mrsystemservice` | `class late_start`, `user system`, groups `system camera`, capability `SYS_NICE`, task profile `mrSystemPolicy` | Creates `/data/misc/mrsystemservice` at `post-fs-data`; class start launches the service. |
| `/system_ext/etc/init/parfait.rc` | `parfait /system_ext/bin/parfait` | `class late_start`, `user vendor_parfait`, groups `system inet` | A property action starts/stops it when `init.svc.parfait.enable` changes. It has a separate `/data/oculus/parfait` tree. |

The v71 file-context mappings include:

```text
/system_ext/bin/settingsserver  u:object_r:settingsserver_exec:s0
/system/bin/vrfocusserver       u:object_r:vrfocusserver_exec:s0
```

The service-context mappings include:

```text
PreferencesService  u:object_r:vr_settings_service:s0
vrfocus             u:object_r:vrfocus_service:s0
vrfocushelper       u:object_r:vrfocushelper_service:s0
vrdevice            u:object_r:vrdevicemanager_service:s0
settingsproxy       u:object_r:settingsproxy_service:s0
```

The `vrfocusserver` ELF contains the `vrfocushelper` name and `oculus.internal.IVrFocusHelper` interface in addition to the main focus interface. That is strong evidence that the same daemon publishes the helper name; keep the helper context mapping and confirm both names appear when the parent does the on-device service-list check.

## Native ABI and library dependencies

`readelf` reports all three inspected v71 executables as 64-bit AArch64 position-independent ELF files with interpreter `/system/bin/linker64`. Their `.note.android.ident` value is 32 (Android API 32). None has an init `socket` declaration or an explicit `seclabel` in its rc file.

Direct `DT_NEEDED` entries:

| ELF | Direct dependencies |
|---|---|
| `oculuspreferences` | `libbinder.so`, `liblog.so`, `libosutils.so`, `libpreferencesservice.so`, `libutils.so`, `libc++.so`, `libc.so`, `libm.so`, `libdl.so` |
| `settingsserver` | `libbinder.so`, `libcutils.so`, `liblog.so`, `libosutils.so`, `libpreferencesservice.so`, `libutils.so`, `libc++.so`, `libc.so`, `libm.so`, `libdl.so` |
| `vrfocusserver` | `libbinder.so`, `libcutils.so`, `libhzos.meta.so`, `libjsoncpp.so`, `liblog.so`, `libosutils.so`, `libprotobuf-cpp-full.so`, `libutils.so`, `libvrfocus_interface-cpp.so`, `packagemanager_aidl-cpp.so`, `libc++.so`, `libc.so`, `libm.so`, `libdl.so` |

Private dependency closure found in the v71 images:

| Service | v71 private libraries needed | GSI status / concern |
|---|---|---|
| Preferences | `libpreferencesservice.so` and `libkvstore.so` from `system_ext`; `libuserutil.so` and the `system` copy of `libosutils.so` from `system` | All four are absent from the current GSI. v71 also has a separate `vendor/lib64/libosutils.so`; use the matching system copy for the system_ext daemon rather than assuming the vendor copy is visible through the system linker namespace. |
| Focus | `libhzos.meta.so` and `libinsights.so` from `system_ext`; `libvrfocus_interface-cpp.so`, `libepsclient.so`, `libreportstatsevent.so`, and `libosutils.so` from `system` | These Meta-specific libraries are absent from the GSI. `libhzos.meta.so` itself needs `libandroid_runtime`, `libaudioclient`, `libbinder_ndk`, `libepsclient`, `libinsights`, `libosutils`, and `libreportstatsevent`, among other common libraries. |

The transitive `libpreferencesservice.so` dependencies also include `libbase.so`, `libexpat.so`, `libjsoncpp.so`, and `libsqlite.so`. v71 `libosutils.so` adds `libbinder_ndk.so` and `libprocessgroup.so` alongside common system libraries. The focus-side closure through `libepsclient.so` and `libinsights.so` adds these more Meta-specific sonames: `libaudiotapper.oculus.so`, `libdeviceid.so`, `libosutils_diagnostics.so`, `libshared_os_services_sysprops.so`, `libepscommon.so`, `libepsmessagechannel.so`, `libepstelemetry.so`, and `telemetryservice-aidl-cpp.so`. These dependencies were found in v71 `system`/`system_ext`; their matching sonames are absent from the current GSI.

The inspected `DT_NEEDED` closure for these two services is present in v71 `system`/`system_ext`; `libosutils.so` and `libdeviceid.so` also have vendor copies, and the system/system_ext copies are available. No v71 vendor/ODM library is required to satisfy the inspected sonames. This does not rule out a runtime `dlopen()` or Binder/HAL dependency.

The GSI has Android 14 copies of common dependencies such as `libbinder`, `libutils`, `libcutils`, `libjsoncpp`, `libprotobuf-cpp-full`, and `packagemanager_aidl-cpp`. Do not replace the GSI’s `libbinder`, bionic, `libc++`, or other base platform libraries with Android 12 copies. `packagemanager_aidl-cpp.so` is a same-soname collision with a substantial size/API difference between v71 and the GSI; `vrfocusserver` may fail at symbol resolution or call semantics even when the linker finds the soname.

For an initial image experiment, place the missing Meta-specific 64-bit libraries under `/system/system_ext/lib64` so the system/system_ext service namespace can find them without overwriting AOSP platform libraries. Keep the v71 provenance for each staged library. `DT_NEEDED` inspection does not rule out additional `dlopen()` dependencies.

## Properties, storage and VINTF

`preferencesserver.rc` is the concrete storage setup for `settingsserver`. No separate preferences JSON or schema file was found by name in the v71 system/system_ext `etc` trees. The preferences library contains schema, permission, SQLite, and legacy-settings code, so a running daemon can still need app-provided preference metadata or package state that is not captured by the rc alone.

Relevant v71 system_ext properties are:

```text
ro.ovr.os.api.version=160
ro.vros.build.version=71
ro.vros.composer.cac_mode=writeback
ro.vros.composer.orientation=ROTATION_270
persist.log.tag.PreferencesService=DEBUG
```

For the first service experiment, add only the Oculus OS properties that the daemons actually read; do not copy the Android 12 build fingerprint or whole v71 `build.prop` into the Android 14 GSI.

`vrdevicemanagerserver` has a wider prerequisite set. Its strings identify `oculus.internal.IVrDeviceManagerService` and `oculus.internal.ISettingsProxy`, and it logs `could not find the settingsproxy service`. It also reads `/system/etc/display.conf`, `/system/etc/threadpolicy.conf`, and `/system/etc/device_props.json`; all three files are present in v71 `system.img` and absent from the current GSI. Its ELF needs Android power/thermal HIDL libraries plus Oculus clock and composer libraries. Do not include this service in the first pair’s dependency bundle.

The v71 framework VINTF manifest has no entries for `PreferencesService` or `vrfocus`; the v71 system_ext root manifest only declares its vendor NDK version. Separate manifests do declare later AIDL/HIDL services for tracking, power management, Parfait and the Oculus composer. Those become relevant for a complete VR runtime, but they do not publish the two ServiceManager names in the retry log.

The current GSI diagnostic boot profile includes `enforcing=0` and `androidboot.selinux=permissive` (`boot/profiles/gsi/profile.json`). This removes normal access denials as the first bring-up blocker, but it does not guarantee that new service-context type names resolve against the loaded Android 14 policy. Merge only the needed service/file context entries and ensure their types exist; do not copy the entire Android 12 compiled policy into the GSI.

## Java client evidence and next services

Static inspection of the v71 framework DEX confirms these ServiceManager client names:

| Client wrapper | Service name | Interface / follow-on |
|---|---|---|
| `oculus.internal.PreferencesManagerInternal` | `PreferencesService` | Java `PreferencesManager` delegates typed reads/writes and listener operations to it. The native interface symbols cover Boolean, Integer, Long, Float, Double and String get/set operations, current-user and explicit-user variants, `getType`, `reset`, and listener registration/unregistration. |
| `com.oculus.os.VrFocusManager` | `vrfocus` | `oculus.internal.IVrFocusService`; methods include `getTopActivity`, `getImmersiveApp`, `getForegroundApps`, `getClientFocusStatus`, `setAppState`, focus/top-activity listener registration and removal, and tracking-service access grant/revoke. |
| `com.oculus.os.VrApiManager` | `vrdevice` | `oculus.internal.IVrDeviceManagerService`. The native daemon expects `settingsproxy` and Oculus hardware clock/composer plus Android power/thermal services. |
| `com.oculus.os.Controllers` | `OVRRemoteService`, `InputSettings` | `oculus.internal.remote.IRemoteService` and `oculus.internal.inputsettings.IInputSettingsService`; these are likely later controller/input retries when VrShell reaches that path. |

`oculus-system-services.jar` contains `oculus.internal.SettingsProxyService`; its `onStart()` publishes the `settingsproxy` Binder name and its stub implements `oculus.internal.ISettingsProxy`. This jar is not in the current GSI’s `/system/etc/classpaths/systemserverclasspath.pb` (the v71 file does include it). The current GSI’s classpath metadata lists its Android 14 `services.jar`, location provider and Lineage platform jar. Copying `oculus-system-services.jar` into `/system_ext/framework` therefore does not make `SettingsProxyService` start by itself; an Android 14 SystemServer start hook/classpath integration or an independent compatible publisher is also needed.

Likely progression after the observed first pair:

1. `vrdevice`, which the platform `VrApiManager` explicitly requests.
2. `settingsproxy`, needed by `vrdevicemanagerserver`; its publisher currently lives in the Oculus system-services jar and is not started by the GSI’s default SystemServer.
3. `OVRRemoteService` and `InputSettings` when controller/input code is initialized.
4. MR/tracking/compositor services (`mrsystemservice`, tracking AIDL/HIDL services, Oculus composer and related power paths) as VrShell advances to actual immersive rendering.

This is a static dependency order, not a confirmed on-device retry order. The main `vrfocusserver` also references `IPackageManagerNative`, `IPermissionController`, `Qcom.oculus.mrservice`, and the `vrfocushelper` interface. The system server and hardware service requirements may surface before a visible frame.

## Ordered implementation plan

1. **Add PreferencesService first.** Stage `/system_ext/bin/settingsserver`, `libpreferencesservice.so`, `libkvstore.so`, `libuserutil.so`, and the v71 system `libosutils.so`. Add the exact init rc, the two data directories, a minimal property set, the exec file label, and the `PreferencesService` service-context entry. Do not stage `oculuspreferences` unless a later log or command path needs it.
2. **Add vrfocus second.** Stage `/system/bin/vrfocusserver`, `libhzos.meta.so`, `libvrfocus_interface-cpp.so`, `libepsclient.so`, `libinsights.so`, `libreportstatsevent.so`, `libaudiotapper.oculus.so`, `libdeviceid.so`, `libosutils_diagnostics.so`, `libshared_os_services_sysprops.so`, `libepscommon.so`, `libepsmessagechannel.so`, `libepstelemetry.so`, `telemetryservice-aidl-cpp.so`, and the same `libosutils.so` closure. Add the v71 init rc and file/service labels for `vrfocus` and likely `vrfocushelper`. Preserve GSI versions of common Android libraries and explicitly check the `packagemanager_aidl-cpp` symbol/API collision.
3. **Wire services into `image/build_hzos_gsi.py`.** Use source paths from local v71 partition images and add only these files to the image report. Stage binaries and libraries with mode `0755` for executable files, `0644` for shared libraries/rc/context/property files, root ownership, and the labels above. Keep proprietary artifacts under ignored `artifacts/`; do not add them to tracked paths.
4. **Add later platform services only as demanded.** For `vrdevice`, also account for the missing config files, `settingsproxy` publisher, HIDL libraries/VINTF, and the device’s current vendor/ODM version. `mrsystemservice` and Parfait have substantially larger sensor/camera/telemetry dependency closures.
5. **If Android 12 native ABI fails, compare the Android 14 v2.10 service set.** Current-stock v2.10 keeps the same ServiceManager names and has API-34-era service binaries/libraries under system_ext, a better baseline for this API-34 GSI. Protocol compatibility with v71 VrShell still needs a method-table check before using it.
6. **Fallback to HorizonCompat shims if native daemons do not load.** Implement a real Binder endpoint named `PreferencesService` with the v71 `vros.preferences.IPreferencesService` descriptor and at least the typed get/set, current/user, reset, type and listener methods reached by VrShell. Implement `vrfocus` with `oculus.internal.IVrFocusService` and meaningful top-activity/focus/listener replies; register `vrfocushelper` only if the client requests it. A name-only Binder object can silence lookup retries but will fail on transactions and will not make VrShell render.
7. **Parent-only device verification.** After image build, have the parent check init process state, exact `service list` names, Binder interface conversion and first method calls, then review logcat for the next missing dependency. Service availability alone does not supply a compatible VR compositor or real tracking.

## Open risks

- Android 12/API-32 C++ Binder and generated package-manager interfaces may not be ABI-compatible with Android 14/API 34 despite matching sonames.
- `libhzos.meta.so` and other Meta libraries may use runtime `dlopen()` paths beyond the inspected `DT_NEEDED` closure.
- The v71 service labels/domains may not exist in the loaded GSI policy. Permissive mode does not repair invalid service-context mappings.
- The GSI does not load the Oculus system-services jar into SystemServer, so `settingsproxy`, `InputSettings`, and other system_server-owned services need explicit lifecycle integration or shims.
- A responding preferences endpoint may still reject VrShell keys because its schema, user state, package identity or database setup differs from stock.
- Both target Binder services can register while VrShell still remains invisible: display/composer, focus policy, tracking, input and permissions are separate later requirements.

All findings above are from offline inspection of local v71/current-stock partition images, DEX dumps, `readelf`, and strings. No device command or headset path was used in this research.
