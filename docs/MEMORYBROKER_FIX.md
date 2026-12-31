# MemoryBroker HEAD/HAND tracker access fix

## Finding

The reported `EX_SECURITY: missing runtime permission(s)` is the service's label for a rejected shared-memory allocation. It does not identify a missing Android manifest permission.

For `HEAD_TRACKER` (type 11) and `HAND_TRACKER` (type 8), the permission-name switch has no entries: its `w0 > 7` branch returns an empty vector. FlatXr already requests and receives the known background tracking permissions, and adding another `uses-permission` does not affect this path.

The service matches the requested `SharedMemoryType` against the registered region at `0x18560`. The allocation then passes through the same access gate for both type values. Access succeeds if any of these inputs allow it:

```text
0x10f88  ldrb  w8, [x22, #0x48]       ; client access state
0x10f8c  cbnz  w8, 0x10e34            ; allow if access state is true
0x10f90  tbnz  w24, #0, 0x10e34       ; otherwise allow if AppOps state is true
0x10f94-0x10fc8                       ; otherwise allow if client UID [x22 + 0x20]
                                      ; is present in the broker UID tree
```

If the access byte and AppOps bit are false and the client UID is absent from that tree, the function returns an empty allocation through `0x110ac` to `0x11050`. The host at `0x15f40` turns the empty result into status `1`, reason `1` (`0x15fe4`, then `0x1620c`). `MemoryBrokerService::getSharedMemoryFileDescriptor` maps status `1` / reason `1` to the string at `0x9ffb`, "missing runtime permission(s)" (`0x18818`-`0x18914`). The access byte is called `Client::hasAccess` in current staging notes; the library is stripped, so that field name is an interpretation of the adjacent code.

The existing patch at `0x184ac` only disables `TrackingApiSuppressor::allows()` throttling. It gets past that check but leaves this allocation access gate intact.

## Patch

Required instruction patch for the existing `libmemorybroker.so` patch set:

| File offset | Expected original bytes | Replacement bytes | Effect |
| --- | --- | --- | --- |
| `0x10f8c` | `48 f5 ff 35` | `aa ff ff 17` | Replaces `cbnz w8, 0x10e34` with `b 0x10e34`. |

The new branch takes the same allocation path used when any access check succeeds. That path duplicates the broker's registered allocation FD and fills the output allocation metadata. It keeps region lookup, FD duplication, and result construction in the library's original code; it does not create an FD, size, or region. The patch bypasses the access byte, AppOps, and UID-tree gates for all requests through this allocator, so it is broader than a FlatXr-only grant and belongs only in the HZOS image's intended trusted-client environment.

Keep the existing suppressor patch as a separate instruction patch:

| File offset | Expected original bytes | Replacement bytes | Effect |
| --- | --- | --- | --- |
| `0x184ac` | `00 03 00 36` | `1f 20 03 d5` | NOPs the `tbz` that returns "request throttled." |

Both offsets are file offsets as well as virtual addresses: the ELF `.text` section has matching file offset and virtual address `0xe000`. The `0x10f8c` change replaces one aligned 4-byte AArch64 instruction. The original conditional branch and replacement unconditional branch both target `0x10e34`; no code is inserted or removed, and the target is the existing successful FD/metadata-fill path.

## Offline verification

`xr/tools/mb_analysis/verify_memorybroker_patch.py` validates the ELF64/AArch64 identity, expected instruction bytes, and branch target. It writes a patched copy and never edits the input. The supplied original v2.10 analysis copy has SHA-256 `62565f02fde31c681c06cd8f9ff1975792f33f9162c8b922fa44a4346d6613f8`.

```powershell
$out = Join-Path $env:TEMP ("libmemorybroker.mbfix-" + [guid]::NewGuid().ToString("N") + ".so")
python xr/tools/mb_analysis/verify_memorybroker_patch.py --input <LOCAL_USER_PROFILE>\AppData\Local\Temp\opencode\hzos_device_test\libmemorybroker.so --output $out
python xr/tools/mb_analysis/verify_memorybroker_patch.py --input $out --check
```

NDK `llvm-objdump` before and after the patch:

```text
before: 10f8c: 35fff548  cbnz w8, 0x10e34
after:  10f8c: 17ffffaa  b    0x10e34
```

The offline check validates the binary patch structure only. It cannot confirm headset behavior.

## Uncertainty

Analysis used the supplied original v2.10 library copy. The staged binary was absent at the final filesystem check, so the rebuilt staged file still needs byte and disassembly verification before device testing. Static analysis identifies the access predicate and status mapping but cannot establish which Meta-side component sets the access byte or AppOps result at runtime. The observed root success and non-runtime app denial fit this path.
