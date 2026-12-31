# Quest 2 v71 home environment (build 51203760112800150)

**Scope:** offline static inspection of the Quest 2 “hollywood” Android 12 OTA and the existing HZOS UI/OpenXR code. No headset, ADB, fastboot, or USB access was used. Stock APKs and assets remain in ignored artifacts.

## Findings

The stock home is a composition of two systems:

1. `com.oculus.shellenv/.ShellEnvActivity` is the OpenXR `NativeActivity` that renders the immersive home scene. The static runtime notes identify the stock default environment package as `com.oculus.environment.prod.bubbles`.
2. `com.oculus.vrshell/.ShellService` hosts the shell UI. It binds v71 `PanelService` implementations, gives each panel a surface and IPC channel, and submits those panel surfaces as OpenXR layers. `VrShell.apk` is therefore a shell coordinator and panel host; its `MainActivity` is not the home artwork.

The full v71 system image also contains `system/app/EnvironmentBubbles/EnvironmentBubbles.apk` (7,989,166 bytes, SHA-256 `c19aa58510e80ead47c4442cfccb0389a8e3595fcd2bc22f08eb4162730afa1b`). Its DEX string table includes `com.oculus.environment.prod.bubbles`, matching the stock default ID in the runtime notes. The APK contains `assets/scene.zip`, whose only member is `_WORLD_MODEL.gltf.ovrscene`; that member is itself a ZIP container with `models.gltf`, a binary buffer, and KTX textures. The priority-only UI manifest omitted this `system/app` APK, which caused the first inventory pass to miss it.

HZOS currently hosts genuine v71 Library, Settings, Quick Settings and Anytime dock UI, but its XR mode is a set of world-locked quads. It does not currently draw ShellEnv’s 3D room, horizon, floor or dome. HZOS Shell’s flat backdrop is a centered crop of one 360° image, with no head tracking.

## Architecture map

```text
Android HOME (v71)
  com.oculus.shellenv/.ShellEnvActivity        NativeActivity; OpenXR 3D scene
      └─ starts/binds com.oculus.vrshell/.ShellService
           action: com.oculus.vrshell.SHELL_ENV_START_SERVICE
           ├─ libshell.so / OpenXR loader / runtime IPC
           ├─ binds panel services; passes Surface + panel socket/Messenger protocol
           └─ composes panels into the ShellEnv scene
                 ├─ com.oculus.systemux
                 │    AnytimeUIPanelService = persistent Navigator dock
                 ├─ com.oculus.panelapp.library
                 │    Library and app-list panel UI
                 └─ com.oculus.panelapp.settings
                      Settings and Quick Settings panel UI
```

These responsibilities are distinct:

| Package/component | Evidence in v71 build | Role and limits |
| --- | --- | --- |
| `com.oculus.shellenv`, `system_ext/priv-app/ShellEnv/ShellEnv.apk` | Manifest has `com.oculus.shellenv.ShellEnvActivity`; the activity is a NativeActivity. APK size 21,869,128 bytes; SHA-256 `f2de33db0243f68ed838d29d747e79bfc972e7d915816a23b79130f97160841e`. | OpenXR home-scene process. Contains `lib/arm64-v8a/libshellenv.so` (5,911,368 bytes), assets and Clay content. The native app expects a working OpenXR runtime and Meta platform services. |
| `com.oculus.vrshell`, `system_ext/priv-app/VrShell/VrShell.apk` | Manifest includes `MainActivity`, `ShellHomeUXActivity`, `QuickActionsMenuActivity`, `TheaterControlBarActivity`, and `CastingPanelActivity`; APK size 88,075,774 bytes. | MainActivity hands navigation to ShellService and has no normal content view. ShellHomeUXActivity is not a standalone home renderer. QAM and theater activities are shell UI/secondary experiences, not the default environment. |
| `com.oculus.systemux` | `system_ext/priv-app/SystemUX/SystemUX.apk`; v71 panel-service actions and routes are described in V71_ANYTIME_BAR.md. | Owns `AnytimeUIPanelService` (action `com.oculus.vrshell.SHELL_MAIN`), the real persistent Navigator dock. Routes include `systemux://library`, `systemux://settings`, `systemux://browser`, `systemux://cameraroll`, and social routes. Its `classes2.dex` contains `EnvironmentLoadingViewModel`, `EnvironmentDownloadState` and environment-picker feature-gate strings, including `OCULUS_SYSTEMUX_ENV_PICKER_HORIZON_COMPATIBLE_ENVIRONMENTS` and `OCULUS_SYSTEMUX_VR_SYSUX_HOME_SKYBOX_REPOSITION_ENABLED`. |
| `com.oculus.panelapp.library` | `LibraryPanelApp.apk`; decoded activity `com.oculus.navigator.app.SystemBarActivity`. | Library panel package. Its 1794×82-pixel SystemBarActivity is an older normal-window/theater bar, not the Anytime dock and not the 3D home. HZOS’s panel host uses the panel-service protocol for the Library. |
| `com.oculus.panelapp.settings` | `SettingsPanelApp.apk`; settings, quick settings and subpanel services are hosted by Shell. | Panel UI. `classes2.dex` includes `HomeEnvironmentState`, `SkyboxContentProvider`, `SkyboxGeneration`, `SkyboxEntity` and environment/furniture/location/type picker strings. A diagnostic string refers to saving `shellenv_gen_home_skybox` to the preference store. HZOS currently hosts its Settings and Quick Settings panel services, but the environment picker/state services have not been validated there. |
| `com.oculus.systemdriver` | `system/priv-app/VrDriver/VrDriver.apk` | v71 runtime/driver package in the OTA. Current HZOS XR bring-up instead stages the headset’s v2.10 runtime path; this is not equivalent to the v71 driver plus shell stack. |
| `com.oculus.environment.prod.bubbles` | DEX string in `system/app/EnvironmentBubbles/EnvironmentBubbles.apk`; runtime notes identify this as stock default. | Separate system app from ShellEnv. Its scene payload contains the Bubbles/Journey2 model, floor and skydome assets listed below. The APK binary manifest was not decoded in this read-only inventory, so exact package-name evidence is the DEX string plus the runtime analysis. |

The priority-only manifest at `artifacts/v71-ui/51203760112800150/manifest.json` has 71 APK/overlay APKs and omits 24 base Android/service APK paths. It contains ShellEnv, VrShell, SystemUX, Library, Settings and Guardian, but it does not include `system/app/EnvironmentBubbles/EnvironmentBubbles.apk` because the UI staging filter focuses on system_ext/product apps plus UI-token matches. A read-only full `system.img` listing found the EnvironmentBubbles APK; its bytes were read from the ext4 image in memory for this report, not extracted to a new file.

### Spatial layout evidence

The default environment model itself is inspectable: the nested `models.gltf` describes one scene, 76 nodes, 47 meshes, four materials and four textures/images. Named nodes include `skydome_a_03` and `floor_combined_b_single_texture_01_uvTweak_OFFSET`, plus inner/outer bubble instancers. This confirms a skydome, floor and bubble geometry in the environment payload. It does not establish the home-panel world-space poses or the panel-to-scene alignment. The Anytime layer definition lists named layers and flags, not numeric width/height or pose.

HZOS’s known values are from its own renderer, not v71 defaults:

- HZOS Shell’s standalone eye buffer reports a 1427×892 Library panel. AnytimeUI’s observed main-layer crop is 1065×85 inside a 1363×852 frame.
- FlatXR currently submits separate panel and dock quads. The XR Shell notes document a panel quad around 1.32×0.87 m at roughly 1.35 m, plus a 1.00×0.10 m dock around 0.85 m and 0.40 m below eye height, tilted about 22°. These are HZOS defaults.
- The user-supplied remake in `artifacts/quest-ui-ref/remake/web/index.html` is a useful visual reference only. Its notes describe up to three hinged windows and a dock about 0.32 m below eye height, about 0.7 m away and tilted 25°. That is not verified as the stock v71 pose.

## Extracted ShellEnv asset inventory

The first table covers members of `artifacts/v71-ui/51203760112800150/files/system_ext/priv-app/ShellEnv/ShellEnv.apk`. The staged member root is `artifacts/v71-ui/51203760112800150/files/_apk_members/system_ext/priv-app/ShellEnv/ShellEnv.apk.members/`. The EnvironmentBubbles APK is under the separate `system` partition and was inspected in memory from `artifacts/ota/extracted/q2_51203760112800150/system.img`.

| APK member | Staged suffix under the root above | Bytes | Format and inspection |
| --- | --- | ---: | --- |
| `assets/skybox0.jpg` | `assets/skybox0.jpg` | 1,217,487 | JPEG, 6000×3000 (2:1 panorama). |
| `assets/skybox1.jpg` | `assets/skybox1.jpg` | 1,095,796 | JPEG, 6000×3000. HZOS Shell currently imports this image as its flat backdrop. |
| `assets/skybox2.jpg` | `assets/skybox2.jpg` | 1,141,727 | JPEG, 6000×3000. |
| `assets/skybox.clay` | `assets/skybox.clay` | 249,951 | ZIP-container Clay package. Contents include `Content/Scenes/BaseScene.scene`, `Content/skybox.fbx.asset`, material text and compiled `Cache/android/*.opa` entries. |
| `assets/meta_gradient_anim_meta_gradient_anim.clay` | `assets/meta_gradient_anim_meta_gradient_anim.clay` | 192,370 | ZIP-container Clay package; animated FBX/material data and two gradient PNG assets in compiled `.opa` form. |
| `assets/meta_grid_meta_grid.clay` | `assets/meta_grid_meta_grid.clay` | 91,051 | ZIP-container Clay package; grid FBX/material and texture assets in `.opa` form. |
| `assets/main.1.com.oculus.shellenv.obb.png` | `assets/main.1.com.oculus.shellenv.obb.png` | 7,161,903 | Opaque proprietary payload. Begins with `FBCLAYPACKAGE01`, so the `.png` suffix is not a normal PNG file signature. Its scene contents have not been decoded. |
| `res/raw/shellenv_preferences_store_schema.json` | Member exists in APK; not extracted by the UI asset classifier | 24,198 | JSON preference schema. |
| `assets/params_default.txt` | Member exists in APK | 195 | DeviceConfig-style default text. |
| `assets/shellenv/data/android.config` | Member exists in APK | 167 | Clay app config. Same content/size as `android_release.config`. |
| `assets/shellenv/data/android_release.config` | Member exists in APK | 167 | Clay release config. |
| `assets/shellenv/data/users_android/default.config` | Member exists in APK | 142 | Clay user config. |
| `assets/shellenv/data/users_android/user.config` | Member exists in APK | 142 | Clay user config. |

The current UI manifest classifies some ShellEnv JPEGs as `icon_drawable`, not `environment_asset`. Its 16 `environment_asset` records are mostly small shared `.bin` serialization assets and the two unrelated passive-tracking `model_hta.bin` files, so that category is not a complete home-scene inventory. ShellEnv itself has no loose `.glb`, `.gltf`, `.env`, `.ktx`, `.ktx2`, or `.zip` asset under `assets/`; its `.clay` packages contain engine-cache `.opa` data.

The separate Bubbles environment APK has the actual world model. The nested source chain is `system/app/EnvironmentBubbles/EnvironmentBubbles.apk!/assets/scene.zip!/_WORLD_MODEL.gltf.ovrscene!/`; the following member paths are relative to that final archive. These entries were read in memory and not copied to artifacts or source.

| Source member | Bytes | Format and inspection |
| --- | ---: | --- |
| `system/app/EnvironmentBubbles/EnvironmentBubbles.apk` | 7,989,166 | APK; SHA-256 `c19aa58510e80ead47c4442cfccb0389a8e3595fcd2bc22f08eb4162730afa1b`. |
| `assets/scene.zip` | 5,831,438 | ZIP; SHA-256 `9d5ed55d8151bc65dcc1de1accbe67937a71110cfb1086807d40d26995fce3b0`. |
| `assets/scene.zip!/_WORLD_MODEL.gltf.ovrscene` | 5,831,288 | ZIP-container OVRScene; SHA-256 `525741b45f7b42621093032ea9ea0ba9cd715970010a9715e3464068dfbb726f`. |
| Nested `models.gltf` | 206,065 | glTF 2.0 JSON, generated by Oculus FBX2glTF 2.0. It references `buffer.bin` and four KTX textures. |
| Nested `buffer.bin` | 5,166,744 | Binary glTF buffer. No binary dump was produced. |
| `JOURNEY2-floor_new_b_07_02k_08b.ktx` | 1,398,288 | KTX floor texture. |
| `JOURNEY2-skybox_jesse_a_01_02k_08b_desat45.ktx` | 1,398,288 | KTX skybox texture. |
| `TEST-JOURNEY2-sphere_new_c_06_02k_16b_desat45.ktx` | 1,398,288 | KTX sphere texture. |
| `tx_mote_f_02sml.ktx` | 5,632 | KTX mote texture. |

The nested glTF has one `Root Scene` and four named materials: `JOURNEY2_wallen_bg_j_03desat20_1Material`, `pasted__pasted__pasted__JOURNEY2_wallen_floor_j_03desat20_2k_08b_1Material`, `Journey_` and `tx_mote_f_01sml_1Material`. These names and meshes are static package evidence; they do not prove this is the exact user-visible default without runtime selection confirmation.

### Palette, material, floor and lighting notes

The ShellEnv skybox material text at `Content/skybox.fbx.lambert1.mat.txt` identifies shader `ShellEnv`, with `Unlit: true`, `Transparent: false`, `SkyPass: false`, and white base/diffuse/emissive defaults. The gradient and grid packages also name the `ShellEnv` shader and contain their own material settings. Compiled `.opa` resources exist, but there is no standalone GLSL/SPIR-V shader source in these APKs. The Bubbles glTF lists the floor/skybox KTX textures and material names, but no `extensionsUsed` or light array; this leaves the renderer's lighting implementation and whether lighting is baked into the textures unresolved.

The preference schema has floor-dome transition controls, including:

- `shellenv_floordome_transition_duration`: `0`
- `shellenv_floordome_scale_transition_width`: `-1`
- `shellenv_floordome_mask_transition_width`: `-1`
- `shellenv_floordome_mask_transition_lag`: `-1`
- `shellenv_floordome_transition_t_power`: `1`
- `shellenv_floordome_transition_reverse_t`: `true`
- `shellenv_floordome_transition_mesh_scale`: empty string
- `shellenv_env_transition_type`: empty string; schema description allows fade, magical, veil, or empty
- `shellenv_veil_transition_duration`: `3`

These are transition/override preferences, not a discovered ground mesh or default dome scene. The schema also has `shellenv_locomotion_draw_navmesh=false` and `shellenv_locomotion_generate_ground_planes_from_navmesh=false`; they do not specify the home geometry.

## Packaged defaults and environment selection

Observed embedded values:

| Source | Values | Reading caveat |
| --- | --- | --- |
| `assets/shellenv/data/android.config` and `android_release.config` | `oculus.requireEntitlement: false`; `app.onScreenConsoleEnabled: false`; `debugui.enabled: false`; `shellenv.enableShellEnvIdentifier: false` | Literal packaged Clay config only. No file was changed. This does not establish account state or whether another runtime/service applies an entitlement check. |
| `assets/shellenv/data/users_android/default.config` and `user.config` | `app.vr: true`; `debugui.connectOnStart: true` | Packaged user-config defaults; the config header points to Clay app settings. |
| `assets/params_default.txt` | `oc_shellenv_openxr:color_space_default_rift_cv1=true`; `oc_shellenv_openxr:color_space_experiment=true` | File is marked `DeviceConfig,params_default.txt,V1`; it has no environment asset ID or lighting values. |
| `shellenv_preferences_store_schema.json` | `shellenv_gen_home_asset0=""`; `shellenv_gen_home_asset1=""`; `shellenv_gen_home_skybox=""`; `shellenv_gen_home_background_audio=""` | These are schema defaults, not proven effective user values. The schema is bundled with ShellEnv; VRSHELL_RUNTIME.md documents the PreferencesService path used by v71 clients. |
| Same schema | `shellenv_env_transition_type=""`, floor-dome transition keys above | Controls transition behavior, not the default environment selection. |

No nonempty environment-selection string is present in these schema defaults. SettingsPanelApp DEX contains `HomeEnvironmentState`, `SkyboxContentProvider`, `SkyboxGeneration`, and environment-picker strings; its diagnostic text names `shellenv_gen_home_skybox`. SystemUX DEX includes environment-loading/download classes and feature gates such as `OCULUS_SYSTEMUX_ENV_PICKER_HORIZON_COMPATIBLE_ENVIRONMENTS`. This shows that v71 has an environment-selection/customization path, while not revealing its effective per-user setting. The full OTA has the separate EnvironmentBubbles system APK and its model payload, and VRSHELL_RUNTIME.md identifies `com.oculus.environment.prod.bubbles` as the stock default. `shellenv_gen_home_skybox` is a skybox/custom-background preference, not evidence of the active scene package ID. The precise runtime lookup and service call that selects the default still need tracing.

## What HZOS has today

- `ui/hzos-shell/build.py` imports only `ShellEnv.apk!/assets/skybox1.jpg` plus three VrShell sounds into the ignored HZOS build output.
- `ui/hzos-shell/src/org/hzos/shell/EnvironmentView.java` decodes a central 90° crop from the 2:1 panorama, scales it over one eye, and dims it. The class comments say it is a flat crop with no head tracking.
- `ui/hzos-shell` hosts the real v71 Library, Settings, Quick Settings and Anytime dock panel services. That reproduces the v71 UI surfaces, not the ShellEnv native room.
- `xr/flatxr/flatxr.cpp` creates GLES swapchains for the panel, dock and app windows and submits `XrCompositionLayerQuad` layers with `XR_ENVIRONMENT_BLEND_MODE_OPAQUE`. In shell mode it currently submits only active widget quads; it does not submit an environment sphere, ground plane or projection layer. Any system-provided runtime background is outside FlatXR’s renderer.
- FlatXR’s panels are anchored in OpenXR LOCAL space and can be moved. This is a useful panel/dock composition, but differs from a ShellEnv 3D home scene with a sky dome/horizon and scene geometry around the user.

## v2.10 runtime and v71-only pieces

The HZOS XR path stages the headset’s Horizon OS 2.10 runtime/daemons through `hzxr` for the one-shot GSI. The runtime supplies OpenXR session/compositor services and tracking integration needed by FlatXR. It does not supply v71’s ShellEnv assets, environment selection, panel services or VrShell panel-host logic.

The runtime notes identify concrete compatibility risks for running the original v71 native home:

- v71 ShellEnv and VrShell use the Android 12-era Meta/OSDK stack and private service interfaces. The v2.10 runtime is Android 14 and has its own `libossdk.oculus.so`, `RuntimeIpcBroker` and service ABI. The v71/v2.10 `PreferencesService` descriptors also differ.
- v71 VrShell has no ordinary 2D rendering fallback; its native OpenXR initialization aborts if instance/session creation fails. The VRSHELL_RUNTIME.md analysis found that fixing its Java startup alone does not produce a frame.
- ShellEnv requests `org.khronos.openxr.permission.OPENXR_SYSTEM`, `com.oculus.vrshell.OVERLAY_HOST`, and Meta permissions including `com.oculus.permission.READ_SETTINGS`, `com.oculus.permission.DEVICE_CONFIG_PUSH_TO_CLIENT`, `com.oculus.permission.METADEVICECONFIG_RECEIVE_FROM_SERVICE`, `com.oculus.permission.ACCESS_BACKGROUND_HEAD_TRACKING`, `com.oculus.permission.ACCESS_BACKGROUND_INPUT_TRACKING`, `com.oculus.permission.EYE_TRACKING`, `com.oculus.permission.FACE_TRACKING`, `com.oculus.permission.HAND_TRACKING`, `com.oculus.permission.TRACKED_KEYBOARD`, `com.oculus.permission.SET_VR_DEVICE_PARAMS`, and `com.oculus.permission.RENDER_MODEL`. These are manifest requests, not evidence that PackageManager grants them. Installing it as a normal user APK does not create the required system services or privileged permission ownership.
- The v71 runtime package and v2.10 runtime are not interchangeable just because both expose OpenXR. APK placement under `system/app` or `priv-app` does not itself grant signature-level permissions. A local HZOS debug signature cannot confer Meta signature permissions; use only permissions that the authorized image can legitimately provide. Keep HZOS's permission model intact and do not change authentication, integrity or signature checks to make the home appear to work.

The v2.10 VrShell’s `HomeActivity` is a different route: runtime notes say that version folds ShellEnv’s HOME role into `com.oculus.vrshell/.HomeActivity` and depends on newer HorizonOS services/RDK. That is not the v71 ShellEnv app or asset set.

## Recommended implementation order

1. **Close the remaining static inventory gap.** Decode the binary manifests for ShellEnv and EnvironmentBubbles without writing extracted proprietary files. Map `main.1.com.oculus.shellenv.obb.png` with a compatible offline Clay reader, then inspect the environment glTF transforms and KTX metadata. Resolve how ShellEnv selects the EnvironmentBubbles package and which user-scoped preference/service supplies that selection.
2. **Establish the runtime baseline.** Use the existing `hzxr` one-shot GSI path and current FlatXR shell. Record active runtime, OpenXR extensions, renderer/GPU limits and the existing `vr_compositor` layer before adding ShellEnv.
3. **Try the real v71 scene in isolation.** Stage the original v71 ShellEnv and EnvironmentBubbles APK only within the temporary DSU image. Leave HZOS Shell as the normal HOME and launch ShellEnv explicitly for the experiment. First verify that its declared permissions, native dependencies and runtime service calls can be met by the authorized image. If they cannot, stop this lane and report the missing owner/interface; no permission workaround.
4. **Add a FlatXR panorama underlay as the compatibility fallback.** Load one 6000×3000 skybox as an equirectangular backdrop and render it behind the existing panel/dock layers, oriented to the OpenXR world/head reference. Prefer an advertised OpenXR equirect layer if the active runtime exposes it; otherwise use a GLES skybox draw path with appropriate per-eye projection. Keep the opaque panel quads in front. Test GPU texture size and memory before selecting a full-resolution upload. This gives a 360° backdrop only; it does not recreate Clay geometry or ShellEnv lighting.
5. **Add ground/dome geometry only from verified scene data.** If the Clay payload can be parsed under the current runtime, map its scene/material assets and reproduce the horizon/floor. Otherwise create an HZOS-owned fallback scene with documented dimensions and material behavior. Keep the remake’s 30° hinged-window and dock pose values labeled as reference values until stock measurements are available.
6. **Keep assets local and provenance-pinned.** Continue to source from `51203760112800150`; place generated builds in ignored artifact/build directories. Do not add proprietary APKs, extracted binaries or images to tracked source.

## Implementation status: FlatXR panorama underlay

Implemented offline on 2026-12-31 in FlatXR shell mode. `ui/hzos-shell/build.py` continues to extract
`ShellEnv.apk!/assets/skybox1.jpg` from the ignored v71 UI artifact tree into the ignored HZOS Shell APK
build output. FlatXR reads the generated `hzos_environment` raw resource from the installed
`org.hzos.shell` package, downsamples it to at most 2048x1024, and uploads it as an equirectangular
texture. No panorama, APK, or extracted proprietary asset was added to tracked source.

When the runtime advertises `XR_KHR_composition_layer_equirect`, FlatXR enables and submits an
OpenXR equirect layer. If the extension is unavailable or its swapchain cannot be created, FlatXR
renders a GLES equirect panorama into two per-eye projection swapchains (capped at 1024x1024 to limit
fallback render-target memory) using each eye's located pose and FOV. The image wraps horizontally and
clamps at the poles. The panorama is oriented to the
first valid head yaw in OpenXR LOCAL space; panel, dock, and app quads remain world-locked and are
submitted after the environment layer. Their rounded transparent corners blend over the panorama.
This path runs only for `--ez shell true`; flat, desktop, and non-shell world modes keep their prior
renderers. Set `debug.hzos.xr.env=0` **before launch** to disable the underlay; FlatXR logs whether it
was disabled, loaded, or which render path it selected. A missing Shell resource leaves the XR
widgets running and logs that the environment is unavailable.

Offline build and verification on this host:

```powershell
python -X utf8 ui/hzos-shell/build.py
python -X utf8 xr/stage.py apks
python -m unittest discover -s ui/hzos-shell/tests -v
python -m unittest discover -s xr/tests -v
```

The Shell APK build included `res/raw/hzos_environment.jpg` (1,095,796 bytes), and the staged
FlatXr APK included `lib/arm64-v8a/libflatxr.so`. `xr/stage.py apks` completed with exit code 0,
including the native NDK compile with `-Wall -Werror`; all 11 HZOS Shell tests and 9 XR stage tests
passed. The runtime appearance and frame timing have not been checked on a headset.

Parent device-test checklist (one-shot DSU workflow only):

1. Install the newly built HZOS Shell and FlatXr APKs, then launch FlatXR shell mode. Confirm the log
   reports the local panorama loaded, the selected OpenXR equirect or GLES per-eye path, and the
   initial LOCAL yaw anchor.
2. Turn through a full 360 degrees, including back to the starting direction. Check for a longitude
   seam, black gaps, upside-down poles, or a sudden orientation jump. Check behind the panel and dock,
   including their rounded transparent corners, and confirm the UI remains legible and interactive.
3. Move and turn after anchoring. Confirm the environment stays world-locked in LOCAL space while the
   panel, dock, and app windows retain their existing poses and gaze hit testing/click/drag behavior.
4. Set `debug.hzos.xr.env=0` before launching FlatXR. Confirm the explicit disabled log, no panorama
   layer, and working widgets; clear the property and relaunch to confirm the default path returns.
5. Review the logged `GL_MAX_TEXTURE_SIZE`, GLES errors, compositor frame timing, and memory use with
   the 2048x1024 source texture and actual per-eye swapchain image count.
   If the runtime advertises the equirect extension, verify the equirect log and the panorama still
   covers the entire view. If `org.hzos.shell` lacks the generated resource, verify FlatXR logs the
   missing asset and the panel/dock still run.

## Offline validation plan

These are proposed checks; this document did not run a build or tests.

- Reconcile ShellEnv APK member listing against manifest path/size/hash records. Reconcile EnvironmentBubbles APK and nested scene archive sizes/hashes against the raw ext4 image. The APK and nested ZIP/glTF member metadata were already read in memory for this report; no binaries were written out.
- Parse Clay package tables/material text read-only; record scene names, textures, mesh references and all numeric transform/light fields without copying binaries into source.
- Compare ShellEnv preference-schema defaults with `params_default.txt`, Android Clay configs and the local runtime docs. Keep schema defaults separate from effective user preferences.
- Review `ShellEnv.apk`, `VrShell.apk`, SystemUX and panel service declarations and native dependency reports together. Check public library, system-service, permission owner and signature requirements before any temporary image staging.
- For a FlatXR fallback, verify panorama UV seam and poles, orientation in all head yaw directions, correct visibility behind the panel/dock, and stable UI input/hit testing. Confirm no visible seam, black gaps or frame-time regression. Check texture size against the runtime’s reported GLES limit.
- Compare screenshots/layout only with the ignored user remake as a reference. Do not treat its assets or poses as OTA facts.

## Proposed device-side checks for the parent

Run only in the already authorized one-shot DSU workflow. Preserve HZOS Shell as HOME and do not change permanent partitions or boot slots.

1. Before ShellEnv: inspect the active OpenXR runtime and service state, FlatXR frame logs, renderer string, maximum GLES texture size, and `dumpsys SurfaceFlinger` for `vr_compositor`.
2. Inspect `dumpsys package com.oculus.shellenv` and the explicit activity resolution. Confirm APK path, native libraries and declared/granted permissions; record any denial instead of trying to bypass it.
3. Explicitly start `com.oculus.shellenv/.ShellEnvActivity`. Capture `logcat -b all` filtered for `ShellEnv`, `VrShell`, `OpenXR`, `RuntimeIpcBroker`, `VrRuntimeService`, `AndroidRuntime`, `ActivityTaskManager`, and permission-denial text. Vendor tags may differ; search message text too.
4. Confirm the process remains alive, OpenXR instance/session reaches the running state, the environment payload loads without parse/asset errors, and a `vr_compositor` surface is visible. Verify the horizon/scene responds as an environment while the Library and dock remain independently interactive.
5. Confirm v71 panel protocol remains healthy with `HzosShell`, `HzosPanel`, `PanelAppClient`, `ShellMessageHelper`, `CppPanelService` and `AndroidRuntime`: `configure`, `layerResize`, then `layerVisibility #main 1`; tap the dock and verify input and launch commands.
6. If ShellEnv fails, record the first fatal exception or missing Binder interface/library and return to HZOS Shell. A successful Activity start alone is not a successful home: the scene, panels and compositor must all render.

## Related notes

- `docs/VRSHELL_RUNTIME.md` — v71 ShellEnv/VrShell startup, native runtime, daemon and permission analysis.
- `docs/V71_UI_EXTRACTION.md` — OTA provenance and package manifest.
- `docs/V71_SHELL_HOST.md`, `docs/V71_ANYTIME_BAR.md` — hosted v71 panel/dock protocol and current status.
- `docs/XR_SHELL.md`, `docs/DOCK_XR_TRACKING.md` — FlatXR/HZOS world-locked panel and dock.
- `docs/QUEST_UI_REFERENCE.md` — provenance and limits of the user-supplied remake.
- `docs/UI_PORT.md` — local v71 asset usage and port boundaries.

