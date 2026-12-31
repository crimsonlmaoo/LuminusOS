# MemoryBroker permission and access findings

**Status (2026-12-30):** the most likely cause of the current HEAD_TRACKER and
HAND_TRACKER denial is MemoryBroker's per-client tracking-access gate. The
exception text `missing runtime permission(s)` is a broker reason label, not
enough to identify a missing Android permission. The staged workaround at
`libmemorybroker.so` offset `0x10f8c` bypasses the gate and is the
highest-confidence offline alternative.

## What the denial means

`MemoryBrokerService::getSharedMemoryFileDescriptor` reports three distinct
reason values near `0x18818`:

| Reason value | Broker message |
| ---: | --- |
| 0 | `missing app permission(s)` |
| 1 | `missing runtime permission(s)` |
| 2 | `does not have` |

That wording alone does not identify an Android permission. The separate
`MemoryBroker::getMemoryAllocation` path checks the attached client's
`hasAccess` byte at `0x10f88`. The original instruction at `0x10f8c` branches to
the normal allocation path only when that byte is true; otherwise it checks
the process allowlist and can return no allocation. The stage patch replaces
that conditional branch with an unconditional branch to the existing success
path (`b 0x10e34`, bytes `aa ff ff 17`).

This flag is maintained by `MemoryBroker::Client::setHasAccess`. The client
starts and retests its `AppOpsManager` operations (`startOpNoThrow` at
`0xedec`, `checkOp` at `0xf064`); a failed op clears access. The
`TrackingAccessMonitor` delivers the per-process tracking-access state, while
the broker also constructs a `VrFocusMonitor`. The HZOS AOSP system server
does not provide Meta's tracking-access/focus source, so granting a permission
to FlatXR does not make this internal flag true. The phrase “missing runtime
permission(s)” is therefore not proof that Android's runtime permission
controller denied a manifest permission. AppOps are part of this flag's path,
so a permission that gates a specific AppOp could still matter; this broker
message does not identify which one.

There are two separate broker patches in the current staged image:

| Offset | Purpose | Staged bytes |
| ---: | --- | --- |
| `0x184ac` | Skip `TrackingApiSuppressor::allows` throttling | `1f 20 03 d5` (`nop`) |
| `0x10f8c` | Skip the false `Client::hasAccess` denial | `aa ff ff 17` (`b 0x10e34`) |

The first patch only gets past throttling. The second is the one that bypasses
the missing tracking-access/AppOps state and returns the allocation. Both
patches are in [`xr/stage.py`](../xr/stage.py); this investigation did not edit
that file. The offline inspector below compares the staged bytes to the
unpatched v2.10 library.

## HEAD_TRACKER and HAND_TRACKER rules

`HEAD_TRACKER` (SharedMemoryType 11) and `HAND_TRACKER` (type 8) are region
keys. They are distinct from `SharedMemorySpecifierType`, which is a separate
per-region access specifier passed through `registerSharedMemory` and
`getSharedMemoryFileDescriptor`.

The broker's host constructor establishes a specifier mask and accepts the
registration's specifier list. `MemoryBrokerHost::getMemoryAllocation`
iterates the set bits and calls a builder that accepts specifier values 0-7.
The strings embedded in that builder are:

| Specifier value | Permission checked by the v2.10 broker |
| ---: | --- |
| 0 | `horizonos.permission.USE_ANCHOR_API` |
| 1 | `android.permission.RECORD_AUDIO` |
| 2 | `horizonos.permission.ACCESS_CODEC_AVATAR` |
| 3 | `horizonos.permission.CODEC_AVATAR` |
| 4 | `horizonos.permission.EYE_TRACKING` |
| 5 | `horizonos.permission.ACCESS_ORTHOFIT_DATA` |
| 6 | `horizonos.permission.READ_ONLINE_CALIBRATION` |
| 7 | `horizonos.permission.CODEC_AVATAR_INTERNAL` |

The library also contains `horizonos.permission.FACE_TRACKING` and
`android.permission.DUMP` checks outside this 0-7 per-region builder. Neither
name is evidence of a HEAD_TRACKER or HAND_TRACKER specifier requirement.

In the host constructor's built-in defaults, type 8 starts with specifier mask
`0x10` (bit 4, `horizonos.permission.EYE_TRACKING`). Type 11 starts with mask
zero. A region registration can add specifiers to either host, so the final
HEAD_TRACKER mask depends on the value(s) supplied by trackingservice when it
registers that region. The broker's static library does not contain the
trackingservice registration value. This is why the region name by itself
cannot be translated into a complete permission list.

The access-mask check is independent of the per-client `hasAccess` check. In
the current reports, both region types fail for the app while root succeeds;
the common `hasAccess` gate is the supported explanation for the shared
failure. HAND_TRACKER also has the built-in bit-4 permission check described
above. FlatXR currently requests `com.oculus.permission.EYE_TRACKING`, but it
does not request the HorizonOS spelling used by the broker.

## Permission spelling and install-time mapping

FlatXR requests the Oculus spellings for background head/input tracking,
online calibration, and eye tracking. `HzosXrPermissions.apk` defines those
`com.oculus.permission.*` names at signature level. The offline v2.10 OTA's
`system_ext/etc/permissions/horizonos.platform.xml` contains split-permission
rules such as:

```xml
<split-permission name="com.oculus.permission.ACCESS_BACKGROUND_HEAD_TRACKING">
    <new-permission name="horizonos.permission.ACCESS_BACKGROUND_HEAD_TRACKING"/>
</split-permission>
<split-permission name="com.oculus.permission.READ_ONLINE_CALIBRATION">
    <new-permission name="horizonos.permission.READ_ONLINE_CALIBRATION"/>
</split-permission>
```

That file also maps `ACCESS_BACKGROUND_INPUT_TRACKING`, `EYE_TRACKING`,
`HAND_TRACKING`, `CODEC_AVATAR`, `CODEC_AVATAR_INTERNAL`, and `USE_ANCHOR_API`
to HorizonOS names. These are PackageManager split rules, not strings that
make the two names identical.

The current HZOS staged tree does **not** contain
`system_ext/etc/permissions/horizonos.platform.xml`, and the current
`HzosXrPermissions.apk` does not declare `horizonos.permission.EYE_TRACKING`
or `horizonos.permission.READ_ONLINE_CALIBRATION`. Therefore the stock split
rules cannot be assumed to add those HorizonOS spellings to FlatXR's request
list on this GSI. This is a real secondary permission gap, especially for the
HAND_TRACKER built-in bit 4, but it does not explain the common
`hasAccess`/tracking-monitor failure by itself.

## Ranked fixes

1. **High confidence, fixes the observed common denial:** keep the
   `0x10f8c -> 0x10e34` staged branch patch or provide an equivalent
   `TrackingAccessMonitor`/AppOps/VR-focus provider that makes
   `Client::hasAccess` true for FlatXR. The current branch patch is the
   verified offline alternative; it is broader than a permission grant because
   it skips the client access gate for every caller using this broker.

2. **Medium confidence, addresses the explicit HAND_TRACKER specifier:** add
   `horizonos.permission.EYE_TRACKING` to FlatXR's requested permissions and
   define it in the signature-permission APK using the same platform test
   certificate. Example entries:

   ```xml
   <!-- HzosXrPermissions manifest -->
   <permission android:name="horizonos.permission.EYE_TRACKING"
       android:protectionLevel="signature" />

   <!-- FlatXR manifest -->
   <uses-permission android:name="horizonos.permission.EYE_TRACKING" />
   ```

   With signature protection and the shared platform test key, PackageManager
   should grant it at install time; `pm grant` is not the right operation for
   a signature permission. Do not treat this as the fix for HEAD_TRACKER or
   the common access-monitor denial.

3. **Low confidence for the current failure:** the stock split rules also
   translate the existing background permissions to
   `horizonos.permission.ACCESS_BACKGROUND_HEAD_TRACKING` and
   `horizonos.permission.ACCESS_BACKGROUND_INPUT_TRACKING`. The staged GSI
   lacks those rules. If the policy provider expects the HorizonOS spellings,
   define and request those names directly in the same signature APK/client
   pair. The broker binary does not reference these two strings, so this will
   not replace the missing tracking-access monitor.

4. **Low confidence for HEAD_TRACKER:** if the runtime registration shows
   HEAD_TRACKER requires specifier 6, add the matching direct
   `horizonos.permission.READ_ONLINE_CALIBRATION` definition/request. FlatXR
   already asks for the `com.oculus.permission.READ_ONLINE_CALIBRATION`
   spelling, but the required split XML is absent from the staged tree. The
   exact HEAD_TRACKER registration specifier was not recovered offline, so
   this should not be added as a claimed fix yet.

No evidence in `libmemorybroker.so` supports adding `android.permission.CAMERA`
or another guessed dangerous permission. The broker does perform AppOps checks,
but those are separate from PackageManager's `pm grant` state.

## Reproduction and evidence

Run the scratch inspector from the repository root:

```powershell
python xr/tools/mb_perms/inspect_permissions.py --original <LOCAL_USER_PROFILE>\AppData\Local\Temp\opencode\hzos_device_test\libmemorybroker.so
```

The permission strings and disassembly offsets above are from the staged v2.10
`libmemorybroker.so`, `libmemorybrokerclient.so`, and AIDL stub. The split-rule
comparison is from the local v2.10 OTA extracted through
`xr/tools/ota_get.py`. This is offline analysis only; no headset or device
verification was performed by this investigation.
