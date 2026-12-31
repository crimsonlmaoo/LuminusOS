"""Offline regression checks for the v71 dock placement and Shell wiring."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile
import unittest


SHELL = pathlib.Path(__file__).resolve().parents[1]
JAVA = SHELL / "src" / "org" / "hzos" / "shell" / "DockGeometry.java"


class DockGeometryTests(unittest.TestCase):
    def test_dock_keeps_its_aspect_ratio_and_maps_pointer_to_cropped_surface(self):
        javac = shutil.which("javac")
        java = shutil.which("java")
        if not javac or not java:
            self.skipTest("local JDK not installed")
        harness = """
package org.hzos.shell;
class DockGeometryHarness {
    public static void main(String[] args) {
        DockGeometry dock = DockGeometry.fit(1832f, 1920f, 1065, 85);
        System.out.printf("%.2f %.2f %.2f %.5f %.5f %.2f %s%n", dock.top,
            dock.bottom - dock.top, dock.right - dock.left,
            dock.sourceX(dock.right, 1363), dock.sourceY(dock.bottom, 852),
            dock.shortcutBottomMargin(8f),
            dock.contains(916f, dock.top) && !dock.contains(916f, dock.top - 1f));
    }
}
"""
        with tempfile.TemporaryDirectory() as temporary:
            temp = pathlib.Path(temporary)
            harness_file = temp / "DockGeometryHarness.java"
            harness_file.write_text(harness, encoding="utf-8")
            subprocess.run([javac, "-encoding", "UTF-8", "-d", str(temp), str(JAVA),
                            str(harness_file)], check=True, capture_output=True, text=True)
            result = subprocess.run([java, "-cp", str(temp), "org.hzos.shell.DockGeometryHarness"],
                                    check=True, capture_output=True, text=True)
        values = result.stdout.split()
        self.assertAlmostEqual(float(values[0]), 1773.78, places=1)
        self.assertAlmostEqual(float(values[1]), 146.22, places=1)
        self.assertAlmostEqual(float(values[2]), 1832.0, places=1)
        self.assertAlmostEqual(float(values[3]), 1065 / 1363, places=5)
        self.assertAlmostEqual(float(values[4]), 85 / 852, places=5)
        self.assertAlmostEqual(float(values[5]), 154.22, places=1)
        self.assertEqual(values[6], "true")

    def test_shell_uses_the_anytime_service_and_no_longer_launches_systembaractivity(self):
        source = (SHELL / "src" / "org" / "hzos" / "shell" / "ShellActivity.java").read_text(
            encoding="utf-8")
        panels = (SHELL / "src" / "org" / "hzos" / "shell" / "V71Panel.java").read_text(
            encoding="utf-8")
        self.assertIn("V71Panel.ANYTIME", source)
        self.assertIn("foregroundAfterConfigure", (SHELL / "src" / "org" / "hzos" / "shell" /
                                                       "PanelSession.java").read_text(encoding="utf-8"))
        self.assertIn("com.oculus.panelapp.anytimeui.AnytimeUIPanelService", panels)
        self.assertNotIn("SystemBarActivity", source)
        self.assertNotIn('button("Navigator bar"', source)

    def test_xr_shortcut_uses_shell_launch_routing_and_world_extra(self):
        source = (SHELL / "src" / "org" / "hzos" / "shell" / "ShellActivity.java").read_text(
            encoding="utf-8")
        self.assertIn('button("Luminus XR", "oc_icon_headset_filled_24", this::launchFlatXrFromDock)', source)
        self.assertIn('launch("{\\"componentName\\":\\"" + FLAT_XR_ACTIVITY.flattenToShortString()', source)
        self.assertIn('intent.putExtra("world", true)', source)
        self.assertIn('Log.i(TAG, "launching Luminus XR with world=true")', source)
        self.assertIn("positionDockShortcut(pane)", source)

    def test_xr_shell_hosts_shell_on_virtual_display_and_hides_nested_pill(self):
        src = SHELL / "src" / "org" / "hzos" / "shell"
        shell = (src / "ShellActivity.java").read_text(encoding="utf-8")
        xr_shell = (src / "XrShellActivity.java").read_text(encoding="utf-8")
        manifest = (SHELL / "AndroidManifest.xml").read_text(encoding="utf-8")
        host = (SHELL.parents[1] / "xr" / "flatxr" / "FlatXrActivity.java").read_text(encoding="utf-8")
        client = (SHELL.parents[1] / "xr" / "flatxr" / "flatxr.cpp").read_text(encoding="utf-8")
        script = (SHELL.parents[1] / "xr" / "scripts" / "hzxr.sh").read_text(encoding="utf-8")
        self.assertIn("public class ShellActivity extends Activity", shell)
        self.assertIn("public final class XrShellActivity extends ShellActivity", xr_shell)
        self.assertIn('android:name=".XrShellActivity"', manifest)
        self.assertIn("xrHost", shell)
        self.assertIn("dockReady && !xrHost ? View.VISIBLE : View.GONE", shell)
        self.assertIn('intent.putExtra("shell", true)', shell)
        self.assertIn("launching Luminus XR in XR shell mode (shell=true)", shell)
        # FlatXr: shell extra -> SurfaceTexture + VirtualDisplay host XrShellActivity on it; GL renderer in native.
        self.assertIn('getBooleanExtra("shell", false)', host)
        self.assertIn("new SurfaceTexture(false)", host)
        self.assertIn("VIRTUAL_DISPLAY_FLAG_TRUSTED = 1 << 10", host)
        self.assertIn("| VIRTUAL_DISPLAY_FLAG_TRUSTED", host)
        self.assertIn('new ComponentName(SHELL_PACKAGE, SHELL_ACTIVITY)', host)
        self.assertIn("options.setLaunchDisplayId(displayId)", host)
        self.assertIn("nativeSetShellTexture(shellTexture)", host)
        # flatxr.cpp: shell samples the SurfaceTexture as an external OES texture into the normal GL swapchain
        # (the runtime's old SurfaceTexture ABI for xrCreateSwapchainAndroidSurfaceKHR is stubbed on Android 14).
        self.assertIn("jboolean shell)", client)
        self.assertIn("g.world = world || shell", client)
        self.assertIn("if (g.shell) {", client)
        self.assertIn("createShellRenderer(env)", client)
        self.assertIn("samplerExternalOES", client)
        self.assertIn("attachToGLContext", client)
        self.assertIn("drawShell(frame)", client)
        self.assertIn("nativeSetShellTexture", client)
        # Shell panel and dock are two independent movable world-locked quads anchored on the first head pose.
        self.assertIn("if (headValid && !g.shellAnchored)", client)
        self.assertIn("if (fabsf(forwardY) < 0.65f) {", client)
        self.assertIn("initWidgetDefaults(g.widgets)", client)
        self.assertIn("XR shell anchored: panel pos=", client)
        self.assertIn("q.pose = g.widgets[i].pose;", client)
        # One swapchain per widget (full imageRect: the runtime ignores imageRect.offset).
        self.assertIn("createGlSwapchain(0, kPanelFrameW, kPanelFrameH)", client)
        self.assertIn("createGlSwapchain(1, kDockFrameW, kDockFrameH)", client)
        self.assertIn("q.subImage.swapchain = g.swapchain[i];", client)
        self.assertIn("q.subImage.imageRect.offset = {0, 0};", client)
        self.assertIn("constexpr int kMaxApps = 4;", client)
        self.assertIn("constexpr int kWidgetCount = 2 + kMaxApps;", client)
        self.assertIn("XrSwapchain swapchain[kWidgetCount];", client)
        self.assertIn("Widget widgets[kWidgetCount]", client)
        # Shell loop builds one quad per active widget: slot 0 panel, slot 1 dock, slot 2+i app windows.
        self.assertIn("quadCount = 0;", client)
        self.assertIn("if (!g.widgets[i].active) continue;", client)
        self.assertIn("XrCompositionLayerQuad& q = quads[quadCount++];", client)
        # Rounded corners, cropped source rect and the detached, tilted, floating dock (v71 remake reference).
        self.assertIn("uniform vec4 uSrcRect;", client)
        self.assertIn("uniform float uCornerRadius;", client)
        self.assertIn("float roundedBox(", client)
        self.assertIn("float inside = 1.0 - smoothstep(-1.0, 0.5, sd);", client)
        self.assertIn("kPanelCornerPx = 26.0f", client)
        self.assertIn("kDockTiltDeg = 22.0f", client)
        self.assertIn("g.widgets[1].pose.orientation = qmul(yawQ, pitchQ);", client)
        self.assertIn("kDockBelowEyesM", client)
        self.assertIn("flatxr_shell_dock.rgba", client)
        self.assertIn('elif [ "$2" = shell ]', script)
        self.assertIn("--ez shell true", script)
        # Secondary-display feature: needed for ActivityOptions.setLaunchDisplayId() (VR shell display).
        self.assertIn("android.software.activities_on_secondary_displays", script)
        self.assertIn("/data/local/hzos/multidisplay.xml", script)
        # public.libraries.txt is rebuilt as GSI base + one HZOS block (no duplicate rows on re-install).
        self.assertIn("hzos_libs.txt", script)
        self.assertIn("public.libraries-*.txt", script)
        self.assertIn("android.software.activities_on_secondary_displays", (SHELL.parents[1] / "xr" / "stage.py").read_text(
            encoding="utf-8"))

    def test_gaze_dot_volume_down_click_hold_and_double_tap(self):
        src = SHELL / "src" / "org" / "hzos" / "shell"
        root = SHELL.parents[1]
        shell = (src / "ShellActivity.java").read_text(encoding="utf-8")
        receiver = (src / "XrInputReceiver.java").read_text(encoding="utf-8")
        manifest = (SHELL / "AndroidManifest.xml").read_text(encoding="utf-8")
        host = (root / "xr" / "flatxr" / "FlatXrActivity.java").read_text(encoding="utf-8")
        key_receiver = (root / "xr" / "flatxr" / "ShellKeyReceiver.java").read_text(encoding="utf-8")
        host_manifest = (root / "xr" / "flatxr" / "AndroidManifest.xml").read_text(encoding="utf-8")
        client = (root / "xr" / "flatxr" / "flatxr.cpp").read_text(encoding="utf-8")
        self.assertIn("public final class XrInputReceiver extends BroadcastReceiver", receiver)
        self.assertIn('android:name=".XrInputReceiver"', manifest)
        self.assertIn("org.hzos.shell.action.XR_POINTER", manifest)
        self.assertIn("dispatchTouchEvent(event)", shell)
        self.assertIn("MotionEvent.obtain(downTime, eventTime, action, x, y, 0)", shell)
        self.assertIn("activeXrHost", shell)
        self.assertIn("KEYCODE_VOLUME_DOWN", shell)
        self.assertIn("com.hzos.flatxr.action.SHELL_KEY", shell)
        self.assertIn('android:name=".ShellKeyReceiver"', host_manifest)
        self.assertIn("ACTION_SHELL_KEY", key_receiver)
        self.assertIn("onShellVolumeKey", host)
        self.assertIn("KEYCODE_VOLUME_DOWN", host)
        self.assertIn("nativeShellKeyDown()", host)
        self.assertIn("onShellPointer", host)
        self.assertIn('"(IIIJJ)V"', client)
        self.assertIn("updateShellCursor", client)
        self.assertIn("processShellPointer", client)
        self.assertIn("uniform vec2 uCursor", client)
        self.assertIn("gaze pointer action=", client)
        self.assertIn("nativeShellKeyDown", client)
        self.assertIn("debug.hzos.xr.cursor", client)
        self.assertIn("ShellKeyReceiver.java", (root / "xr" / "stage.py").read_text(encoding="utf-8"))
        # Moving widgets in XR: hold Volume Down on a title strip -> grab + follow gaze ray in the plane.
        self.assertIn("beginDrag", client)
        self.assertIn("updateDrag", client)
        self.assertIn("cursorInTitle", client)
        self.assertIn("grab %s", client)
        self.assertIn("uniform float uDrag", client)
        self.assertIn("boxMask(px, vec4(313.0, 49.0, 1606.0, 93.0))", client)
        self.assertIn("boxMask(px, vec4(0.0, 883.0, 1920.0, 927.0))", client)
        self.assertIn("float pill = roundedBox(px, vec2(960.0, 905.0), vec2(72.0, 13.0), 13.0);", client)

    def test_xr_window_manager_app_windows_close_and_global_key_filter(self):
        src = SHELL / "src" / "org" / "hzos" / "shell"
        root = SHELL.parents[1]
        flatxr = root / "xr" / "flatxr"
        shell = (src / "ShellActivity.java").read_text(encoding="utf-8")
        host = (flatxr / "FlatXrActivity.java").read_text(encoding="utf-8")
        command = (flatxr / "WindowCommandReceiver.java").read_text(encoding="utf-8")
        key_service = (flatxr / "XrKeyService.java").read_text(encoding="utf-8")
        manifest = (flatxr / "AndroidManifest.xml").read_text(encoding="utf-8")
        key_config = (flatxr / "res" / "xml" / "accessibility_service_config.xml").read_text(encoding="utf-8")
        client = (flatxr / "flatxr.cpp").read_text(encoding="utf-8")
        stage = (root / "xr" / "stage.py").read_text(encoding="utf-8")

        # HZOS Shell in xrHost routes app launches to FlatXr instead of covering the XR shell display.
        self.assertIn("if (xrHost && !flatXr) {", shell)
        self.assertIn('new Intent("com.hzos.flatxr.action.OPEN_WINDOW")', shell)
        self.assertIn('new ComponentName(FLAT_XR_PACKAGE, "com.hzos.flatxr.WindowCommandReceiver")', shell)
        self.assertIn('request.putExtra("uri", intent.toUri(Intent.URI_INTENT_SCHEME))', shell)
        self.assertIn('Log.i(TAG, "xr window manager: open " + intent)', shell)

        # FlatXr receiver/service and manifest wiring.
        self.assertIn("FlatXrActivity.onWindowCommand(intent)", command)
        self.assertIn('android:name=".WindowCommandReceiver"', manifest)
        for action in ("OPEN_WINDOW", "CLOSE_WINDOW", "CLOSE_ALL_WINDOWS"):
            self.assertIn("com.hzos.flatxr.action." + action, manifest)
            self.assertIn("com.hzos.flatxr.action." + action, host)
        self.assertIn("android.permission.INJECT_EVENTS", manifest)
        self.assertIn("android.permission.FORCE_STOP_PACKAGES", manifest)
        self.assertIn("android.permission.WRITE_SECURE_SETTINGS", manifest)
        self.assertIn('android:name=".XrKeyService"', manifest)
        self.assertIn("android.permission.BIND_ACCESSIBILITY_SERVICE", manifest)
        self.assertIn('android:resource="@xml/accessibility_service_config"', manifest)

        # Each opened app: own SurfaceTexture + trusted VirtualDisplay + swapchain, launched on that display.
        self.assertIn('Intent.parseUri(uri, Intent.URI_INTENT_SCHEME)', host)
        self.assertIn("private void openAppWindow(Intent launch)", host)
        self.assertIn("private void closeAppWindow(int slot)", host)
        self.assertIn('createVirtualDisplay("HZOS app " + slot', host)
        self.assertIn("DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY", host)
        self.assertIn("| VIRTUAL_DISPLAY_FLAG_TRUSTED", host)
        self.assertIn("options.setLaunchDisplayId(w.displayId)", host)
        self.assertIn("nativeAddAppWindow(slot, w.texture, w.displayId)", host)
        self.assertIn("nativeRemoveAppWindow", host)
        self.assertIn("w.texture.release()", host)
        self.assertIn("w.surface.release()", host)
        self.assertIn("w.display.release()", host)
        # App content input: short press -> input tap; hold/drag -> input motionevent DOWN/MOVE/UP on -d display.
        self.assertIn("APP_HOLD_MS", host)
        self.assertIn("private void onAppPointer(int slot, int action, int x, int y, long downTime, long eventTime)", host)
        self.assertIn('execInput(w, "tap", String.valueOf(x), String.valueOf(y));', host)
        self.assertIn('execInput(w, "motionevent", "DOWN"', host)
        self.assertIn("private void execInput(final AppWindow w, final String... args)", host)
        self.assertIn('cmd.add("/system/bin/input");', host)
        self.assertIn('cmd.add("-d");', host)
        # Close: real force-stop. /system/bin/cmd activity rejects app uids (exit 255 even for get-current-user),
        # so the platform-signed app calls ActivityManager.forceStopPackage via reflection (FORCE_STOP_PACKAGES).
        self.assertIn('ActivityManager.class.getMethod("forceStopPackage", String.class)', host)
        self.assertIn("method.invoke(am, pkg);", host)
        self.assertIn('"forceStopPackageAsUser", String.class, int.class', host)
        self.assertIn("method.invoke(am, pkg, 0);", host)
        self.assertIn('Log.i(TAG, "force-stop " + pkg + " via ActivityManager.forceStopPackage")', host)
        self.assertIn('new ProcessBuilder("/system/bin/cmd", "activity", "force-stop", pkg)', host)
        # Global Volume Down key filter accessibility service (works when an app window owns input focus).
        self.assertIn("extends AccessibilityService", key_service)
        self.assertIn("FLAG_REQUEST_FILTER_KEY_EVENTS", key_service)
        self.assertIn("protected boolean onKeyEvent(KeyEvent event)", key_service)
        self.assertIn("KEYCODE_VOLUME_DOWN", key_service)
        self.assertIn("FlatXrActivity.onShellVolumeKey(true)", key_service)
        self.assertIn("FlatXrActivity.onShellVolumeKey(false)", key_service)
        self.assertIn('android:accessibilityFlags="flagRequestFilterKeyEvents"', key_config)
        self.assertIn('android:canRequestFilterKeyEvents="true"', key_config)
        self.assertIn("setServiceInfo(info)", key_service)
        # Native app-window widgets: slot 2+i, own swapchain (48 px title bar + 1280x800 content), title bar with
        # grip + X close button, hover/drag, drag-to-move, close hit test, gaze pointer routing and debug cursor.
        self.assertIn("nativeAddAppWindow", client)
        self.assertIn("nativeRemoveAppWindow", client)
        self.assertIn("syncAppSlots", client)
        self.assertIn("appProgram", client)
        self.assertIn("uniform float uCloseHover;", client)
        self.assertIn("kAppW = 1280, kAppH = 800, kAppTitleH = 48", client)
        self.assertIn("kAppCloseZonePx", client)
        self.assertIn("app pointer slot=", client)
        self.assertIn("close button on app window slot=", client)
        self.assertIn("debug.hzos.xr.app_cursor", client)
        self.assertIn("createGlSwapchain(2 + i, kAppFrameW, kAppFrameH)", client)
        # Build inputs: receiver + key service dex sources and compiled res for the accessibility service config.
        self.assertIn('HERE / "flatxr/WindowCommandReceiver.java"', stage)
        self.assertIn('HERE / "flatxr/XrKeyService.java"', stage)
        self.assertIn('def build_apk(manifest, output, dex=None, libs=(), res=None):', stage)
        self.assertIn('res=HERE / "flatxr/res"', stage)

    def test_flatxr_shell_panorama_has_openxr_and_gles_underlays(self):
        root = SHELL.parents[1]
        host = (root / "xr" / "flatxr" / "FlatXrActivity.java").read_text(encoding="utf-8")
        client = (root / "xr" / "flatxr" / "flatxr.cpp").read_text(encoding="utf-8")
        build = (SHELL / "build.py").read_text(encoding="utf-8")
        self.assertIn('"raw/hzos_environment.jpg": "system_ext/priv-app/ShellEnv/ShellEnv.apk!/assets/skybox1.jpg"',
                      build)
        self.assertIn('getResourcesForApplication(SHELL_PACKAGE)', host)
        self.assertIn('getIdentifier("hzos_environment", "raw", SHELL_PACKAGE)', host)
        self.assertIn('"debug.hzos.xr.env"', client)
        self.assertIn("XR_KHR_COMPOSITION_LAYER_EQUIRECT_EXTENSION_NAME", client)
        self.assertIn("XR_TYPE_COMPOSITION_LAYER_EQUIRECT_KHR", client)
        self.assertIn("createEnvironmentEyeSwapchains", client)
        self.assertIn("XR_TYPE_COMPOSITION_LAYER_PROJECTION", client)
        self.assertIn("environmentProjectionViews", client)
        self.assertIn("environment panorama anchored in LOCAL", client)
        self.assertIn("GL_MAX_TEXTURE_SIZE", client)
        self.assertIn("kEnvironmentProjectionMaxDimension = 1024", client)
        self.assertIn("XR_COMPOSITION_LAYER_BLEND_TEXTURE_SOURCE_ALPHA_BIT", client)


if __name__ == "__main__":
    unittest.main()

