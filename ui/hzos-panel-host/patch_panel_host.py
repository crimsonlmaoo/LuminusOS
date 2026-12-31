#!/usr/bin/env python3
"""Compatibility patches that let HZOS Shell host the v71 panel services.

Every edit applies to a *local copy* of a pinned v71 APK. Sizes of dex code items never change;
each edit first checks the instructions it replaces and stops if they differ.

Caller check
    v71's PanelService only accepts messages from package com.oculus.vrshell signed by Meta.
    HZOS Shell is neither. The check is skipped in bytecode and replaced in the manifest by
    android:permission="org.hzos.permission.HOST_V71_PANEL" on the panel services. HZOS Shell
    defines that permission with protectionLevel="signature", so Android itself still refuses
    every app that is not signed with the same key.

vrdevice stub (SettingsPanelApp only, optional)
    VrApiManager waits forever for the "vrdevice" Binder service. Quick settings reads the display
    brightness while binding its layout, so without that service its main thread never returns.
    The calls are replaced by fixed values. Build with --keep-vrdevice once the service runs.

Link broker stub (SettingsPanelApp only, optional)
    libairlinkjni.so calls abort() when the XRSP Link broker is missing, and Quick settings registers
    two Link observers while it is being created. The JNI entry points of that library now report
    "nothing connected" instead of looking for the broker. Build with --keep-link once it runs.

One-time location reset (SettingsPanelApp only)
    On its first start SettingsService revokes the location permission of every app and turns
    location off. That needs a system signature, so the service crashes. The block is skipped.

Lock pattern wording (SettingsPanelApp only)
    The Settings home asks LockscreenService whether to write "pattern" or "passcode" on its Security
    tile and crashes because the service is missing. LockscreenManagerHelper.shouldUseLockPattern
    now takes its own "no lock is set" branch. The lock status query itself, and the
    re-authentication and app lock checks that use it, are unchanged.

Unknown Sources tab (LibraryPanelApp only)
    v71 ships the tab behind a DeviceConfig flag whose bundled default is off. The local default is
    set to on, because it is the part of the v71 Library that lists apps installed without an
    account.

No account, token, attestation, lock status or authentication code is touched.
"""
from __future__ import annotations

import hashlib
import pathlib
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "v71-port"))
import dex_patch  # noqa: E402
import patch_vrshell_manifest as axml  # noqa: E402

HOST_PERMISSION = "org.hzos.permission.HOST_V71_PANEL"
ATTR_PERMISSION_ID = 0x01010006
PARAMS_DEFAULTS = "assets/params_default.txt"
UNKNOWN_SOURCES_FLAG = "oculus_systemux:vr_library_unknown_sources_tab_public_enabled"

PANEL_SERVICE = "Lcom/oculus/vrshell/panelservice/PanelService;"
SHELL_HANDLER = "Lcom/oculus/vrshell/panelservice/ShellMessageHelper$ShellMessageHandler;"
VR_API_MANAGER = "Lcom/oculus/os/VrApiManager;"
BRIGHTNESS_PERCENT = 50

_SETTINGS = "Lcom/oculus/panelapp/settings/"
_BRIGHTNESS = _SETTINGS + "components/SettingsDisplayBrightnessSection"
_DISPLAY = _SETTINGS + "sections/SettingsDisplaySection$Companion"
_QUICK = "Lcom/oculus/panelapp/quicksettings/QuickSettingsViewModel;"
# (class, method, descriptor filter, pc of the invoke-virtual, VrApiManager method)
VRDEVICE_CALLS = (
    (_SETTINGS + "service/SettingsService;", "lambda$setupDisplaySettingsItems$249",
     "()Ljava/lang/Integer;", 0x04, "getDisplayBrightness"),
    (_SETTINGS + "service/SettingsService;", "lambda$setupDisplaySettingsItems$250",
     "(Ljava/lang/Integer;)V", 0x0A, "setDisplayBrightness"),
    (_BRIGHTNESS + ";", "<init>", "", 0xC4, "getDisplayBrightness"),
    (_BRIGHTNESS + ";", "updateDisplaySlider", "", 0x42, "getDisplayBrightness"),
    (_BRIGHTNESS + "$getDisplayBrightnessSlider$sliderActionTypeBuilder$2;", "onRelease", "(I)V",
     0x06, "setDisplayBrightness"),
    (_BRIGHTNESS + "$getDisplayBrightnessSlider$sliderActionTypeBuilder$1;", "onValueChange", "(IZ)V",
     0x08, "setDisplayBrightness"),
    (_DISPLAY + "$getDisplayBrightnessSlider$1;", "onValueChange", "(IZ)V", 0x08, "setDisplayBrightness"),
    (_DISPLAY + "$getDisplayBrightnessSlider$2;", "onRelease", "(I)V", 0x06, "setDisplayBrightness"),
    (_DISPLAY + ";", "getDisplayBrightness", "()I", 0x04, "getDisplayBrightness"),
    ("Lcom/oculus/vrshell/util/DeviceProperties$RateProvider;", "getRate", "()[I",
     0x04, "getSupportedDisplayRefreshRates"),
    (_QUICK, "getBrightness", "()I", 0x04, "getDisplayBrightness"),
    (_QUICK, "onBrightnessProgressChanged", "(I)V", 0x21, "setDisplayBrightness"),
)

LINK_LIBRARY = "lib/arm64-v8a/libairlinkjni.so"
LINK_LIBRARY_SHA256 = "79be9f36dfb9ab129cecb93fed8d6c5eef506c393ba557f8d95042cc5c25370f"
LINK_SYMBOL_PREFIX = "Java_com_oculus_xrsp_OculusLink_"
# JNI entry points that abort without the broker: name -> (address, size). The addresses are also
# file offsets, because the library's code segment starts at 0. shouldShowOculusLinkButton and
# isOculusLinkBasicSessionConnected already return false without a broker and are left alone.
LINK_ENTRY_POINTS = {
    "registerOculusLinkBasicSessionConnectedObserver": (0x54A0, 12),
    "registerShouldShowOculusLinkButtonObserver": (0x54AC, 12),
    "unregisterOculusLinkObserver": (0x54B8, 8),
    "setAirlinkEnabled": (0x54C0, 8),
    "setAirlinkCounterpart": (0x54C8, 12),
    "forgetAirlinkCounterpart": (0x54D4, 4),
    "setAirlinkEnabledSecured": (0x54D8, 20),
    "setAirlinkCounterpartNameSecured": (0x54EC, 20),
    "forgetAirlinkCounterpartNameSecured": (0x5500, 12),
    "startAirlinkPairingSecured": (0x550C, 12),
    "setAirlinkPairingResultSecured": (0x5518, 20),
    "registerPairingStateObserver": (0x552C, 8),
    "unregisterPairingStateObserver": (0x5534, 8),
    "getPairingState": (0x553C, 4),
    "getPairedCertFingerprint": (0x5540, 4),
    "getPairingCode": (0x5544, 4),
    "getPairingName": (0x5548, 4),
    "getHostNetworkAdapterType": (0x554C, 4),
    "getRTTNs": (0x5550, 4),
    "calculateRTT": (0x5554, 4),
    "registerOafBroadcastListener": (0x5558, 8),
    "unregisterOafBroadcastListener": (0x5560, 8),
    "sendOafCommand": (0x5568, 36),
}
_RETURN_ZERO = (0xAA1F03E0, 0xD65F03C0)  # mov x0, xzr ; ret
# return env->NewStringUTF("")
_RETURN_EMPTY_STRING = (0x10000081,  # adr x1, #16
                        0xF9400010,  # ldr x16, [x0]
                        0xF9429E10,  # ldr x16, [x16, #0x538]
                        0xD61F0200,  # br x16
                        0)

SETTINGS_SERVICE = _SETTINGS + "service/SettingsService;"
LOCKSCREEN_HELPER = "Lcom/oculus/common/appsutil/LockscreenManagerHelper;"


class PatchError(RuntimeError):
    pass


def _insns(dex: dex_patch.Dex, cls: str, name: str, proto: str) -> int:
    """File offset of the first instruction of one method."""
    hits = [hit for hit in dex.find_methods(cls, name, proto) if hit[3]]
    if len(hits) != 1:
        raise PatchError(f"expected one {cls}->{name}{proto}, found {len(hits)}")
    return hits[0][3] + 16


def _units(blob: bytes | bytearray, at: int, count: int) -> tuple[int, ...]:
    return struct.unpack_from(f"<{count}H", blob, at)


def _put(blob: bytearray, at: int, *units: int) -> None:
    struct.pack_into(f"<{len(units)}H", blob, at, *units)


def _invoked(dex: dex_patch.Dex, blob: bytes | bytearray, at: int) -> str:
    cls, name, _ret, _params = dex.method(_units(blob, at, 2)[1])
    return f"{cls}->{name}"


def skip_library_caller_check(blob: bytearray) -> str:
    """verifyVrShellUID(int) returns an error text, or null when the caller is accepted."""
    at = _insns(dex_patch.Dex(bytes(blob)), PANEL_SERVICE, "verifyVrShellUID", "(I)Ljava/lang/String;")
    # iget-object v0, v9, PanelService.mPanelAppClient ; if-eqz v0
    if _units(blob, at, 1)[0] != 0x9054 or _units(blob, at + 4, 1)[0] != 0x0038:
        raise PatchError("PanelService.verifyVrShellUID does not start as expected (already patched?)")
    _put(blob, at, 0x0012, 0x0011)  # const/4 v0, 0 ; return-object v0
    return "PanelService.verifyVrShellUID: return null"


def skip_settings_caller_check(blob: bytearray) -> str:
    """In SettingsPanelApp the check is inlined into the message handler; jump over it."""
    dex = dex_patch.Dex(bytes(blob))
    at = _insns(dex, SHELL_HANDLER, "sendMessageAtTime", "(Landroid/os/Message;J)Z")
    check, accept = 0x35, 0x1A4
    # iget-object v0, v0, PanelService.mPanelAppClient ; if-eqz v0
    if _units(blob, at + check * 2, 1)[0] != 0x0054 or _units(blob, at + (check + 2) * 2, 1)[0] != 0x0038:
        raise PatchError("inlined caller check is not where expected (already patched?)")
    target = at + accept * 2
    if blob[target] != 0x6F or _invoked(dex, blob, target) != "Landroid/os/Handler;->sendMessageAtTime":
        raise PatchError("accept branch does not call Handler.sendMessageAtTime")
    _put(blob, at + check * 2, 0x0029, accept - check)  # goto/16 accept
    return "ShellMessageHandler.sendMessageAtTime: skip the inlined caller check"


def stub_vrdevice_calls(blob: bytearray) -> list[str]:
    dex = dex_patch.Dex(bytes(blob))
    done = []
    for cls, name, proto, pc, callee in VRDEVICE_CALLS:
        at = _insns(dex, cls, name, proto) + pc * 2
        if blob[at] != 0x6E or _invoked(dex, blob, at) != f"{VR_API_MANAGER}->{callee}":
            raise PatchError(f"{cls}->{name} pc {pc:#x} does not call VrApiManager.{callee}")
        if callee == "setDisplayBrightness":
            _put(blob, at, 0, 0, 0)
        else:
            move = _units(blob, at + 6, 1)[0]
            register = move >> 8
            expected = 0x0C if callee == "getSupportedDisplayRefreshRates" else 0x0A
            if move & 0xFF != expected or register > 15:
                raise PatchError(f"{cls}->{name}: unexpected move-result {move:#06x}")
            if expected == 0x0C:
                _put(blob, at, 0x0012 | register << 8, 0, 0, 0)  # const/4 vN, null; the caller handles null
            else:
                _put(blob, at, 0x0013 | register << 8, BRIGHTNESS_PERCENT, 0, 0)  # const/16 vN, 50
        done.append(f"{cls[1:-1].rsplit('/', 1)[-1]}.{name}: {callee} stubbed")
    return done


def skip_location_reset(blob: bytearray) -> str:
    dex = dex_patch.Dex(bytes(blob))
    at = _insns(dex, SETTINGS_SERVICE, "onCreate", "()V") + 0x1020 * 2
    units = _units(blob, at, 8)
    # const-string v4 ; invoke-static getPrefStoreBoolean ; move-result v0 ; if-nez v0, +0x20
    if (units[0] != 0x041A or dex.string(units[1]) != "location_permission_has_been_reset"
            or _invoked(dex, blob, at + 4) != f"{SETTINGS_SERVICE}->getPrefStoreBoolean"
            or units[5:] != (0x000A, 0x0039, 0x0020)):
        raise PatchError("SettingsService.onCreate: location reset is not where expected (already patched?)")
    _put(blob, at + 12, 0x0029)  # goto/16 +0x20
    return "SettingsService.onCreate: skip the one-time location reset for all apps"


def assume_no_lock_pattern(blob: bytearray) -> str:
    dex = dex_patch.Dex(bytes(blob))
    at = _insns(dex, LOCKSCREEN_HELPER, "shouldUseLockPattern", "(Landroid/content/Context;)Z")
    # invoke-static getLockStatus ; move-result v0 ; if-lez v0
    if (blob[at] != 0x71 or _invoked(dex, blob, at) != f"{LOCKSCREEN_HELPER}->getLockStatus"
            or _units(blob, at + 6, 2) != (0x000A, 0x003D)):
        raise PatchError("shouldUseLockPattern does not start as expected (already patched?)")
    target = at + 0x23 * 2
    if blob[target] != 0x71 or blob[target - 2] != 0x0F:
        raise PatchError("shouldUseLockPattern: the no-lock branch is not where expected")
    _put(blob, at, 0x0112, 0x2228, 0, 0)  # const/4 v1, 0 ; goto +0x22
    return "LockscreenManagerHelper.shouldUseLockPattern: take the no-lock branch"


def stub_link_library(blob: bytes) -> bytes:
    """Every entry in LINK_ENTRY_POINTS returns 0, null or false; getPairingState returns ""."""
    if hashlib.sha256(blob).hexdigest() != LINK_LIBRARY_SHA256:
        raise PatchError(f"{LINK_LIBRARY} is not the pinned v71 build (already patched?)")
    out = bytearray(blob)
    shared = LINK_ENTRY_POINTS["sendOafCommand"][0]
    empty_string = shared + 4 * len(_RETURN_ZERO)
    struct.pack_into(f"<{len(_RETURN_EMPTY_STRING)}I", out, empty_string, *_RETURN_EMPTY_STRING)
    for name, (address, size) in LINK_ENTRY_POINTS.items():
        if size >= 8:
            struct.pack_into("<2I", out, address, *_RETURN_ZERO)
        else:
            # AirlinkUtils calls equals() on the pairing state without a null check.
            target = empty_string if name == "getPairingState" else shared
            struct.pack_into("<I", out, address, 0x14000000 | (target - address) // 4)  # b target
    return bytes(out)


def enable_unknown_sources(params: bytes) -> bytes:
    text = params.decode("ascii")
    if UNKNOWN_SOURCES_FLAG in text:
        raise PatchError("bundled defaults already mention the Unknown Sources tab")
    if "DeviceConfig,params_default.txt,V1\n" not in text or not text.endswith("\n"):
        raise PatchError("unexpected params_default.txt layout")
    return (text + UNKNOWN_SOURCES_FLAG + "=true\n").encode("ascii")


LOCAL_LIBRARY_PROVIDER = "com.oculus.panelapp.library.hosted.LocalLibraryProvider"
LOCAL_LIBRARY_AUTHORITY = "com.oculus.ocms.library"


def add_local_library_provider(manifest: bytes) -> bytes:
    """Install the local PackageManager-backed OCMS compatibility provider."""
    strings, pool_size = axml.parse_string_pool(manifest, 8)
    resmap = 8 + pool_size
    _kind, header, map_size = struct.unpack_from("<HHI", manifest, resmap)
    if _kind != 0x0180 or header != 8:
        raise PatchError("Library manifest has no standard resource map")
    ids = struct.unpack_from(f"<{(map_size - header) // 4}I", manifest, resmap + header)
    try:
        name_index = strings.index("name")
        authorities_index = strings.index("authorities")
        exported_index = strings.index("exported")
        provider_index = strings.index("provider")
        namespace_index = strings.index(axml.ANDROID_NS_URI)
    except ValueError as error:
        raise PatchError("Library manifest is missing provider attributes") from error
    expected = {"name": 0x01010003, "authorities": 0x01010018, "exported": 0x01010010}
    for name, resource_id in expected.items():
        index = strings.index(name)
        if index >= len(ids) or ids[index] != resource_id:
            raise PatchError(f"unexpected android:{name} resource id in Library manifest")

    def add(value: str) -> int:
        if value in strings:
            return strings.index(value)
        strings.append(value)
        return len(strings) - 1

    class_index = add(LOCAL_LIBRARY_PROVIDER)
    authority_value = add(LOCAL_LIBRARY_AUTHORITY)
    false_value = add("false")
    pool = axml.build_pool(strings)
    nodes = bytearray(manifest[resmap + map_size:])
    pos = 0
    application_start = None
    while pos < len(nodes):
        chunk_type, _chunk_header, chunk_size = struct.unpack_from("<HHI", nodes, pos)
        if chunk_type == 0x0102 and strings[struct.unpack_from("<I", nodes, pos + 20)[0]] == "application":
            application_start = pos
            break
        pos += chunk_size
    if application_start is None:
        raise PatchError("Library manifest has no <application> element")
    app_size = struct.unpack_from("<I", nodes, application_start + 4)[0]
    app_line = struct.unpack_from("<I", nodes, application_start + 8)[0]
    body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, provider_index, 20, 20, 3, 0, 0, 0)
    body += axml.make_attr(namespace_index, name_index, class_index, 0x03, class_index)
    body += axml.make_attr(namespace_index, authorities_index, authority_value, 0x03, authority_value)
    body += axml.make_attr(namespace_index, exported_index, false_value, 0x12, 0)
    start = struct.pack("<HHIII", 0x0102, 16, 16 + len(body), app_line, 0xFFFFFFFF) + body
    end = struct.pack("<HHIIIII", 0x0103, 16, 24, app_line, 0xFFFFFFFF, 0xFFFFFFFF, provider_index)
    at = application_start + app_size
    updated_nodes = bytes(nodes[:at]) + start + end + bytes(nodes[at:])
    out = struct.pack("<HHI", 0x0003, 8, 8 + len(pool) + map_size + len(updated_nodes))
    return out + pool + manifest[resmap:resmap + map_size] + updated_nodes


def _method_index(dex: dex_patch.Dex, owner: str, name: str, proto: str) -> int:
    method_count = struct.unpack_from("<I", dex.data, 88)[0]
    hits = []
    for index in range(method_count):
        cls, method_name, result, params = dex.method(index)
        if cls == owner and method_name == name and "(" + "".join(params) + ")" + result == proto:
            hits.append(index)
    if len(hits) != 1:
        raise PatchError(f"expected one DEX method ref {owner}->{name}{proto}, found {len(hits)}")
    return hits[0]


def _instruction_width(units: tuple[int, ...], pc: int) -> int:
    unit = units[pc]
    opcode = unit & 0xFF
    if opcode == 0x00:
        if unit == 0x0100:
            return 4 + 2 * units[pc + 1]
        if unit == 0x0200:
            return 2 + 4 * units[pc + 1]
        if unit == 0x0300:
            element_width = units[pc + 1]
            element_count = units[pc + 2] | units[pc + 3] << 16
            return 4 + (element_width * element_count + 1) // 2
        return 1
    if opcode in (0x02, 0x05, 0x08, 0x13, 0x15, 0x16, 0x1A, 0x1C, 0x1F, 0x20,
                  0x22, 0x23, 0x29, 0x2D, 0x2E, 0x2F, 0x30, 0x31,
                  *range(0x32, 0x3E), *range(0x44, 0x6E), *range(0x90, 0xB0),
                  *range(0xD0, 0xE3), 0xFE, 0xFF):
        return 2
    if opcode in (0x03, 0x06, 0x09, 0x14, 0x17, 0x1B, 0x24, 0x25, 0x26, 0x2A, 0x2B, 0x2C,
                  *range(0x6E, 0x73), *range(0x74, 0x79), 0xFC, 0xFD):
        return 3
    if opcode in (0x18,):
        return 5
    if opcode in (0xFA, 0xFB):
        return 4
    return 1


def _invoke_sites(dex: dex_patch.Dex, caller: tuple[str, str, str], target_index: int) -> list[tuple[int, int]]:
    owner, name, proto = caller
    methods = dex.find_methods(owner, name, proto)
    if len(methods) != 1 or not methods[0][3]:
        raise PatchError(f"expected one code body for {owner}->{name}{proto}")
    code_off = methods[0][3]
    count = struct.unpack_from("<I", dex.data, code_off + 12)[0]
    units = struct.unpack_from(f"<{count}H", dex.data, code_off + 16)
    found = []
    pc = 0
    while pc < count:
        opcode = units[pc] & 0xFF
        if opcode in (0x71, 0x77) and units[pc + 1] == target_index:
            found.append((code_off + 16 + pc * 2, opcode))
        pc += _instruction_width(units, pc)
    return found


def skip_unknown_sources_ocms_dedupe(blob: bytearray) -> str:
    """Keep Unknown Sources on PackageManager while Apps uses the local OCMS fallback."""
    dex = dex_patch.Dex(bytes(blob))
    caller = ("Lcom/oculus/vrshell/util/unknownsources/UnknownSourcesUtil$Companion;",
              "getUnknownSources", "(Landroid/content/Context;)Ljava/util/ArrayList;")
    original = _method_index(dex, "Lcom/oculus/vrshell/util/library/LibraryApiUtil;",
                             "getApplicationsBlocking", "(Landroid/content/Context;)Ljava/util/List;")
    replacement = _method_index(dex, "Ljava/util/Collections;", "emptyList", "()Ljava/util/List;")
    sites = _invoke_sites(dex, caller, original)
    if len(sites) != 1:
        raise PatchError(f"expected one OCMS list lookup in UnknownSourcesUtil, found {len(sites)}")
    at, opcode = sites[0]
    if opcode == 0x71:
        registers = (struct.unpack_from("<H", blob, at)[0] >> 12) & 0x0F
        if registers != 1:
            raise PatchError("UnknownSourcesUtil's OCMS query has an unexpected argument count")
        struct.pack_into("<HHH", blob, at, 0x0071, replacement, 0)
    else:
        registers = (struct.unpack_from("<H", blob, at)[0] >> 8) & 0xFF
        if registers != 1:
            raise PatchError("UnknownSourcesUtil's OCMS range query has an unexpected argument count")
        struct.pack_into("<HHH", blob, at, 0x0077, replacement, 0)
    return "UnknownSourcesUtil: preserve PackageManager results with local OCMS fallback"


def require_host_permission(manifest: bytes, services: tuple[str, ...]) -> bytes:
    """Set android:permission=HOST_PERMISSION on the named <service> elements."""
    strings, pool_size = axml.parse_string_pool(manifest, 8)
    resmap = 8 + pool_size
    _type, header, map_size = struct.unpack_from("<HHI", manifest, resmap)
    ids = struct.unpack_from(f"<{(map_size - header) // 4}I", manifest, resmap + header)
    if ATTR_PERMISSION_ID not in ids:
        raise PatchError("android:permission is not in the manifest resource map")
    permission_attr = ids.index(ATTR_PERMISSION_ID)
    ns = strings.index(axml.ANDROID_NS_URI)
    strings.append(HOST_PERMISSION)
    value = len(strings) - 1

    out, pos, patched = bytearray(), resmap + map_size, set()
    while pos < len(manifest):
        kind, _hs, size = struct.unpack_from("<HHI", manifest, pos)
        chunk = bytearray(manifest[pos:pos + size])
        if kind == 0x0102 and strings[struct.unpack_from("<I", chunk, 20)[0]] == "service":
            count = struct.unpack_from("<H", chunk, 28)[0]
            attrs = [struct.unpack_from("<III", chunk, 36 + 20 * i) for i in range(count)]
            named = {ids[attr[1]]: attr[2] for attr in attrs if attr[1] < len(ids)}
            name = strings[named[axml.ATTR_NAME_ID]]
            if name in services:
                if ATTR_PERMISSION_ID in named:
                    raise PatchError(f"{name} already has android:permission")
                # Attributes are sorted by resource id.
                index = sum(1 for attr in attrs if attr[1] < len(ids) and ids[attr[1]] < ATTR_PERMISSION_ID)
                insert = 36 + 20 * index
                chunk[insert:insert] = axml.make_attr(ns, permission_attr, value, 0x03, value)
                struct.pack_into("<I", chunk, 4, len(chunk))
                struct.pack_into("<H", chunk, 28, count + 1)
                for field in (30, 32, 34):  # idIndex, classIndex, styleIndex (1-based, 0 = none)
                    current = struct.unpack_from("<H", chunk, field)[0]
                    if current > index:
                        struct.pack_into("<H", chunk, field, current + 1)
                patched.add(name)
        out += chunk
        pos += size
    if patched != set(services):
        raise PatchError(f"services not found in manifest: {sorted(set(services) - patched)}")
    body = axml.build_pool(strings) + manifest[resmap:resmap + map_size] + bytes(out)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(body)) + body
