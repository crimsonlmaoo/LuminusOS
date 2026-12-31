# HZOS boot shim

A small static program that runs as `/init` in the boot ramdisk. It adapts the stock vendor files to an
AOSP system while the stock first-stage init boots, and then gets out of the way. It replaces the
wrapper in `src/wrapper/`, which stays untouched as the working reference.

**Status:** tested in Linux namespaces against a fake first-stage init. Never run on a headset.

## What happens at boot

1. The kernel starts `/init`, the shim, as PID 1.
2. It reads `/etc/hzos/boot.cfg` and `/etc/hzos/overlay.cfg` and opens the payload files. The ramdisk is
   deleted later, so this has to happen first.
3. It forks a worker, which attaches to PID 1 with `ptrace`.
4. PID 1 executes `/init.real`, the stock first-stage init. It mounts the partitions, switches root and
   executes `/system/bin/init`.
5. The kernel stops PID 1 at that exec. The worker checks which device the new root is on, applies the
   overlay with bind mounts and detaches. PID 1 continues with SELinux setup and reads the changed files.

The legacy wrapper polled for the new root instead. A log of v121 shows its last bind mount 17 ms before
init opened the SELinux policy, so a slower boot could have lost that race. `handoff=poll` still selects
the old method, and the shim falls back to it if `ptrace` fails.

**It fails open.** A bad setting, a failed operation, a timeout or a crash of the worker is logged, and
the boot continues with whatever was applied. If the worker dies, the kernel releases PID 1.

**It leaves Meta's system alone.** The overlay is only applied if the root file system is on a
device-mapper device listed in `target_dm`, by default `system_gsi`. Without an active DSU the same image
boots stock Horizon OS unchanged.

## Settings

In `/etc/hzos/boot.cfg`, or on the kernel command line as `androidboot.hzos.<key>=<value>`, which wins.

| Key | Values | Default | Effect |
|---|---|---|---|
| `enabled` | `0`, `1` | `1` | `0` skips the overlay |
| `handoff` | `trace`, `poll` | `trace` | See above |
| `target_dm` | names, comma separated | `system_gsi` | Root devices that get the overlay. `*` is for tests only. |
| `overlay_timeout_ms` | number | `20000` | Give up after this time, rounded up to seconds |
| `deadman_sec` | number | `0` (off) | Reboot unless `/dev/hzos/boot_ok` exists by then |
| `sensors` | `stock`, `shim`, `stub` | `stock` | Stock HAL as is, with the preloaded libraries it needs, or replaced by no sensors |
| `tracking` | `0`, `1` | `1` | `0` removes `trackingservice` |
| `vendor_wifi` | `0`, `1` | `1` | `0` removes the Oculus Wi-Fi HAL |
| `wifi_feature` | `0`, `1` | `0` | Declare `android.hardware.wifi` and `android.hardware.wifi.direct` (GSI only) |
| `vendor_policy` | `stock`, `compat` | `stock` | `compat` uses patched vendor SELinux CIL files |
| `vendor_fixups` | `0`, `1` | `1` | Zygote, SurfaceFlinger, BoringSSL and adbd init fixes |
| `apex_helper` | `0`, `1` | `0` | Legacy flattened-APEX helper (GSI only). HZOS images have regular `.apex` files. |
| `data` | `stock`, `plain` | `stock` | `plain` removes encryption from the fstab line for `/data`. Bring-up only, untested. |
| `bootanim` | `0`, `1` | `0` | Dual-eye boot animation (GSI only) |

The profiles in [`../profiles`](../profiles) set their own values. These combinations have a precedent on
hardware, with the legacy wrapper:

| Settings | Legacy image |
|---|---|
| `sensors=stub tracking=0 vendor_wifi=0` | v130, the default of both profiles |
| `sensors=shim tracking=1 vendor_wifi=0` | v134, the only one with tracking |

`deadman_sec` needs [`hzos-boot-ok.rc`](hzos-boot-ok.rc) in the system image. Without it, the headset also
reboots after a successful boot.

## Overlay file

One operation per line. `?` in front makes a missing target or a missing match acceptable.

| Operation | Effect |
|---|---|
| `bind <payload> <target>` | Replace a file |
| `bind-dir <source> <target>` | Bind one directory of the new root over another |
| `stage <payload> </dev/path> <mode>` | Place a file in `/dev` |
| `drop-service <rc> <service>` | Remove a service from an init file |
| `service-option <rc> <service> <option>` | Add an option to a service |
| `drop-lines <file> <text>` | Remove the lines that contain the text |
| `replace <file> <text> => <text>` | Replace every occurrence |
| `insert-after <file> <text> => <line>` | Add a line after the first line that contains the text |

A `[key=value ...]` line limits what follows to boots with those settings. `[]` ends it. Edited files keep
their mode and owner. An edit that matches nothing is an error, so that a changed vendor file shows up in
the log.

## Logs

Every event is one line in the kernel log:

```
hzos-init: overlay.op line=12 op=drop-service target=/odm/etc/init/odm.trackingservice.rc result=ok errno=0
hzos-init: overlay.done result=applied root_dm=system_gsi ok=13 skipped=0 failed=0
```

`line` counts in the assembled `/etc/hzos/overlay.cfg`; print it with
`bootimg.py cat IMAGE etc/hzos/overlay.cfg`. After the boot, `/dev/hzos/status` has the result and the
settings in effect.

## Build and test

```powershell
python -u -X utf8 boot\init\build.py                      # artifacts\boot\init\hzos-init
$env:HZOS_WSL_TESTS = '1'                                  # lets the tests start WSL
python -u -X utf8 -m unittest discover -s boot\init\tests
```

`build.py` rejects a binary that would not start: wrong architecture, dynamically linked, or a `PT_TLS`
segment aligned to less than 64 bytes. The legacy build had to patch that alignment. Targeting API level
29 makes the NDK produce it.

The tests need Linux user namespaces and no root. They run the shim as PID 1 with both handoff methods and
all profiles, and cover the timeout, the deadman timer, bad input and the device check.

## Known limits

- **Permissive SELinux only.** Bound files are labelled `tmpfs`, and the stock kernel has no
  `CONFIG_TMPFS_XATTR` that would let the shim label them. An enforcing build has to carry these changes
  in its own partitions.
- The patched `trackingservice` and `libfmq.so` come from the v134 image. Its helper programs
  (`q2gazepose`, `q2volclick` and the post-boot script that wakes tracking) are not part of the shim.
