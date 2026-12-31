# LuminusOS roadmap

This roadmap tracks an experimental Quest 2 XR Android source project. The previous HZOS codebase supplies the device integration, compatibility shims, and XR shell; existing `hzos` package and build identifiers remain for compatibility.

**Current release status:** the source-built LineageOS 21 / Android 14 GSI has not been built end to end. No installable image is included. The snapshot has not been built or tested on a headset. Current boot profiles are development-only and include permissive SELinux command-line settings.

## Phase 1 — Public source foundation

- [x] Create a fresh-history LuminusOS working copy without the old Git history, local `fork.md`, OTA/device artifacts, screenshots, or checked-in binaries.
- [x] Keep the Quest 2 device tree, LineageOS product definitions, kernel configuration, XR runtime glue, and safety runbooks.
- [x] Record what is documented as device-verified separately from what is only present in source.
- [x] Add an original Luminus Home surface to the shell app and preserve the v71 panel as an optional compatibility route.
- [x] Add a texture-free procedural room path with stereo perspective and real head-motion parallax.
- [ ] Compile the shell and XR client, then review the render and navigation behavior after the user authorizes testing.

## Phase 2 — Reproducible Android source build

- [ ] Confirm public-source and license provenance for the project-owned, Android/LineageOS, and Meta-compatibility pieces.
- [ ] Document local provisioning of matching Quest vendor inputs and stock runtime components. Keep them under ignored `artifacts/`.
- [ ] Sync the LineageOS 21 tree with LuminusOS split branches and build `hzos_hollywood_dsu` from source.
- [ ] Remove development-only permissive SELinux settings where the vendor service policy supports enforcing mode; document each remaining exception.
- [ ] Package the resulting system image only for one-shot DSU development. Never flash it to a permanent partition.

## Phase 3 — Native XR home and environment

- [x] Sidebar, greeting, featured app, recent launches, installed-app grid, and a bottom dock in source.
- [x] Use installed app labels/icons and private launch history; do not bundle game artwork or copy the reference screenshot.
- [x] Add a procedural warm-room underlay behind the world-locked UI.
- [ ] Review readability, safe margins, frame pacing, and 6DoF parallax on Quest 2 after testing is authorized.
- [ ] Add a real immersive-app handoff and return path. App launches currently use the existing 2D XR window manager.

## Phase 4 — Controller and hand tracking

- [ ] Complete the guarded CMS/OVRRemoteService hardware bring-up with the controller firmware-update guard verified and incompatible hosted v71 Settings disabled.
- [ ] Confirm genuine Touch controller tracking from the vendor sensors HAL; do not fabricate controller state or alter pairing.
- [ ] Add OpenXR action sets and controller poses/buttons once a real input source is available.
- [ ] Investigate the missing VROS hand-mode response and PAL data provider. The current hand-tracking path is blocked and should not be represented as working.

## Phase 5 — Hardware validation and release hardening

- [ ] After explicit user authorization, follow the guarded one-shot DSU plus temporary `fastboot boot` flow.
- [ ] Validate boot, OpenXR head pose, shell interaction, controller tracking, and hand tracking as separate workstreams.
- [ ] Check display sleep, controller firmware guard, v71 Settings state, and stock return after each device session.
- [ ] Move to enforcing SELinux, lock down exported component messages, and complete license/provenance review before calling the build usable or production-ready.

See [AGENTS.md](../AGENTS.md), [FORK_TEMPLATE.md](../FORK_TEMPLATE.md), [XR bring-up](XR_BRINGUP.md), [controller plan](CONTROLLER_TRACKING_PLAN.md), and [hand-tracking notes](HAND_TRACKING_VROS.md) for implementation and safety details.
