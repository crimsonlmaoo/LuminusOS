#!/usr/bin/env python3
"""Pinned v71 SystemUX compatibility edits for hosting Anytime UI in HZOS.

The only DEX change bypasses the shared Meta VrShell caller/signature verifier
in ShellMessageHandler.sendMessageAtTime. Since this handler is inherited by
all 14 PanelService subclasses in SystemUX, each corresponding exported panel
service is guarded by HZOS Shell's signature permission in the manifest.
"""
from __future__ import annotations

import pathlib
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "v71-port"))
import dex_patch  # noqa: E402
import patch_vrshell_manifest as axml  # noqa: E402

HOST_PERMISSION = "org.hzos.permission.HOST_V71_PANEL"
ATTR_PERMISSION_ID = 0x01010006
SHELL_HANDLER = "Lcom/oculus/vrshell/panelservice/ShellMessageHelper$ShellMessageHandler;"
HANDLER_METHOD = "sendMessageAtTime"
HANDLER_PROTO = "(Landroid/os/Message;J)Z"
CHECK_PC = 0x35
ACCEPT_PC = 0x19E

# These classes directly extend v71's PanelService and therefore share its
# ShellMessageHandler. Protecting all of them prevents the one DEX verifier
# bypass from opening other exported v71 panel services to arbitrary callers.
PANEL_SERVICES = (
    "com.oculus.panelapp.library.LibraryPanelService",
    "com.oculus.panelapp.auiinternalsettings.AuiInternalSettingsPanelService",
    "com.oculus.panelapp.destinationui.DestinationUiPanelService",
    "com.oculus.panelapp.bugreporter.BugReporterPanelService",
    "com.oculus.panelapp.notifications.NotificationsPanelService",
    "com.oculus.panelapp.mixedrealityobjects.MixedRealityObjectsPanelService",
    "com.oculus.panelapp.anytimeui.AnytimeUIPanelService",
    "com.oculus.panelapp.caption.CaptionPanelService",
    "com.oculus.panelapp.virtualobjects.VirtualObjectsPanelService",
    "com.oculus.panelapp.fileviewer.FileViewerPanelService",
    "com.oculus.panelapp.appmenu.AppMenuPanelService",
    "com.oculus.panelapp.controllersettings.ControllerSettingsPanelService",
    "com.oculus.panelapp.androiddialog.AndroidDialogPanelService",
    "com.oculus.panelapp.assistant.AssistantPanelService",
)
NUX_TOAST = "Lcom/oculus/panelapp/anytimeui/nux/NuxAuiToast;"
NUX_TOAST_CTOR_PROTO = "(Landroid/content/Context;Lcom/oculus/panelapp/anytimeui/AnytimeUIPanelApp;)V"
MEDIA_NOTIF_MANAGER = "Lcom/oculus/panelapp/anytimeui/bar/callbar/MediaNotificationManager;"
ANYTIME_APP = "Lcom/oculus/panelapp/anytimeui/AnytimeUIPanelApp;"


class PatchError(RuntimeError):
    pass


def _insns(dex: dex_patch.Dex, cls: str, name: str, proto: str) -> int:
    hits = [hit for hit in dex.find_methods(cls, name, proto) if hit[3]]
    if len(hits) != 1:
        raise PatchError(f"expected one {cls}->{name}{proto}, found {len(hits)}")
    return hits[0][3] + 16


def _units(blob: bytes | bytearray, at: int, count: int) -> tuple[int, ...]:
    return struct.unpack_from(f"<{count}H", blob, at)


def _invoked(dex: dex_patch.Dex, blob: bytes | bytearray, at: int) -> str:
    cls, name, _ret, _params = dex.method(_units(blob, at, 2)[1])
    return f"{cls}->{name}"


def skip_meta_caller_check(blob: bytearray) -> str:
    """Jump from the shared package/certificate check to Handler's normal path."""
    dex = dex_patch.Dex(bytes(blob))
    at = _insns(dex, SHELL_HANDLER, HANDLER_METHOD, HANDLER_PROTO)
    check = at + CHECK_PC * 2
    accept = at + ACCEPT_PC * 2
    if _units(blob, check, 1)[0] != 0x0054 or _units(blob, check + 4, 1)[0] != 0x0038:
        raise PatchError("SystemUX ShellMessageHandler caller check moved or changed")
    if _units(blob, accept, 1)[0] & 0x00FF != 0x006F or _invoked(dex, blob, accept) != "Landroid/os/Handler;->sendMessageAtTime":
        raise PatchError("SystemUX caller-check accept target is not Handler.sendMessageAtTime")
    _put = struct.pack_into
    _put("<HH", blob, check, 0x0029, ACCEPT_PC - CHECK_PC)  # goto/16 ACCEPT_PC
    return f"ShellMessageHandler.sendMessageAtTime: skip Meta verifier ({CHECK_PC:#x}->{ACCEPT_PC:#x})"


def guard_optional_spatial_media_manager(blob: bytearray) -> str:
    """Skip only optional NUX toast setup when the GSI lacks SpatialMediaManager.

    The stock constructor performs a Kotlin non-null check on this service and
    then initializes toast-only state. Replace that check with `if-nez v1,
    return-void`; a missing service leaves the NUX helper inert while the rest
    of the Anytime panel constructor can continue.
    """
    dex = dex_patch.Dex(bytes(blob))
    hits = [hit for hit in dex.find_methods(NUX_TOAST, "<init>", NUX_TOAST_CTOR_PROTO) if hit[3]]
    if len(hits) != 1:
        raise PatchError(f"expected one NuxAuiToast constructor, found {len(hits)}")
    code_off = hits[0][3]
    insns = code_off + 16
    check = insns + 0x3D * 2
    # Invoke Intrinsics.checkNotNull(v0, v1) before casting/storing the system
    # service. Preserve the three code units so all subsequent offsets remain.
    if _units(blob, check, 3) != (0x2071, 0xCF5A, 0x0010):
        raise PatchError("NuxAuiToast SpatialMediaManager null check moved or changed")
    if _units(blob, insns + 0x40 * 2, 2) != (0x011F, 0x34B7):
        raise PatchError("NuxAuiToast SpatialMediaManager cast moved or changed")
    if _units(blob, insns + 0x4E * 2, 3) != (0x1071, 0x93EF, 0x0002):
        raise PatchError("NuxAuiToast optional initializer moved or changed")
    if _units(blob, insns + 0x51 * 2, 1) != (0x000E,):
        raise PatchError("NuxAuiToast constructor return moved or changed")
    # DEX if-nez v1, +0x14 branches directly to the existing return at 0x51.
    # The third code unit is nop padding in place of the removed invoke-static.
    struct.pack_into("<HHH", blob, check, 0x0139, 0x0014, 0x0000)
    return "NuxAuiToast: skip optional NUX initialization when SpatialMediaManager is absent"


def disable_privileged_media_session_listener(blob: bytearray) -> str:
    """Neutralize the media-session listener pair unavailable to a data app."""
    dex = dex_patch.Dex(bytes(blob))
    ctor_hits = [hit for hit in dex.find_methods(MEDIA_NOTIF_MANAGER, "<init>", "") if hit[3]]
    if len(ctor_hits) != 1:
        raise PatchError(f"expected one MediaNotificationManager constructor, found {len(ctor_hits)}")
    ctor = ctor_hits[0][3] + 16 + 0x3A * 2
    add_units = _units(blob, ctor, 3)
    if add_units != (0x306E, 0x0508, 0x0021):
        raise PatchError("MediaNotificationManager active-session registration moved or changed")
    if _invoked(dex, blob, ctor) != "Landroid/media/session/MediaSessionManager;->addOnActiveSessionsChangedListener":
        raise PatchError("unexpected call at MediaNotificationManager registration site")

    destroy_hits = [hit for hit in dex.find_methods(ANYTIME_APP, "destroy", "()V") if hit[3]]
    if len(destroy_hits) != 1:
        raise PatchError(f"expected one AnytimeUIPanelApp.destroy, found {len(destroy_hits)}")
    remove = destroy_hits[0][3] + 16 + 0x272 * 2
    remove_units = _units(blob, remove, 3)
    if remove_units != (0x206E, 0x0509, 0x0001):
        raise PatchError("AnytimeUIPanelApp media-listener cleanup moved or changed")
    if _invoked(dex, blob, remove) != "Landroid/media/session/MediaSessionManager;->removeOnActiveSessionsChangedListener":
        raise PatchError("unexpected call at AnytimeUIPanelApp media-listener cleanup site")

    # Neither call returns a value. The listener object and LiveData remain
    # initialized; the media tile simply receives no active-session updates.
    struct.pack_into("<HHH", blob, ctor, 0, 0, 0)
    struct.pack_into("<HHH", blob, remove, 0, 0, 0)
    return "MediaNotificationManager: skip privileged session-listener registration and paired cleanup"


def require_host_permission(manifest: bytes) -> bytes:
    """Require the shared HZOS signature permission on all shared-handler services."""
    strings, pool_size = axml.parse_string_pool(manifest, 8)
    resmap = 8 + pool_size
    _type, header, map_size = struct.unpack_from("<HHI", manifest, resmap)
    ids = struct.unpack_from(f"<{(map_size - header) // 4}I", manifest, resmap + header)
    if ATTR_PERMISSION_ID not in ids:
        raise PatchError("android:permission is not in SystemUX's manifest resource map")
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
            service = strings[named[axml.ATTR_NAME_ID]]
            if service in PANEL_SERVICES:
                if ATTR_PERMISSION_ID in named:
                    raise PatchError(f"{service} already has android:permission")
                index = sum(1 for attr in attrs if attr[1] < len(ids) and ids[attr[1]] < ATTR_PERMISSION_ID)
                insert = 36 + 20 * index
                chunk[insert:insert] = axml.make_attr(ns, permission_attr, value, 0x03, value)
                struct.pack_into("<I", chunk, 4, len(chunk))
                struct.pack_into("<H", chunk, 28, count + 1)
                for field in (30, 32, 34):
                    current = struct.unpack_from("<H", chunk, field)[0]
                    if current > index:
                        struct.pack_into("<H", chunk, field, current + 1)
                patched.add(service)
        out += chunk
        pos += size
    if patched != set(PANEL_SERVICES):
        raise PatchError(f"panel services missing from manifest: {sorted(set(PANEL_SERVICES) - patched)}")
    body = axml.build_pool(strings) + manifest[resmap:resmap + map_size] + bytes(out)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(body)) + body
