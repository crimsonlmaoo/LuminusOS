package org.hzos.shell;

import android.app.Activity;
import android.app.ActivityOptions;
import android.app.PendingIntent;
import android.app.UiModeManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.graphics.Bitmap;
import android.graphics.Rect;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.util.Log;
import android.util.TypedValue;
import android.view.Display;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;

/**
 * The shell: {@link LuminusHome} by default, with the real v71 Settings and Quick settings panels.
 *
 * The v71 panels are the v71 apps themselves, hosted through {@link PanelSession}. HZOS only adds what
 * VrShell would otherwise provide around them: the backdrop and a recovery card. The v71 Library and its
 * Navigator dock are a compatibility route; they run only while that route is open.
 *
 * The headset's 3664x1920 panel feeds the left lens from its left half and the right lens from its
 * right half, so everything is shown once per half. An ordinary display gets one pane.
 *
 * {@link XrShellActivity} runs on the XR client's virtual display instead (a world-locked panel in the
 * OpenXR compositor), so on a non-default display the XR shortcut pill is hidden and the dock launches
 * FlatXr in shell mode.
 */
public class ShellActivity extends Activity implements PanelSession.Listener, NotificationStore.Observer {
    /** Opens a v71 route, for example from the Navigator bar. Extras: "route" and optional "uri". */
    public static final String ACTION_OPEN_ROUTE = "org.hzos.shell.action.OPEN_ROUTE";

    private static final String TAG = "HzosShell";
    private static final ComponentName DEVICE_SETUP = new ComponentName("com.oculus.systemux",
            "com.oculus.panelapp.devicepairing.DevicePairingActivity");
    private static final String FLAT_XR_PACKAGE = "com.hzos.flatxr";
    private static final ComponentName FLAT_XR_ACTIVITY = new ComponentName(FLAT_XR_PACKAGE,
            "com.hzos.flatxr.FlatXrActivity");

    /** Share of one eye's width the panel covers; wider panels blur towards the lens edge. */
    private static final float PANEL_WIDTH_FRACTION = 0.78f;
    private static final long[] RETRY_DELAYS_MS = {2_000L, 5_000L, 15_000L};
    private static final long STABLE_SESSION_MS = 60_000L;
    private static final long NOTICE_MS = 4_000L;
    /** Size of the v71 dock layer. The Luminus dock keeps its strip, which the XR client crops by position. */
    private static final int DOCK_SOURCE_WIDTH = 1115;
    private static final int DOCK_SOURCE_HEIGHT = 89;

    private static final int TEXT = 0xFFF2F2F2;
    private static final int TEXT_SECONDARY = 0xFFB8BCC2;
    private static final int SURFACE = 0xEB1C1E20;
    private static final int PRESSED = 0x40FFFFFF;

    private static final class Pane {
        FrameLayout frame;
        View home;
        PanelView panel;
        LinearLayout card;
        TextView cardTitle;
        TextView cardText;
        LinearLayout cardActions;
        TextView notice;
        View luminusDock;
        PanelView dock;
        TextView xrShortcut;
        TextView notificationShortcut;
        NotificationSurface notifications;
        View legacyBar;
        View apps;
    }

    /** The live XrShellActivity instance (on the XR client's virtual display), for gaze-pointer touches. */
    private static WeakReference<ShellActivity> activeXrHost;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final List<Pane> panes = new ArrayList<>();
    private UiSounds sounds;
    private PanelKeyboard keyboard;
    private LuminusHome luminus;
    private Rect panelBounds;
    private DockGeometry luminusDockBounds;
    private int densityDpi;

    /** The legacy v71 Library route is open instead of Luminus Home. */
    private boolean legacyOpen;
    private PanelSession library;
    /** Settings or Quick settings, shown instead of Luminus Home or the Library. */
    private PanelSession overlay;
    /** v71 Navigator dock of the legacy route, independent of the Library/settings panel selection. */
    private PanelSession anytime;
    private PanelSession announced;
    private long libraryStartedAt;
    private int libraryFailures;
    private long anytimeStartedAt;
    private int anytimeFailures;
    private String libraryError;
    private String anytimeError;
    private String overlayError;
    private V71Panel failedOverlay;
    private boolean started;
    private boolean resumed;
    /** True when this instance runs on the XR client's virtual display (XrShellActivity). */
    private boolean xrHost;
    private boolean notificationsOpen;
    /** One-shot: the dock's XR pill wants FlatXr started in shell mode rather than world test-card mode. */
    private boolean launchXrShell;
    private Runnable anytimeFrameTimeout;

    private final Runnable startLibrary = () -> startLibrary("");
    private final Runnable startAnytime = this::startAnytime;
    private final Runnable hideNotice = () -> {
        for (Pane pane : panes) pane.notice.setVisibility(View.GONE);
    };

    @SuppressWarnings("deprecation")
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setImmersiveMode();
        sounds = new UiSounds(this);
        xrHost = getWindowManager().getDefaultDisplay().getDisplayId() != Display.DEFAULT_DISPLAY;
        if (xrHost) activeXrHost = new WeakReference<>(this);

        // The activity is always immersive, so the whole display counts, system bars included.
        DisplayMetrics display = new DisplayMetrics();
        getWindowManager().getDefaultDisplay().getRealMetrics(display);
        int width = display.widthPixels;
        int height = display.heightPixels;
        int paneCount = width >= 2400 && width > height * 3 / 2 ? 2 : 1;
        layOutPanel(width / paneCount, height);
        luminus = new LuminusHome(this, densityDpi, luminusActions(), getPackageName(), FLAT_XR_PACKAGE);

        FrameLayout root = new FrameLayout(this);
        root.setKeepScreenOn(true);
        LinearLayout stereo = new LinearLayout(this);
        Bitmap sky = EnvironmentView.load(this, resourceId("hzos_environment", "raw"));
        for (int i = 0; i < paneCount; i++) {
            Pane pane = buildPane(sky);
            panes.add(pane);
            stereo.addView(pane.frame, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f));
        }
        root.addView(stereo);
        keyboard = new PanelKeyboard(this);
        root.addView(keyboard, new FrameLayout.LayoutParams(1, 1));
        setContentView(root);
        Log.i(TAG, "panes=" + paneCount + " display=" + width + "x" + height + " panel=" + panelBounds
                + " dpi=" + densityDpi + (xrHost ? " xrHost=" + getWindowManager().getDefaultDisplay().getDisplayId() : ""));

        render();
        requestNightMode();
        openRequestedRoute(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        closeApps();
        if (ACTION_OPEN_ROUTE.equals(intent.getAction())) openRequestedRoute(intent);
        else if (intent.hasCategory(Intent.CATEGORY_HOME)) luminus.open(LuminusHome.Page.HOME);
    }

    @Override protected void onStart() {
        super.onStart();
        started = true;
        NotificationStore.addObserver(this);
        luminus.start();
        if (library == null && libraryError != null) {
            libraryFailures = 0;
            handler.removeCallbacks(startLibrary);
            handler.post(startLibrary);
        }
        if (anytime == null && anytimeError != null && anytimeFailures < RETRY_DELAYS_MS.length) {
            handler.removeCallbacks(startAnytime);
            handler.post(startAnytime);
        }
        updateForeground();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        setImmersiveMode();
        renderNotifications();
        updateForeground();
    }

    @Override protected void onPause() {
        resumed = false;
        updateForeground();
        super.onPause();
    }

    @Override protected void onStop() {
        started = false;
        NotificationStore.removeObserver(this);
        luminus.stop();
        keyboard.hide();
        updateForeground();
        super.onStop();
    }

    @Override protected void onDestroy() {
        NotificationStore.removeObserver(this);
        if (xrHost && activeXrHost != null && activeXrHost.get() == this) activeXrHost = null;
        handler.removeCallbacksAndMessages(null);
        if (anytime != null) anytime.close();
        if (overlay != null) overlay.close();
        if (library != null) library.close();
        luminus.release();
        sounds.release();
        super.onDestroy();
    }

    // ---- XR gaze pointer ----------------------------------------------------------------------

    /**
     * The XR display is the focused display, so Volume Down arrives here first. Consume it and forward the
     * press / release to com.hzos.flatxr, which owns the gaze dot and emits the touch events back here.
     */
    @Override public boolean dispatchKeyEvent(KeyEvent event) {
        if (xrHost && event.getKeyCode() == KeyEvent.KEYCODE_VOLUME_DOWN) {
            if (event.getAction() == KeyEvent.ACTION_DOWN) {
                if (event.getRepeatCount() == 0) {
                    Log.i(TAG, "xr volume down pressed");
                    sendXrVolumeKey(true);
                }
            } else if (event.getAction() == KeyEvent.ACTION_UP) {
                Log.i(TAG, "xr volume down released");
                sendXrVolumeKey(false);
            }
            return true;
        }
        return super.dispatchKeyEvent(event);
    }

    private void sendXrVolumeKey(boolean down) {
        Intent intent = new Intent("com.hzos.flatxr.action.SHELL_KEY");
        intent.setComponent(new ComponentName("com.hzos.flatxr", "com.hzos.flatxr.ShellKeyReceiver"));
        intent.putExtra("down", down);
        sendBroadcast(intent);
    }

    /** Called by {@link XrInputReceiver} when the XR client sends a gaze-pointer touch. */
    static void dispatchXrPointer(Intent intent) {
        ShellActivity host = activeXrHost == null ? null : activeXrHost.get();
        if (host == null || !host.xrHost) return;
        host.runOnUiThread(() -> host.handleXrPointer(intent));
    }

    private void handleXrPointer(Intent intent) {
        int action = intent.getIntExtra("action", -1);
        int x = intent.getIntExtra("x", 0);
        int y = intent.getIntExtra("y", 0);
        long downTime = intent.getLongExtra("downTime", 0L);
        long eventTime = intent.getLongExtra("eventTime", downTime);
        if (action != MotionEvent.ACTION_DOWN && action != MotionEvent.ACTION_MOVE
                && action != MotionEvent.ACTION_UP) return;
        MotionEvent event = MotionEvent.obtain(downTime, eventTime, action, x, y, 0);
        event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        if (action != MotionEvent.ACTION_MOVE) Log.i(TAG, "xr pointer action=" + action + " x=" + x + " y=" + y);
        try {
            getWindow().getDecorView().dispatchTouchEvent(event);
        } catch (RuntimeException error) {
            Log.w(TAG, "xr pointer dispatch failed", error);
        } finally {
            event.recycle();
        }
    }

    @Override public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) setImmersiveMode();
    }

    @SuppressWarnings("deprecation")
    private void setImmersiveMode() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
    }

    /**
     * v71 panels take their dark or light theme from the system night mode. Android ignores this request
     * unless the shell holds MODIFY_DAY_NIGHT_MODE; "cmd uimode night yes" is the manual way.
     */
    private void requestNightMode() {
        int night = getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
        if (night == Configuration.UI_MODE_NIGHT_YES) return;
        Log.w(TAG, "system is in light mode, so v71 panels will be light; run: cmd uimode night yes");
        if (checkSelfPermission("android.permission.MODIFY_DAY_NIGHT_MODE") != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        getSystemService(UiModeManager.class).setNightMode(UiModeManager.MODE_NIGHT_YES);
    }

    // ---- Panels -------------------------------------------------------------------------------

    private PanelSession current() { return overlay != null ? overlay : library; }

    /** Starts the Library if it is not running; an open Settings panel stays in front. */
    private void startLibrary(String uri) {
        handler.removeCallbacks(startLibrary);
        if (library != null) return;
        libraryError = null;
        libraryStartedAt = SystemClock.elapsedRealtime();
        PanelSession session = new PanelSession(this, V71Panel.LIBRARY, densityDpi, uri, this);
        library = session;
        session.start();
        updateForeground();
        render();
    }

    private void startAnytime() {
        handler.removeCallbacks(startAnytime);
        if (anytime != null) return;
        anytimeError = null;
        anytimeStartedAt = SystemClock.elapsedRealtime();
        PanelSession session = new PanelSession(this, V71Panel.ANYTIME, densityDpi, "", this);
        anytime = session;
        anytimeFrameTimeout = () -> {
            if (anytime == session && !session.isVisible()) {
                session.fail("The Navigator dock did not draw its first frame.");
            }
        };
        handler.postDelayed(anytimeFrameTimeout, 20_000L);
        session.start();
        updateForeground();
        render();
    }

    /** Closes everything in front of Luminus Home, including the legacy route's v71 panels. */
    private void showLuminusHome() {
        closeTransient();
        closeOverlay();
        closeLegacy();
        updateForeground();
        render();
    }

    /** The app list and the notification feed would cover whatever is opened next. */
    private void closeTransient() {
        closeApps();
        if (notificationsOpen) closeNotifications();
    }

    private void closeLegacy() {
        legacyOpen = false;
        handler.removeCallbacks(startLibrary);
        handler.removeCallbacks(startAnytime);
        if (anytimeFrameTimeout != null) handler.removeCallbacks(anytimeFrameTimeout);
        anytimeFrameTimeout = null;
        if (anytime != null) anytime.close();
        if (library != null) library.close();
        anytime = null;
        library = null;
        anytimeError = null;
        libraryError = null;
    }

    /** Opens the legacy route: the v71 Library with the v71 Navigator dock. */
    private void openLibrary(String uri) {
        closeOverlay();
        if (!legacyOpen) {
            legacyOpen = true;
            libraryFailures = 0;
            anytimeFailures = 0;
            startAnytime();
        }
        if (library == null) {
            startLibrary(uri);
            return;
        }
        if (!uri.isEmpty()) library.send(PanelWire.deepLink(getPackageName(), uri));
        updateForeground();
        render();
    }

    private void openPanel(V71Panel panel, String uri) {
        if (panel == V71Panel.LIBRARY) {
            openLibrary(uri);
            return;
        }
        if (overlay != null && overlay.panel == panel) {
            if (!uri.isEmpty()) overlay.send(PanelWire.deepLink(getPackageName(), uri));
            return;
        }
        closeOverlay();
        PanelSession session = new PanelSession(this, panel, densityDpi, uri, this);
        overlay = session;
        session.start();
        updateForeground();
        render();
    }

    private void closeOverlay() {
        keyboard.hide();
        overlayError = null;
        failedOverlay = null;
        if (overlay == null) return;
        overlay.close();
        overlay = null;
        sounds.play(sounds.hide);
    }

    private void updateForeground() {
        boolean active = started && resumed;
        if (library != null) library.setForeground(active && overlay == null);
        if (overlay != null) overlay.setForeground(active);
        if (anytime != null) anytime.setForeground(active);
    }

    @Override public void onPanelFrame(PanelSession session) {
        if (session == anytime) {
            if (session.isVisible()) {
                if (anytimeFrameTimeout != null) handler.removeCallbacks(anytimeFrameTimeout);
                anytimeFrameTimeout = null;
                anytimeError = null;
                render();
                for (Pane pane : panes) pane.dock.invalidate();
            }
            return;
        }
        if (session != current() || !session.isVisible()) return;
        if (announced != session) {
            announced = session;
            sounds.play(sounds.show);
            render();
        }
        for (Pane pane : panes) pane.panel.invalidate();
    }

    @Override public void onPanelEnded(PanelSession session, String reason) {
        if (session == anytime) {
            if (anytimeFrameTimeout != null) handler.removeCallbacks(anytimeFrameTimeout);
            anytimeFrameTimeout = null;
            anytime = null;
            anytimeError = reason;
            if (SystemClock.elapsedRealtime() - anytimeStartedAt > STABLE_SESSION_MS) anytimeFailures = 0;
            if (anytimeFailures < RETRY_DELAYS_MS.length && isInstalled(V71Panel.ANYTIME)) {
                handler.postDelayed(startAnytime, RETRY_DELAYS_MS[anytimeFailures++]);
            }
            Log.w(TAG, "Navigator dock unavailable: " + reason);
            showNotice("Navigator dock unavailable. HZOS controls are still available.");
        } else if (session == overlay) {
            keyboard.hide();
            failedOverlay = session.panel;
            overlayError = reason;
            overlay = null;
        } else if (session == library) {
            keyboard.hide();
            library = null;
            libraryError = reason;
            if (SystemClock.elapsedRealtime() - libraryStartedAt > STABLE_SESSION_MS) libraryFailures = 0;
            if (libraryFailures < RETRY_DELAYS_MS.length && isInstalled(V71Panel.LIBRARY)) {
                handler.postDelayed(startLibrary, RETRY_DELAYS_MS[libraryFailures++]);
            }
        }
        updateForeground();
        render();
    }

    private boolean isInstalled(V71Panel panel) {
        try {
            getPackageManager().getServiceInfo(panel.component, 0);
            return true;
        } catch (PackageManager.NameNotFoundException error) {
            return false;
        }
    }

    @Override public void onPanelCommand(PanelSession session, String command) {
        if (session != anytime && session != current()) return;
        if (command.startsWith("audio ")) {
            sounds.play(sounds.press);
        } else if (command.startsWith("keyboard ")) {
            keyboard.handle(session, command);
        } else if (command.startsWith("launch ")) {
            launch(command.substring("launch ".length()));
        }
    }

    // ---- Navigation requested by panels -------------------------------------------------------

    /** Java panels send a JSON object, native ones "COMPONENT _oc_launch_timestamp=N [URI]". */
    private void launch(String request) {
        String component;
        String uri;
        if (request.startsWith("{")) {
            try {
                JSONObject json = new JSONObject(request);
                component = json.getString("componentName");
                uri = json.optString("uri", "");
            } catch (JSONException error) {
                Log.w(TAG, "unreadable launch request: " + request, error);
                return;
            }
        } else {
            component = PanelWire.argument(request, 0);
            uri = PanelWire.argument(request, 2);
        }
        if (component.startsWith(V71Panel.ROUTE_PREFIX)) openRoute(component, uri);
        else openApp(component);
    }

    /** Only v71 routes are accepted from other apps, never arbitrary components. */
    private void openRequestedRoute(Intent intent) {
        if (!ACTION_OPEN_ROUTE.equals(intent.getAction())) return;
        String route = intent.getStringExtra("route");
        String uri = intent.getStringExtra("uri");
        if (route != null && route.startsWith(V71Panel.ROUTE_PREFIX)) openRoute(route, uri == null ? "" : uri);
    }

    private void openRoute(String route, String uri) {
        if (route.equals("systemux://notifications")) {
            openNotifications();
            return;
        }
        V71Panel panel = V71Panel.forRoute(route);
        if (panel == V71Panel.SETTINGS) {
            openPanel(panel, V71Panel.settingsUri(route, uri));
        } else if (panel != null) {
            openPanel(panel, uri);
        } else if (route.equals("systemux://store")) {
            if (!openPackages("com.oculus.store")) showNotice("The v71 Store is not installed on this image.");
        } else if (route.equals("systemux://browser")) {
            if (!openPackages("com.oculus.browser")) openCategory(Intent.CATEGORY_APP_BROWSER, route);
        } else if (route.equals("systemux://file-manager")) {
            openCategory(Intent.CATEGORY_APP_FILES, route);
        } else if (route.equals("systemux://gallery") || route.equals("systemux://cameraroll")) {
            if (!openPackages("com.oculus.gallery")) openCategory(Intent.CATEGORY_APP_GALLERY, route);
        } else if (route.equals("systemux://aui-people") || route.equals("systemux://aui-social")
                || route.equals("systemux://friends")) {
            if (!openPackages("com.oculus.people", "com.oculus.socialplatform")) {
                showNotice("People and social features need the matching v71 app and account services.");
            }
        } else {
            showNotice(route + " is not available on HZOS yet.");
        }
    }

    private boolean openPackages(String... packages) {
        for (String packageName : packages) {
            Intent launch = getPackageManager().getLaunchIntentForPackage(packageName);
            if (launch != null && start(launch)) return true;
        }
        return false;
    }

    private void openCategory(String category, String route) {
        if (!start(Intent.makeMainSelectorActivity(Intent.ACTION_MAIN, category))) {
            showNotice("No app on this image can open " + route + ".");
        }
    }

    /** Opens "package" or "package/class" as sent by the v71 Library. */
    private void openApp(String target) {
        ComponentName component = target.indexOf('/') > 0 ? ComponentName.unflattenFromString(target) : null;
        V71Panel panel = component == null ? null : V71Panel.forComponent(component);
        if (panel != null) {
            openPanel(panel, "");
            return;
        }
        Intent intent;
        if (component != null) {
            intent = new Intent(Intent.ACTION_MAIN).setComponent(component);
        } else {
            intent = getPackageManager().getLaunchIntentForPackage(target);
            if (intent == null) {
                intent = new Intent(Intent.ACTION_MAIN).addCategory("com.oculus.intent.category.VR")
                        .setPackage(target);
            }
        }
        if (target.equals(FLAT_XR_PACKAGE) || FLAT_XR_ACTIVITY.equals(component)) {
            intent.putExtra("world", true);
            if (launchXrShell) {
                intent.putExtra("shell", true);
                Log.i(TAG, "launching Luminus XR in XR shell mode (shell=true)");
            }
            Log.i(TAG, "launching Luminus XR with world=true");
        }
        if (!start(intent)) showNotice(target + " cannot be opened on this image.");
    }

    /** Send the same component launch shape as the v71 panel, then let Shell route it normally. */
    private void launchFlatXrFromDock() {
        launchXrShell = true;
        try {
            launch("{\"componentName\":\"" + FLAT_XR_ACTIVITY.flattenToShortString()
                    + "\",\"uri\":\"\"}");
        } finally {
            launchXrShell = false;
        }
    }

    private boolean start(Intent intent) {
        ComponentName target = intent.getComponent();
        boolean flatXr = target != null && FLAT_XR_PACKAGE.equals(target.getPackageName());
        if (xrHost && !flatXr) {
            // Window manager: apps launched from the XR shell open as their own XR window (separate
            // VirtualDisplay + quad) instead of covering the shell/dock on the XR display.
            try {
                Intent request = new Intent("com.hzos.flatxr.action.OPEN_WINDOW");
                request.setComponent(new ComponentName(FLAT_XR_PACKAGE, "com.hzos.flatxr.WindowCommandReceiver"));
                request.putExtra("uri", intent.toUri(Intent.URI_INTENT_SCHEME));
                sendBroadcast(request);
                Log.i(TAG, "xr window manager: open " + intent);
                luminus.recordLaunch(intent);
                return true;
            } catch (RuntimeException error) {
                Log.w(TAG, "cannot send XR window request " + intent, error);
                return false;
            }
        }
        try {
            startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            luminus.recordLaunch(intent);
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "cannot start " + intent, error);
            return false;
        }
    }

    @Override public void onBackPressed() {
        if (notificationsOpen) {
            closeNotifications();
            return;
        }
        if (closeApps()) return;
        if (failedOverlay != null || (overlay != null && overlay.panel == V71Panel.QUICK_SETTINGS)) {
            closeOverlay();
            updateForeground();
            render();
        } else if (current() != null) {
            current().pressBack();
        } else if (legacyOpen) {
            showLuminusHome();
        } else {
            luminus.back();
        }
    }

    // ---- Views --------------------------------------------------------------------------------

    /** Sizes the panel so that one panel pixel is one display pixel. */
    private void layOutPanel(int paneWidth, int paneHeight) {
        float width = Math.min(paneWidth * PANEL_WIDTH_FRACTION,
                paneHeight * 0.75f * V71Panel.WIDTH_DP / V71Panel.HEIGHT_DP);
        densityDpi = (int) (width * 160f / V71Panel.WIDTH_DP);
        int panelWidth = Math.round(V71Panel.WIDTH_DP * densityDpi / 160f);
        int panelHeight = Math.round(V71Panel.HEIGHT_DP * densityDpi / 160f);
        int left = (paneWidth - panelWidth) / 2;
        int top = Math.round(paneHeight * 0.46f - panelHeight / 2f);
        panelBounds = new Rect(left, top, left + panelWidth, top + panelHeight);
        luminusDockBounds = DockGeometry.fit(paneWidth, paneHeight, DOCK_SOURCE_WIDTH, DOCK_SOURCE_HEIGHT);
    }

    private int paneWidth() { return panelBounds.left + panelBounds.right; }

    /** Panel dp, so HZOS's own controls match the size of the v71 ones. */
    private int dp(float value) { return Math.round(value * densityDpi / 160f); }

    private Pane buildPane(Bitmap sky) {
        Pane pane = new Pane();
        pane.frame = new FrameLayout(this);
        pane.frame.addView(new EnvironmentView(this, sky));
        pane.home = luminus.createPanel();
        pane.frame.addView(pane.home, inPanelBounds());
        pane.panel = new PanelView(this);
        pane.frame.addView(pane.panel, inPanelBounds());
        pane.card = buildCard(pane);
        pane.frame.addView(pane.card, inPanelBounds());

        // Inside the panel, because the XR client shows nothing between the panel and the dock.
        FrameLayout.LayoutParams strip = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                dp(56), Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        strip.topMargin = panelBounds.bottom - dp(68);
        pane.legacyBar = buildLegacyBar();
        pane.frame.addView(pane.legacyBar, strip);

        pane.luminusDock = luminus.createDock();
        pane.frame.addView(pane.luminusDock, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                Math.round(luminusDockBounds.bottom - luminusDockBounds.top), Gravity.BOTTOM));

        pane.dock = new PanelView(this);
        pane.dock.setClickable(true);
        pane.frame.addView(pane.dock, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        pane.xrShortcut = button("Luminus XR", "oc_icon_headset_filled_24", this::launchFlatXrFromDock);
        pane.xrShortcut.setContentDescription("Launch Luminus XR in world-locked mode");
        pane.xrShortcut.setVisibility(View.GONE);
        FrameLayout.LayoutParams xr = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                dp(40), Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        pane.frame.addView(pane.xrShortcut, xr);

        pane.notificationShortcut = button("\uD83D\uDD14 0", null, this::openNotifications);
        pane.notificationShortcut.setTextSize(13);
        pane.notificationShortcut.setContentDescription("Notifications");
        FrameLayout.LayoutParams notificationButton = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(42), Gravity.BOTTOM | Gravity.END);
        notificationButton.rightMargin = dp(52);
        notificationButton.bottomMargin = dp(32);
        pane.frame.addView(pane.notificationShortcut, notificationButton);

        pane.notice = text("", 14, TEXT);
        pane.notice.setBackground(rounded(SURFACE, 20));
        pane.notice.setPadding(dp(20), dp(12), dp(20), dp(12));
        pane.notice.setVisibility(View.GONE);
        FrameLayout.LayoutParams notice = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        // The XR client covers the space above the panel with its title bar.
        notice.topMargin = xrHost ? panelBounds.top + dp(12) : Math.max(0, panelBounds.top - dp(64));
        pane.frame.addView(pane.notice, notice);

        pane.notifications = new NotificationSurface(this, new NotificationSurface.Actions() {
            @Override public void open(NotificationEntry entry) { openNotification(entry); }
            @Override public void run(NotificationEntry.Action action) { runNotificationAction(action); }
            @Override public void dismiss(String key) {
                if (!NotificationStore.dismiss(key)) showNotice("Notification access is not connected.");
            }
            @Override public void enableAccess() { openNotificationAccessSettings(); }
            @Override public void close() { closeNotifications(); }
        });
        pane.notifications.setVisibility(View.GONE);
        pane.frame.addView(pane.notifications, inPanelBounds());
        return pane;
    }

    private FrameLayout.LayoutParams inPanelBounds() {
        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(panelBounds.width(), panelBounds.height());
        params.leftMargin = panelBounds.left;
        params.topMargin = panelBounds.top;
        return params;
    }

    /** Labels the v71 Library as the compatibility route and leads back out of it. */
    private LinearLayout buildLegacyBar() {
        LinearLayout strip = new LinearLayout(this);
        strip.setGravity(Gravity.CENTER_VERTICAL);
        strip.setPadding(dp(20), dp(8), dp(8), dp(8));
        strip.setBackground(rounded(SURFACE, 28));
        strip.setClickable(true);
        TextView label = text("Legacy v71 Library (compatibility)", 14, TEXT_SECONDARY);
        label.setPadding(0, 0, dp(12), 0);
        strip.addView(label);
        strip.addView(button("Back to Luminus Home", null, () -> luminus.open(LuminusHome.Page.HOME)));
        return strip;
    }

    private LuminusHome.Actions luminusActions() {
        return new LuminusHome.Actions() {
            @Override public void press() { sounds.play(sounds.press); }
            @Override public void showHome() { showLuminusHome(); }
            @Override public void launch(LuminusApps.App app) { openApp(app.component.flattenToString()); }
            @Override public void openAppInfo(LuminusApps.App app) {
                if (!start(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.fromParts("package", app.component.getPackageName(), null)))) {
                    showNotice("Android app settings are unavailable.");
                }
            }
            @Override public void openSettings() {
                closeTransient();
                if (isInstalled(V71Panel.SETTINGS)) {
                    openPanel(V71Panel.SETTINGS, "");
                } else if (!start(new Intent(Settings.ACTION_SETTINGS))) {
                    showNotice("Android settings are unavailable.");
                }
            }
            @Override public void openQuickSettings() {
                closeTransient();
                openPanel(V71Panel.QUICK_SETTINGS, "");
            }
            @Override public void openDeviceSetup() {
                if (!start(new Intent(Intent.ACTION_MAIN).setComponent(DEVICE_SETUP))) {
                    showNotice("Device setup cannot be opened on this image.");
                }
            }
            @Override public void openLegacyLibrary() {
                closeTransient();
                openPanel(V71Panel.LIBRARY, "");
            }
            @Override public boolean hasQuickSettings() { return isInstalled(V71Panel.QUICK_SETTINGS); }
            @Override public boolean hasDeviceSetup() { return isActivityInstalled(DEVICE_SETUP); }
            @Override public boolean hasLegacyLibrary() { return isInstalled(V71Panel.LIBRARY); }
        };
    }

    private boolean isActivityInstalled(ComponentName component) {
        try {
            getPackageManager().getActivityInfo(component, 0);
            return true;
        } catch (PackageManager.NameNotFoundException error) {
            return false;
        }
    }

    private LinearLayout buildCard(Pane pane) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setGravity(Gravity.CENTER);
        card.setPadding(dp(96), dp(48), dp(96), dp(48));
        card.setBackground(rounded(SURFACE, 32));
        card.setClickable(true);
        pane.cardTitle = text("", 24, TEXT);
        pane.cardTitle.setGravity(Gravity.CENTER);
        card.addView(pane.cardTitle);
        pane.cardText = text("", 14, TEXT_SECONDARY);
        pane.cardText.setGravity(Gravity.CENTER);
        pane.cardText.setPadding(0, dp(12), 0, dp(20));
        card.addView(pane.cardText);
        pane.cardActions = new LinearLayout(this);
        card.addView(pane.cardActions);
        return card;
    }

    /** Shows Luminus Home or the current v71 panel, or a card that says what is starting or why it failed. */
    private void render() {
        PanelSession session = current();
        boolean failed = failedOverlay != null;
        boolean ready = !failed && session != null && session.isVisible();
        boolean home = !failed && overlay == null && !legacyOpen;
        luminus.setActivePanel(failed ? failedOverlay : overlay != null ? overlay.panel
                : legacyOpen ? V71Panel.LIBRARY : null);
        String title;
        String detail;
        if (failed) {
            title = failedOverlay.title + " is unavailable";
            detail = overlayError;
        } else if (overlay != null) {
            title = "Starting " + overlay.panel.title;
            detail = "";
        } else if (library != null || libraryError == null) {
            title = "Starting the legacy v71 Library";
            detail = "";
        } else {
            title = "The legacy v71 Library is unavailable";
            detail = libraryError + guardianHint();
        }
        for (Pane pane : panes) {
            pane.panel.setSession(ready ? session : null);
            pane.home.setVisibility(home ? View.VISIBLE : View.GONE);
            pane.card.setVisibility(ready || home ? View.GONE : View.VISIBLE);
            pane.legacyBar.setVisibility(legacyOpen && overlay == null && !failed ? View.VISIBLE : View.GONE);
            pane.dock.setSession(v71DockVisible() ? anytime : null);
            pane.luminusDock.setVisibility(v71DockVisible() ? View.GONE : View.VISIBLE);
            boolean dockReady = visibleDock(pane) != null;
            // Hidden when Shell already runs in XR (virtual display): no nested shell from the dock.
            pane.xrShortcut.setVisibility(dockReady && !xrHost ? View.VISIBLE : View.GONE);
            if (dockReady) positionDockShortcut(pane);
            positionNotificationShortcut(pane);
            pane.cardTitle.setText(title);
            pane.cardText.setText(detail);
            pane.cardActions.removeAllViews();
            if (ready || home || detail.isEmpty()) continue;
            V71Panel retry = failed ? failedOverlay : V71Panel.LIBRARY;
            pane.cardActions.addView(button("Try again", null, () -> {
                libraryFailures = 0;
                openPanel(retry, "");
            }));
            pane.cardActions.addView(button("Luminus Home", null, () -> luminus.open(LuminusHome.Page.HOME)));
            pane.cardActions.addView(button("Android settings", null,
                    () -> start(new Intent(Settings.ACTION_SETTINGS))));
            pane.cardActions.addView(button("Android apps", null, this::toggleApps));
        }
    }

    /** The v71 dock belongs to the legacy route; the Luminus dock stands in while it starts or fails. */
    private boolean v71DockVisible() { return legacyOpen && anytime != null && anytime.isVisible(); }

    /** Placement of the dock being shown, or null while the v71 one has no size yet. */
    private DockGeometry visibleDock(Pane pane) {
        if (!v71DockVisible()) return luminusDockBounds;
        Bitmap frame = anytime.frame();
        if (frame == null || pane.dock.getWidth() <= 0 || pane.dock.getHeight() <= 0) return null;
        return DockGeometry.fit(pane.dock.getWidth(), pane.dock.getHeight(),
                Math.min(anytime.mainLayerWidth(), frame.getWidth()),
                Math.min(anytime.mainLayerHeight(), frame.getHeight()));
    }

    private void positionDockShortcut(Pane pane) {
        DockGeometry geometry = visibleDock(pane);
        if (geometry == null) return;
        FrameLayout.LayoutParams params = (FrameLayout.LayoutParams) pane.xrShortcut.getLayoutParams();
        params.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        params.bottomMargin = Math.round(geometry.shortcutBottomMargin(dp(8)));
        pane.xrShortcut.setLayoutParams(params);
    }

    private void positionNotificationShortcut(Pane pane) {
        FrameLayout.LayoutParams params = (FrameLayout.LayoutParams) pane.notificationShortcut.getLayoutParams();
        params.gravity = Gravity.BOTTOM | Gravity.END;
        params.rightMargin = dp(52);
        params.bottomMargin = dp(32);
        DockGeometry geometry = visibleDock(pane);
        if (geometry != null) {
            params.bottomMargin = Math.max(0, Math.round((geometry.bottom - geometry.top - dp(42)) / 2f));
        }
        pane.notificationShortcut.setLayoutParams(params);
    }

    private void openNotifications() {
        notificationsOpen = true;
        renderNotifications();
    }

    private void closeNotifications() {
        notificationsOpen = false;
        renderNotifications();
    }

    @Override public void onNotificationsChanged() { renderNotifications(); }

    private void renderNotifications() {
        if (panes.isEmpty()) return;
        List<NotificationEntry> entries = NotificationStore.snapshot();
        boolean accessGranted = notificationAccessGranted();
        boolean connected = NotificationStore.isConnected();
        for (Pane pane : panes) {
            if (pane.notificationShortcut != null) {
                pane.notificationShortcut.setText("\uD83D\uDD14 " + entries.size());
                pane.notificationShortcut.setContentDescription(entries.size() + " notifications");
            }
            if (pane.notifications != null) {
                pane.notifications.setNotifications(entries, accessGranted, connected);
                pane.notifications.show(notificationsOpen);
            }
        }
    }

    private boolean notificationAccessGranted() {
        String enabled = Settings.Secure.getString(getContentResolver(),
                "enabled_notification_listeners");
        if (enabled == null || enabled.isEmpty()) return false;
        ComponentName listener = new ComponentName(this, HzosNotificationListenerService.class);
        for (String value : enabled.split(":")) {
            if (listener.equals(ComponentName.unflattenFromString(value))) return true;
        }
        return false;
    }

    private void openNotificationAccessSettings() {
        if (!start(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))) {
            showNotice("Android notification access settings are unavailable.");
        }
    }

    private void openNotification(NotificationEntry entry) {
        if (entry.contentIntent == null) return;
        closeNotifications();
        try {
            entry.contentIntent.send(this, 0, null, null, handler, null, notificationActivityOptions());
        } catch (PendingIntent.CanceledException | RuntimeException error) {
            Log.w(TAG, "could not open notification from " + entry.packageName, error);
            showNotice("That notification can no longer be opened.");
        }
    }

    private void runNotificationAction(NotificationEntry.Action action) {
        closeNotifications();
        try {
            action.pendingIntent.send(this, 0, null, null, handler, null, notificationActivityOptions());
        } catch (PendingIntent.CanceledException | RuntimeException error) {
            Log.w(TAG, "notification action is no longer available", error);
            showNotice("That notification action is no longer available.");
        }
    }

    private android.os.Bundle notificationActivityOptions() {
        ActivityOptions options = ActivityOptions.makeBasic();
        if (xrHost) options.setLaunchDisplayId(getWindowManager().getDefaultDisplay().getDisplayId());
        return options.toBundle();
    }

    /** v71's Guardian client aborts its process when no Guardian service exists and this is not set. */
    private static String guardianHint() {
        try {
            Object value = Class.forName("android.os.SystemProperties").getMethod("get", String.class)
                    .invoke(null, "persist.oculus.guardian_disable");
            return "1".equals(value) ? "" : "\nThis image has no Guardian service, so "
                    + "persist.oculus.guardian_disable must be 1.";
        } catch (ReflectiveOperationException error) {
            return "";
        }
    }

    private void showNotice(String message) {
        handler.removeCallbacks(hideNotice);
        for (Pane pane : panes) {
            pane.notice.setText(message);
            pane.notice.setVisibility(View.VISIBLE);
        }
        handler.postDelayed(hideNotice, NOTICE_MS);
    }

    /** Plain list of Android launcher apps, so the image stays usable when no v71 panel runs. */
    private void toggleApps() {
        if (closeApps()) return;
        PackageManager packages = getPackageManager();
        List<ResolveInfo> apps = packages.queryIntentActivities(
                new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0);
        apps.removeIf(app -> getPackageName().equals(app.activityInfo.packageName));
        apps.sort((left, right) -> left.loadLabel(packages).toString()
                .compareToIgnoreCase(right.loadLabel(packages).toString()));
        for (Pane pane : panes) {
            LinearLayout list = new LinearLayout(this);
            list.setOrientation(LinearLayout.VERTICAL);
            list.setPadding(dp(24), dp(24), dp(24), dp(24));
            for (ResolveInfo app : apps) {
                ComponentName component = new ComponentName(app.activityInfo.packageName, app.activityInfo.name);
                TextView row = button(app.loadLabel(packages).toString(), null, () -> {
                    closeApps();
                    start(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                            .setComponent(component));
                });
                setIcon(row, app.loadIcon(packages), 32);
                list.addView(row, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(56)));
            }
            ScrollView scroller = new ScrollView(this);
            scroller.setBackground(rounded(0xFF1C1E20, 32));
            scroller.setClipToOutline(true);
            scroller.addView(list);
            pane.apps = scroller;
            pane.frame.addView(scroller, inPanelBounds());
        }
    }

    private boolean closeApps() {
        boolean open = false;
        for (Pane pane : panes) {
            if (pane.apps == null) continue;
            pane.frame.removeView(pane.apps);
            pane.apps = null;
            open = true;
        }
        return open;
    }

    private TextView text(String value, float size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_PX, dp(size));
        view.setTextColor(color);
        return view;
    }

    private TextView button(String label, String v71Icon, Runnable action) {
        TextView view = text(label, 14, TEXT);
        view.setGravity(Gravity.CENTER_VERTICAL);
        view.setPadding(dp(16), 0, dp(16), 0);
        view.setMinHeight(dp(40));
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(PRESSED), rounded(0x14FFFFFF, 20),
                rounded(0xFFFFFFFF, 20)));
        view.setFocusable(true);
        view.setOnClickListener(clicked -> {
            sounds.play(sounds.press);
            action.run();
        });
        Drawable icon = v71Icon == null ? null : v71Icon(v71Icon);
        if (icon != null) {
            icon.setTint(TEXT);
            setIcon(view, icon, 20);
        }
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                dp(40));
        params.setMargins(dp(4), 0, dp(4), 0);
        view.setLayoutParams(params);
        return view;
    }

    private void setIcon(TextView view, Drawable icon, int size) {
        icon.setBounds(0, 0, dp(size), dp(size));
        view.setCompoundDrawables(icon, null, null, null);
        view.setCompoundDrawablePadding(dp(8));
    }

    /** Reads an icon from the installed v71 Library instead of copying it into HZOS Shell. */
    private Drawable v71Icon(String name) {
        String source = V71Panel.LIBRARY.component.getPackageName();
        try {
            Resources resources = getPackageManager().getResourcesForApplication(source);
            int id = resources.getIdentifier(name, "drawable", source);
            return id == 0 ? null : resources.getDrawable(id, null).mutate();
        } catch (PackageManager.NameNotFoundException | RuntimeException error) {
            return null;
        }
    }

    private GradientDrawable rounded(int color, float radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        return shape;
    }

    private int resourceId(String name, String type) {
        return getResources().getIdentifier(name, type, getPackageName());
    }
}

