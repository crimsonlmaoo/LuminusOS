package com.hzos.flatxr;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.ActivityOptions;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ResolveInfo;
import android.content.res.Resources;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.SurfaceTexture;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.AudioManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;
import android.view.KeyEvent;
import android.view.Surface;
import android.view.WindowManager;

import java.io.InputStream;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * OpenXR client and XR window manager for HZOS.
 *
 * <p>With {@code --ez shell true} ("HZOS XR Shell") the v71 shell panel and the detached dock are world-locked
 * widgets rendered from one VirtualDisplay hosting HZOS Shell. Apps opened from HZOS Shell are routed here
 * ({@code OPEN_WINDOW}) and each gets its own VirtualDisplay + SurfaceTexture + XR window quad, so they never
 * cover the shell or the dock. Every app window has a title bar with a close button; closing it releases the
 * display and force-stops the app.
 */
public final class FlatXrActivity extends Activity {
    private static final String TAG = "FlatXr";
    private static final String RUNTIME = "com.oculus.systemdriver";
    private static final String SHELL_PACKAGE = "org.hzos.shell";
    private static final String SHELL_ACTIVITY = "org.hzos.shell.XrShellActivity";
    private static final int SHELL_WIDTH = 1920;
    private static final int SHELL_HEIGHT = 1080;
    private static final int MAX_APP_WINDOWS = 4;
    private static final int APP_WIDTH = 1280;
    private static final int APP_HEIGHT = 800;
    private static final int APP_DENSITY = 200;
    private static final long APP_HOLD_MS = 180L;
    private static final long XR_VOLUME_DOUBLE_TAP_MS = 280L;
    private static final long XR_VOLUME_HOLD_MS = 360L;
    private static final int ENVIRONMENT_MAX_WIDTH = 2048;
    private static final int ENVIRONMENT_MAX_HEIGHT = 1024;
    /**
     * DisplayManager.VIRTUAL_DISPLAY_FLAG_TRUSTED (system API, value 1 << 10). A public virtual display is
     * untrusted unless this is set, and untrusted displays only accept activities with
     * FLAG_ALLOW_EMBEDDED. Requires ADD_TRUSTED_DISPLAY (signature), which FlatXr holds via the platform key.
     */
    private static final int VIRTUAL_DISPLAY_FLAG_TRUSTED = 1 << 10;

    static FlatXrActivity active; // for broadcasts from the focused XR display / HZOS Shell and XrKeyService

    /** One app running in its own XR window (own VirtualDisplay + SurfaceTexture). */
    private static final class AppWindow {
        int slot;
        String pkg;
        int displayId;
        SurfaceTexture texture;
        Surface surface;
        VirtualDisplay display;
        volatile boolean closed;
        // Pointer injection: a quick press becomes one `input tap`; a hold/drag switches to motionevent.
        boolean downPending;
        boolean streamStarted;
        int downX, downY;
        Runnable holdTask;
    }

    private VirtualDisplay display; // shell-mode VirtualDisplay (released when the process exits)
    private SurfaceTexture shellTexture; // shell mode: producer side of HZOS XR shell frames
    private Surface shellSurface; // Surface(shellTexture), kept alive for the VirtualDisplay
    private boolean shell;

    private final AppWindow[] appWindows = new AppWindow[MAX_APP_WINDOWS];
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService inputExecutor = Executors.newSingleThreadExecutor();
    private boolean xrVolumeDown;
    private boolean xrVolumeHoldStarted;
    private boolean xrVolumeSecondTap;
    private Runnable xrVolumeTapTimeout;
    private Runnable xrVolumeHoldTimeout;

    static {
        System.loadLibrary("flatxr");
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        String library = getIntent().getStringExtra("runtime");
        if (library == null) {
            try {
                library = getPackageManager().getApplicationInfo(RUNTIME, 0).sourceDir
                        + "!/lib/arm64-v8a/libopenxr_forwardloader.so";
            } catch (android.content.pm.PackageManager.NameNotFoundException e) {
                Log.e(TAG, RUNTIME + " is not installed");
                finish();
                return;
            }
        }
        boolean desktop = getIntent().getBooleanExtra("desktop", false);
        boolean world = getIntent().getBooleanExtra("world", false);
        shell = getIntent().getBooleanExtra("shell", false);
        Log.i(TAG, "runtime library: " + library
                + (shell ? " (HZOS XR shell, world-locked LOCAL space)"
                        : world ? " (world-locked LOCAL space)" : ""));
        if (shell) {
            startShellDisplay();
            enableKeyService();
            loadEnvironmentPanorama();
        }
        active = this;
        nativeStart(library, desktop, world, shell);
    }

    @Override
    protected void onDestroy() {
        resetXrVolumeGesture();
        if (active == this) active = null;
        closeAllAppWindows();
        super.onDestroy();
        nativeStop(); // ends the process, which also releases the virtual display
    }

    /** Called by {@link ShellKeyReceiver}: Volume Down arrived on the focused XR shell window. */
    static void onShellVolumeKey(boolean down) {
        FlatXrActivity activity = active;
        if (activity == null || !activity.shell) return;
        activity.mainHandler.post(() -> activity.handleShellVolumeKey(down));
    }

    /**
     * Single short press clicks after the double-tap window; a double short press lowers system volume once.
     * A hold starts a real pointer press so head movement can drag or scroll content, or move a widget from
     * its title strip. This keeps one gesture path for the shell display and app-window key filter.
     */
    private void handleShellVolumeKey(boolean down) {
        if (!shell) return;
        if (down) {
            if (xrVolumeDown) return;
            xrVolumeDown = true;
            xrVolumeHoldStarted = false;
            xrVolumeSecondTap = xrVolumeTapTimeout != null;
            if (xrVolumeTapTimeout != null) {
                mainHandler.removeCallbacks(xrVolumeTapTimeout);
                xrVolumeTapTimeout = null;
            }
            final boolean secondTapCandidate = xrVolumeSecondTap;
            xrVolumeHoldTimeout = () -> {
                xrVolumeHoldTimeout = null;
                if (!xrVolumeDown) return;
                xrVolumeHoldStarted = true;
                xrVolumeSecondTap = false;
                Log.i(TAG, "volume down hold: XR drag/scroll");
                nativeShellKeyDown();
            };
            mainHandler.postDelayed(xrVolumeHoldTimeout, XR_VOLUME_HOLD_MS);
            Log.i(TAG, secondTapCandidate ? "volume down second press" : "volume down pressed");
            return;
        }

        if (!xrVolumeDown) return;
        xrVolumeDown = false;
        if (xrVolumeHoldTimeout != null) {
            mainHandler.removeCallbacks(xrVolumeHoldTimeout);
            xrVolumeHoldTimeout = null;
        }
        if (xrVolumeHoldStarted) {
            xrVolumeHoldStarted = false;
            nativeShellKeyUp();
            Log.i(TAG, "volume down hold released");
        } else if (xrVolumeSecondTap) {
            xrVolumeSecondTap = false;
            lowerSystemVolume();
        } else {
            xrVolumeTapTimeout = () -> {
                xrVolumeTapTimeout = null;
                if (!shell) return;
                Log.i(TAG, "single press: gaze click");
                nativeShellKeyDown();
                nativeShellKeyUp();
            };
            mainHandler.postDelayed(xrVolumeTapTimeout, XR_VOLUME_DOUBLE_TAP_MS);
        }
    }

    private void lowerSystemVolume() {
        AudioManager audio = (AudioManager) getSystemService(AUDIO_SERVICE);
        if (audio == null) {
            Log.w(TAG, "double press: AudioManager unavailable");
            return;
        }
        audio.adjustVolume(AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI);
        Log.i(TAG, "double press: system volume down");
    }

    private void resetXrVolumeGesture() {
        if (xrVolumeTapTimeout != null) mainHandler.removeCallbacks(xrVolumeTapTimeout);
        if (xrVolumeHoldTimeout != null) mainHandler.removeCallbacks(xrVolumeHoldTimeout);
        xrVolumeTapTimeout = null;
        xrVolumeHoldTimeout = null;
        if (xrVolumeHoldStarted) nativeShellKeyUp();
        xrVolumeDown = false;
        xrVolumeHoldStarted = false;
        xrVolumeSecondTap = false;
    }

    /** Called by {@link WindowCommandReceiver}: window-manager commands from HZOS Shell / adb. */
    static void onWindowCommand(Intent command) {
        final FlatXrActivity activity = active;
        if (activity == null || !activity.shell || command == null) return;
        String action = command.getAction();
        if ("com.hzos.flatxr.action.CLOSE_WINDOW".equals(action)) {
            int slot = command.getIntExtra("slot", -1);
            activity.mainHandler.post(() -> activity.closeAppWindow(slot));
            return;
        }
        if ("com.hzos.flatxr.action.CLOSE_ALL_WINDOWS".equals(action)) {
            activity.mainHandler.post(activity::closeAllAppWindows);
            return;
        }
        if (!"com.hzos.flatxr.action.OPEN_WINDOW".equals(action)) return;
        String uri = command.getStringExtra("uri");
        if (uri == null) return;
        try {
            final Intent launch = Intent.parseUri(uri, Intent.URI_INTENT_SCHEME);
            activity.mainHandler.post(() -> activity.openAppWindow(launch));
        } catch (Exception error) {
            Log.w(TAG, "bad OPEN_WINDOW uri: " + uri, error);
        }
    }

    /** Fallback key route; the focused shell and global key filter use the same gesture state machine. */
    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (shell && event.getKeyCode() == KeyEvent.KEYCODE_VOLUME_DOWN) {
            if (event.getAction() == KeyEvent.ACTION_DOWN) {
                if (event.getRepeatCount() == 0) {
                    onShellVolumeKey(true);
                }
            } else if (event.getAction() == KeyEvent.ACTION_UP) {
                onShellVolumeKey(false);
            }
            return true;
        }
        return super.dispatchKeyEvent(event);
    }

    /** Called from flatxr.cpp on the render thread: forwards a gaze-pointer MotionEvent to HZOS Shell. */
    @SuppressWarnings("unused")
    private void onShellPointer(int action, int x, int y, long downTime, long eventTime) {
        Intent intent = new Intent("org.hzos.shell.action.XR_POINTER");
        intent.setComponent(new ComponentName(SHELL_PACKAGE, "org.hzos.shell.XrInputReceiver"));
        intent.putExtra("action", action);
        intent.putExtra("x", x);
        intent.putExtra("y", y);
        intent.putExtra("downTime", downTime);
        intent.putExtra("eventTime", eventTime);
        sendBroadcast(intent);
    }

    /** Called from flatxr.cpp on the render thread when the gaze clicks an app window's close button. */
    @SuppressWarnings("unused")
    private void onCloseAppWindow(int slot) {
        Log.i(TAG, "close button clicked on app window slot=" + slot);
        mainHandler.post(() -> closeAppWindow(slot));
    }

    /** Called from flatxr.cpp on the render thread with a gaze pointer event for an app window content. */
    @SuppressWarnings("unused")
    private void onAppPointer(int slot, int action, int x, int y, long downTime, long eventTime) {
        if (slot < 0 || slot >= MAX_APP_WINDOWS) return;
        final AppWindow w = appWindows[slot];
        if (w == null || w.closed) return;
        synchronized (w) {
            if (action == 0) { // ACTION_DOWN
                w.downPending = true;
                w.streamStarted = false;
                w.downX = x;
                w.downY = y;
                final int sx = x, sy = y;
                w.holdTask = () -> {
                    synchronized (w) {
                        if (w.closed || !w.downPending || w.streamStarted) return;
                        w.downPending = false;
                        w.streamStarted = true;
                        w.holdTask = null;
                        execInput(w, "motionevent", "DOWN", String.valueOf(sx), String.valueOf(sy));
                    }
                };
                mainHandler.postDelayed(w.holdTask, APP_HOLD_MS);
            } else if (action == 2) { // ACTION_MOVE
                if (w.downPending && !w.streamStarted) {
                    cancelHold(w);
                    w.downPending = false;
                    w.streamStarted = true;
                    execInput(w, "motionevent", "DOWN", String.valueOf(w.downX), String.valueOf(w.downY));
                }
                if (w.streamStarted) execInput(w, "motionevent", "MOVE", String.valueOf(x), String.valueOf(y));
            } else if (action == 1) { // ACTION_UP
                cancelHold(w);
                if (!w.streamStarted) {
                    w.downPending = false;
                    execInput(w, "tap", String.valueOf(x), String.valueOf(y));
                } else {
                    w.streamStarted = false;
                    execInput(w, "motionevent", "UP", String.valueOf(x), String.valueOf(y));
                }
            }
        }
    }

    private void cancelHold(AppWindow w) {
        if (w.holdTask != null) {
            mainHandler.removeCallbacks(w.holdTask);
            w.holdTask = null;
        }
    }

    private void execInput(final AppWindow w, final String... args) {
        if (w.closed) return;
        inputExecutor.execute(() -> {
            if (w.closed) return;
            List<String> cmd = new ArrayList<>();
            cmd.add("/system/bin/input");
            cmd.add("-d");
            cmd.add(String.valueOf(w.displayId));
            for (String arg : args) cmd.add(arg);
            try {
                Process process = new ProcessBuilder(cmd).redirectErrorStream(true).start();
                StringBuilder out = new StringBuilder();
                try (InputStream in = process.getInputStream()) {
                    byte[] buf = new byte[256];
                    int n;
                    while ((n = in.read(buf)) != -1) out.append(new String(buf, 0, n));
                }
                int rc = process.waitFor();
                if (!"MOVE".equals(args[0])) {
                    Log.i(TAG, "app input " + String.join(" ", args) + " display=" + w.displayId + " rc=" + rc
                            + (out.length() > 0 ? " out=" + out.toString().trim() : ""));
                }
            } catch (Exception error) {
                Log.w(TAG, "app input failed: " + String.join(" ", cmd), error);
            }
        });
    }

    private void openAppWindow(Intent launch) {
        if (!shell || launch == null) {
            Log.w(TAG, "OPEN_WINDOW ignored (not a shell session): " + launch);
            return;
        }
        int slot = -1;
        for (int i = 0; i < MAX_APP_WINDOWS; i++) {
            if (appWindows[i] == null) {
                slot = i;
                break;
            }
        }
        if (slot < 0) {
            Log.w(TAG, "too many app windows; ignoring " + launch);
            return;
        }
        String pkg = launch.getPackage();
        ComponentName component = launch.getComponent();
        if (component != null) pkg = component.getPackageName();
        if (pkg == null) {
            ResolveInfo info = getPackageManager().resolveActivity(launch, 0);
            if (info != null && info.activityInfo != null) pkg = info.activityInfo.packageName;
        }
        AppWindow w = new AppWindow();
        w.slot = slot;
        w.pkg = pkg;
        w.texture = new SurfaceTexture(false);
        w.texture.setDefaultBufferSize(APP_WIDTH, APP_HEIGHT);
        w.surface = new Surface(w.texture);
        w.display = getSystemService(DisplayManager.class).createVirtualDisplay("HZOS app " + slot, APP_WIDTH,
                APP_HEIGHT, APP_DENSITY, w.surface, DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC
                        | DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY | VIRTUAL_DISPLAY_FLAG_TRUSTED);
        w.displayId = w.display.getDisplay().getDisplayId();
        appWindows[slot] = w;
        nativeAddAppWindow(slot, w.texture, w.displayId);
        Log.i(TAG, "opening app window slot=" + slot + " pkg=" + pkg + " display=" + w.displayId + " launch=" + launch);
        try {
            Intent i = new Intent(launch);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_MULTIPLE_TASK);
            ActivityOptions options = ActivityOptions.makeBasic();
            options.setLaunchDisplayId(w.displayId);
            startActivity(i, options.toBundle());
        } catch (RuntimeException error) {
            Log.e(TAG, "cannot launch " + pkg + " on display " + w.displayId, error);
            closeAppWindow(slot);
        }
    }

    private void closeAppWindow(int slot) {
        if (slot < 0 || slot >= MAX_APP_WINDOWS) return;
        final AppWindow w = appWindows[slot];
        if (w == null) return;
        appWindows[slot] = null;
        synchronized (w) {
            w.closed = true;
            cancelHold(w);
        }
        Log.i(TAG, "closing app window slot=" + slot + " pkg=" + w.pkg + " display=" + w.displayId);
        try {
            nativeRemoveAppWindow(slot);
        } catch (RuntimeException error) {
            Log.w(TAG, "nativeRemoveAppWindow failed", error);
        }
        try {
            if (w.display != null) w.display.release();
        } catch (RuntimeException error) {
            Log.w(TAG, "display release failed", error);
        }
        try {
            if (w.surface != null) w.surface.release();
        } catch (RuntimeException error) {
            Log.w(TAG, "surface release failed", error);
        }
        try {
            if (w.texture != null) w.texture.release();
        } catch (RuntimeException error) {
            Log.w(TAG, "texture release failed", error);
        }
        if (w.pkg != null && !w.pkg.equals(SHELL_PACKAGE) && !w.pkg.equals(getPackageName())) {
            forceStopApp(w.pkg);
        }
    }

    /**
     * Closing an app window really stops the app. {@code /system/bin/cmd activity} rejects callers that are not
     * shell/root (exit 255 with no output even for {@code get-current-user}), so call the activity service
     * through {@link ActivityManager#forceStopPackage}, which this platform-signed app may use via its
     * FORCE_STOP_PACKAGES permission. Falls back to the cmd binary only if the framework method is unavailable.
     */
    private void forceStopApp(final String pkg) {
        inputExecutor.execute(() -> {
            try {
                ActivityManager am = getSystemService(ActivityManager.class);
                Method method = ActivityManager.class.getMethod("forceStopPackage", String.class);
                method.invoke(am, pkg);
                Log.i(TAG, "force-stop " + pkg + " via ActivityManager.forceStopPackage");
                return;
            } catch (NoSuchMethodException error) {
                Log.w(TAG, "forceStopPackage(String) not available; trying forceStopPackageAsUser");
            } catch (Throwable error) {
                Throwable cause = error.getCause() != null ? error.getCause() : error;
                Log.w(TAG, "force-stop " + pkg + " failed via ActivityManager", cause);
                return;
            }
            try {
                ActivityManager am = getSystemService(ActivityManager.class);
                Method method = ActivityManager.class.getMethod("forceStopPackageAsUser", String.class, int.class);
                method.invoke(am, pkg, 0); // USER_SYSTEM: hzxr/HZOS run in the single user 0
                Log.i(TAG, "force-stop " + pkg + " via ActivityManager.forceStopPackageAsUser");
                return;
            } catch (NoSuchMethodException error) {
                Log.w(TAG, "forceStopPackageAsUser not available; trying cmd activity");
            } catch (Throwable error) {
                Throwable cause = error.getCause() != null ? error.getCause() : error;
                Log.w(TAG, "force-stop " + pkg + " failed via ActivityManager.forceStopPackageAsUser", cause);
                return;
            }
            try {
                Process process = new ProcessBuilder("/system/bin/cmd", "activity", "force-stop", pkg)
                        .redirectErrorStream(true).start();
                StringBuilder output = new StringBuilder();
                try (InputStream in = process.getInputStream()) {
                    byte[] buffer = new byte[512];
                    int n;
                    while ((n = in.read(buffer)) != -1) output.append(new String(buffer, 0, n));
                }
                int rc = process.waitFor();
                Log.i(TAG, "force-stop " + pkg + " cmd rc=" + rc + (rc == 0 ? "" : " out=" + output));
            } catch (Exception error) {
                Log.w(TAG, "force-stop failed for " + pkg, error);
            }
        });
    }

    private void closeAllAppWindows() {
        for (int i = 0; i < MAX_APP_WINDOWS; i++) {
            if (appWindows[i] != null) closeAppWindow(i);
        }
    }

    /** Enable the Volume Down accessibility key filter so gaze clicks work even when an app window has focus. */
    private void enableKeyService() {
        try {
            String service = getPackageName() + "/" + XrKeyService.class.getName();
            String current = Settings.Secure.getString(getContentResolver(),
                    Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            if (current == null || !current.contains(service)) {
                String next = (current == null || current.isEmpty()) ? service : current + ":" + service;
                Settings.Secure.putString(getContentResolver(),
                        Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES, next);
            }
            Settings.Secure.putInt(getContentResolver(), Settings.Secure.ACCESSIBILITY_ENABLED, 1);
            Log.i(TAG, "accessibility key filter enabled: " + service);
        } catch (RuntimeException error) {
            Log.w(TAG, "cannot enable key filter service", error);
        }
    }

    /** Shell mode: VirtualDisplay -> SurfaceTexture (created and attached to GL by flatxr.cpp). */
    private void startShellDisplay() {
        shellTexture = new SurfaceTexture(false);
        shellTexture.setDefaultBufferSize(SHELL_WIDTH, SHELL_HEIGHT);
        shellSurface = new Surface(shellTexture);
        // PUBLIC adds AUTO_MIRROR, which needs CAPTURE_VIDEO_OUTPUT unless OWN_CONTENT_ONLY clears it again,
        // so the display keeps OWN_CONTENT_ONLY. TRUSTED lets org.hzos.shell (another package) launch onto it.
        display = getSystemService(DisplayManager.class).createVirtualDisplay("HZOS XR shell", SHELL_WIDTH,
                SHELL_HEIGHT, 200, shellSurface, DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC
                        | DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY | VIRTUAL_DISPLAY_FLAG_TRUSTED);
        final int id = display.getDisplay().getDisplayId();
        Log.i(TAG, "virtual display id: " + id + " (shell)");
        nativeSetShellTexture(shellTexture);
        // startActivity() needs a Looper; onCreate is on the main thread.
        new Handler(Looper.getMainLooper()).post(() -> launchShell(id));
    }

    /** Desktop test mode: called on the render thread with the producer side of the quad's swapchain. */
    @SuppressWarnings("unused")
    private void onQuadSurface(Surface surface, int width, int height) {
        display = getSystemService(DisplayManager.class).createVirtualDisplay("HZOS flat", width, height, 200, surface,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC | DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY);
        Log.i(TAG, "virtual display id: " + display.getDisplay().getDisplayId());
    }

    private void launchShell(int displayId) {
        Intent intent = new Intent();
        intent.setComponent(new ComponentName(SHELL_PACKAGE, SHELL_ACTIVITY));
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_MULTIPLE_TASK);
        ActivityOptions options = ActivityOptions.makeBasic();
        options.setLaunchDisplayId(displayId);
        try {
            startActivity(intent, options.toBundle());
            Log.i(TAG, "launched " + SHELL_PACKAGE + "/" + SHELL_ACTIVITY + " on display " + displayId);
        } catch (RuntimeException error) {
            Log.e(TAG, "cannot launch HZOS XR shell on display " + displayId, error);
        }
    }

    /**
     * The v71 panorama is imported by ui/hzos-shell/build.py into that APK's generated raw resources. Read it
     * through PackageManager so the proprietary image remains in ignored build output and never enters this tree.
     */
    private void loadEnvironmentPanorama() {
        if (!nativeEnvironmentRequested()) return;
        Bitmap panorama = null;
        try {
            Resources resources = getPackageManager().getResourcesForApplication(SHELL_PACKAGE);
            int resourceId = resources.getIdentifier("hzos_environment", "raw", SHELL_PACKAGE);
            if (resourceId == 0) {
                Log.e(TAG, "environment underlay unavailable: org.hzos.shell has no hzos_environment resource; "
                        + "build ui/hzos-shell first");
                return;
            }
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            BitmapFactory.decodeResource(resources, resourceId, bounds);
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0
                    || Math.abs((bounds.outWidth / (float) bounds.outHeight) - 2.0f) > 0.02f) {
                Log.e(TAG, "environment underlay unavailable: panorama is not a valid 2:1 image");
                return;
            }
            BitmapFactory.Options options = new BitmapFactory.Options();
            options.inPreferredConfig = Bitmap.Config.ARGB_8888;
            while (bounds.outWidth / options.inSampleSize > ENVIRONMENT_MAX_WIDTH * 2
                    || bounds.outHeight / options.inSampleSize > ENVIRONMENT_MAX_HEIGHT * 2) {
                options.inSampleSize *= 2;
            }
            panorama = BitmapFactory.decodeResource(resources, resourceId, options);
            if (panorama == null) {
                Log.e(TAG, "environment underlay unavailable: could not decode hzos_environment");
                return;
            }
            float scale = Math.min(1.0f, Math.min(ENVIRONMENT_MAX_WIDTH / (float) panorama.getWidth(),
                    ENVIRONMENT_MAX_HEIGHT / (float) panorama.getHeight()));
            if (scale < 1.0f) {
                Bitmap scaled = Bitmap.createScaledBitmap(panorama,
                        Math.max(1, Math.round(panorama.getWidth() * scale)),
                        Math.max(1, Math.round(panorama.getHeight() * scale)), true);
                if (scaled != panorama) panorama.recycle();
                panorama = scaled;
            }
            int width = panorama.getWidth();
            int height = panorama.getHeight();
            int[] pixels = new int[width * height];
            panorama.getPixels(pixels, 0, width, 0, 0, width, height);
            nativeSetEnvironment(pixels, width, height);
            Log.i(TAG, "loaded local-only v71 equirect panorama " + width + "x" + height);
        } catch (Exception error) {
            Log.e(TAG, "environment underlay unavailable: could not read org.hzos.shell panorama resource", error);
        } finally {
            if (panorama != null && !panorama.isRecycled()) panorama.recycle();
        }
    }

    private native void nativeSetShellTexture(SurfaceTexture texture);

    private native void nativeAddAppWindow(int slot, SurfaceTexture texture, int displayId);

    private native void nativeRemoveAppWindow(int slot);

    private native void nativeShellKeyDown();

    private native void nativeShellKeyUp();

    private static native boolean nativeEnvironmentRequested();

    private native void nativeSetEnvironment(int[] pixels, int width, int height);

    private native void nativeStart(String runtimeLibrary, boolean desktop, boolean world, boolean shell);

    private native void nativeStop();
}
