# LuminusOS

**An experimental XR Android project for Meta Quest 2 (`hollywood`, Snapdragon XR2).** LuminusOS builds on a LineageOS 21 / Android 14 GSI target and a Quest 2 OpenXR compatibility layer. It is source work in progress, not an install-ready operating system.

> **Status — 2026-12-31:** the base project records a working Quest 2 DSU boot path, 6DoF head tracking through user-supplied stock runtime components, a world-locked XR shell, gaze/key interaction, and movable app windows. The full source-built GSI has not been built end to end. Touch controller tracking is not working; hand tracking is blocked. The Luminus Home and procedural room are implemented in source, but have not been built.

## Project status

| Workstream | Current state | Notes |
|---|---|---|
| Android GSI target | Source tree in progress | Android 14 / LineageOS 21 Quest 2 products and a DSU product definition exist. The complete source build has not been run. No GSI image is included. |
| Quest 2 kernel | Source and configuration prepared | Uses a pinned revision of [Meta's Quest 2 kernel](https://github.com/facebookincubator/oculus-linux-kernel). The source has built and vendor-module compatibility was checked; it has not been booted as the Luminus GSI kernel. |
| OpenXR runtime and head pose | Recorded as device-verified in the base project | Uses runtime components that the user must obtain from their own authorized Quest software. The fresh LuminusOS snapshot has not been tested. |
| XR shell and app windows | Base features recorded as device-verified; Luminus gesture change not built | World-locked panel/dock, head-tracked gaze dot, and up to four movable app windows. Volume Down is mapped in source to single-click, double-press system volume down, and hold-to-drag/scroll. |
| Luminus Home | Implemented in source; not built | Original dark dashboard with sidebar, greeting, featured app, recent apps, app grid, and a dock. It uses installed app labels/icons and no bundled game art. |
| 3D environment | Implemented in source; not compiled | Optional procedural room underlay with floor, walls, window, warm lighting, and stereo 6DoF parallax (`debug.luminus.xr.room=1`). |
| Touch controllers | Not working | Guarded CMS/OVRRemoteService hardware bring-up remains incomplete; OpenXR action sets and controller poses are not wired. |
| Hand tracking | Blocked | The runtime path currently does not start the hand tracker or deliver frames. |
| Wi-Fi / Bluetooth | Partial | Radio bring-up is incomplete. |
| Authentication / attestation | Planned | Normal, authentic account and hardware attestation paths only; no spoofing or bypass. |

These states come from the project's existing notes and are not a new hardware verification of this LuminusOS copy. **No tests, builds, or device commands have been run for this snapshot. Some legacy boot profiles still request permissive SELinux for bring-up, and exported IPC receivers still need permission hardening. The current source is not suitable as secure daily-use firmware.**

## What is already in the source tree

- Quest 2 device/product files for a LineageOS 21 / Android 14 GSI, including a DSU product target.
- Kernel configuration and build helpers pinned to the Quest 2 source revision.
- OpenXR client and Android shell code for stereo rendering, world-locked panels, gaze interaction, and freeform app windows.
- Runtime compatibility shims, tracking diagnostics, and staged startup/cleanup tools.
- Architecture notes and safety runbooks for the DSU boot path, CMS guard, and hand-tracking investigation.

The working runtime still depends on user-provided stock Quest components. Build scripts can read local OTA/runtime inputs from ignored `artifacts/`; this repository does not redistribute those components or a flashable image.

## Build direction

Start with [Android build notes](docs/ANDROID_BUILD.md), [XR bring-up](docs/XR_BRINGUP.md), [Luminus Home](docs/LUMINUS_HOME.md), [XR shell](docs/XR_SHELL.md), and the [project roadmap](docs/ROADMAP.md). Android builds need Linux or WSL2, a case-sensitive filesystem, substantial disk space, and matching user-supplied vendor inputs. Kernel work is described in [kernel/README.md](kernel/README.md).

Only one person may operate the headset. The supported development boot path is one-shot DSU plus a temporary RAM boot. Never flash a test/GSI image to a permanent partition, relock the bootloader, write `misc`/RPMB/`/persist`/modem partitions, spoof identity, or fake controller state. Before CMS loads, verify the controller firmware-update guard and disable the incompatible hosted v71 Settings package. See [AGENTS.md](AGENTS.md) and [FORK_TEMPLATE.md](FORK_TEMPLATE.md) for the complete safety invariants.

## Repository map

| Directory | Purpose |
|---|---|
| `device/`, `vendor/`, `boot/`, `kernel/` | Quest 2 target, vendor extraction/build scaffolding, and boot tooling |
| `xr/` | OpenXR client, XR window manager, runtime shims, and startup tools |
| `ui/` | Android shell and app surfaces |
| `tracking/` | Read-only tracking diagnostics and hand/controller bring-up helpers |
| `docs/` | Architecture, evidence-backed status, and runbooks |
| `artifacts/` | Ignored local inputs/outputs only; never publish device blobs or images |

## Public release and license

The public source snapshot omits local `fork.md`, device artifacts, screenshots, OTA files, APKs, shared libraries, boot/GSI images, and other binary inputs. Legacy Android package names and technical references may still say `hzos`; they remain for compatibility and are not the product name.

See [LICENSE_STATUS.md](LICENSE_STATUS.md). **No project-wide license has been selected.** Public visibility does not grant permission to reuse this code. A license decision is pending a provenance review of the mixed Android, LineageOS, Meta compatibility, and project-owned files.

