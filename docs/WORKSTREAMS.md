# LuminusOS workstreams

This file summarizes the current public technical work. User-specific device records, workstation paths, private repository details, and headset captures belong in the local-only fork.md file and are not part of this repository.

## Base project

- Android 14 / LineageOS 21 Quest 2 products and a DSU-oriented product definition are present. The full source-built GSI has not been built end to end.
- The device tree references Meta's Quest 2 kernel at commit dba8278b20c9b22d8e90db5ce03825fb6238e4d2. Kernel source and vendor-module compatibility work are documented, but this kernel has not been booted as the LuminusOS GSI kernel.
- The base project records a one-shot DSU and temporary RAM-boot path, 6DoF head tracking through user-provided stock runtime components, gaze/key input, and up to four movable app windows. This LuminusOS copy has not been built or verified on a headset.
- Android product definitions, compatibility shims, OpenXR shell code, boot tooling, tracking diagnostics, and safety runbooks remain in the source tree.

## Luminus Home and environment

- The default shell route now presents the original Luminus Home dashboard and dock. Installed app names and icons come from PackageManager; the repository includes no copied game art.
- Recent launches are remembered locally by the shell. App launches still use the existing VirtualDisplay window manager; immersive app handoff is not implemented.
- FlatXr includes an optional texture-free room with finite wall/floor intersections and stereo head-motion parallax. It is source-only and has not been compiled or viewed on a headset.
- Legacy v71 panels and their optional assets remain available through a labeled compatibility route when user-supplied runtime components are present.

## Tracking and platform work

- Touch controller tracking is not working. Guarded CMS and OVRRemoteService bring-up, OpenXR action sets, and controller poses remain incomplete.
- Hand tracking is blocked because the current runtime path does not start the tracker or deliver hand frames.
- Wi-Fi/Bluetooth bring-up is partial. Authentication and attestation must use genuine platform paths; spoofing and bypasses are out of scope.
- Some legacy boot profiles request permissive SELinux for development. The source is not secure daily-use firmware.

## Safe development path

Use one-shot DSU and a temporary fastboot RAM boot only. Never flash test images to permanent partitions, write misc/RPMB/persist/modem partitions, relock the bootloader, spoof identity, or fake controller state. Follow the CMS firmware-update guard and v71 Settings compatibility steps in AGENTS.md before any authorized headset session.

See README.md for the current status table, ROADMAP.md for planned work, ANDROID_BUILD.md for the source-build guide, XR_BRINGUP.md for runtime setup, CONTROLLER_TRACKING_PLAN.md for controller work, and XR_SHELL.md for the shell and environment architecture.

No tests, builds, or device commands have been run for this LuminusOS snapshot.