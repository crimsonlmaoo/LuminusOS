package org.hzos.shell;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.graphics.PixelFormat;
import android.hardware.HardwareBuffer;
import android.hardware.SyncFence;
import android.media.Image;
import android.media.ImageReader;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.ParcelFileDescriptor;
import android.os.RemoteException;
import android.os.SystemClock;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.util.Log;

import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;

/**
 * Hosts one real v71 panel service.
 *
 * The panel app draws its own Android views into the surface created here; this class only supplies
 * that surface, the pointer and the control socket, which is the part VrShell plays on stock v71.
 * Public methods run on the main thread.
 */
final class PanelSession implements ServiceConnection {
    interface Listener {
        void onPanelFrame(PanelSession session);
        void onPanelCommand(PanelSession session, String command);
        /** The panel is gone. Not called after {@link PanelSession#close()}. */
        void onPanelEnded(PanelSession session, String reason);
    }

    private static final String TAG = "HzosPanel";
    private static final String ACTION_SHELL_MAIN = "com.oculus.vrshell.SHELL_MAIN";
    private static final int MSG_CREATE_PANEL_APP = 2;

    private static final long BIND_TIMEOUT_MS = 15_000L;
    /** Covers creating the panel's views; a blocked panel main thread ends up here too. */
    private static final long REPLY_TIMEOUT_MS = 20_000L;
    private static final long WATCHDOG_MS = 1_000L;
    private static final long ACTIVE_FRAME_MS = 16L;
    private static final long IDLE_FRAME_MS = 66L;
    private static final long ACTIVE_WINDOW_MS = 750L;
    private static final int MAX_IMAGES = 5;

    final V71Panel panel;
    final int width;
    final int height;

    private final Context context;
    private final Listener listener;
    private final int densityDpi;
    private final String uri;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final HandlerThread imageThread = new HandlerThread("v71-panel-images");
    private final List<ImageReader> readers = new ArrayList<>();
    private final Object lock = new Object();

    // Guarded by lock.
    private final ArrayDeque<String> outgoing = new ArrayDeque<>();
    private final ArrayDeque<Pointer> pointers = new ArrayDeque<>();
    private Pointer pointer = Pointer.GONE;
    private float scrollX;
    private float scrollY;
    private boolean backPressed;
    private boolean foreground = true;
    private boolean closed;
    private long lastInputAt;

    private volatile Bitmap frame;
    private volatile int mainLayerWidth;
    private volatile int mainLayerHeight;
    private volatile long waitingSince;
    private volatile boolean visible;
    private volatile boolean configured;
    private ParcelFileDescriptor socket;
    private boolean bound;
    private long bindStartedAt;

    private static final class Pointer {
        static final Pointer GONE = new Pointer(0f, 0f, false, false);
        final float x;
        final float y;
        final boolean inside;
        final boolean pressed;

        Pointer(float x, float y, boolean inside, boolean pressed) {
            this.x = x;
            this.y = y;
            this.inside = inside;
            this.pressed = pressed;
        }

        boolean sameState(Pointer other) { return inside == other.inside && pressed == other.pressed; }
    }

    PanelSession(Context context, V71Panel panel, int densityDpi, String uri, Listener listener) {
        this.context = context.getApplicationContext();
        this.panel = panel;
        this.densityDpi = densityDpi;
        this.uri = uri;
        this.listener = listener;
        this.width = Math.round(V71Panel.WIDTH_DP * densityDpi / 160f);
        this.height = Math.round(V71Panel.HEIGHT_DP * densityDpi / 160f);
        this.mainLayerWidth = width;
        this.mainLayerHeight = height;
    }

    void start() {
        imageThread.start();
        Intent intent = new Intent(ACTION_SHELL_MAIN).setComponent(panel.component);
        bindStartedAt = SystemClock.elapsedRealtime();
        try {
            bound = context.bindService(intent, this, Context.BIND_AUTO_CREATE | Context.BIND_IMPORTANT);
        } catch (SecurityException error) {
            Log.w(TAG, "bind refused: " + panel, error);
            end("Android refused the connection. The panel APK must be the HZOS-hosted v71 build, signed "
                    + "with the same key as HZOS Shell.");
            return;
        }
        if (!bound) {
            // Android keeps the connection registered even when bindService returns false.
            bound = true;
            end(panel.component.getPackageName() + " is not installed.");
            return;
        }
        main.postDelayed(watchdog, WATCHDOG_MS);
    }

    void close() { shutDown(); }

    /** Latest frame, or null until the panel has drawn. */
    Bitmap frame() { return frame; }

    int mainLayerWidth() { return Math.max(1, Math.min(width, mainLayerWidth)); }

    int mainLayerHeight() { return Math.max(1, Math.min(height, mainLayerHeight)); }

    /** End a session when a panel has configured but failed to produce its first visible frame. */
    void fail(String reason) { end(reason); }

    boolean isVisible() { return visible && frame != null; }

    void setForeground(boolean value) {
        synchronized (lock) {
            if (foreground == value) return;
            foreground = value;
            // Before the first layer is shown the panel is already in its resumed state.
            if (visible || (panel.foregroundAfterConfigure && configured)) {
                outgoing.add(value ? "foreground" : "background");
            }
            pointers.clear();
            pointer = Pointer.GONE;
            lock.notifyAll();
        }
    }

    /** Pointer position in panel fractions, y down. */
    void movePointer(float x, float y, boolean pressed) { addPointer(new Pointer(x, y, true, pressed)); }

    void removePointer() { addPointer(Pointer.GONE); }

    private void addPointer(Pointer next) {
        synchronized (lock) {
            pointers.add(next);
            lastInputAt = SystemClock.elapsedRealtime();
            lock.notifyAll();
        }
    }

    void scroll(float x, float y) {
        synchronized (lock) {
            scrollX += x;
            scrollY += y;
            lastInputAt = SystemClock.elapsedRealtime();
            lock.notifyAll();
        }
    }

    void pressBack() {
        synchronized (lock) {
            backPressed = true;
            lastInputAt = SystemClock.elapsedRealtime();
            lock.notifyAll();
        }
    }

    void send(String message) {
        synchronized (lock) {
            outgoing.add(message);
            lastInputAt = SystemClock.elapsedRealtime();
            lock.notifyAll();
        }
    }

    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
        if (isClosed()) return;
        if (socket != null) {
            end("The panel process restarted.");
            return;
        }
        ParcelFileDescriptor remote = null;
        try {
            // VrShell uses AF_UNIX/SOCK_STREAM as well.
            ParcelFileDescriptor[] pair = ParcelFileDescriptor.createSocketPair();
            socket = pair[0];
            remote = pair[1];

            Bundle environment = new Bundle();
            environment.putString("_oc_shell_render_scale", Float.toString(densityDpi / 160f));
            if (!uri.isEmpty()) environment.putString("uri", uri);

            Bundle data = new Bundle();
            data.putParcelable("panelSurface", createMainReader().getSurface());
            for (String layer : panel.extraLayers) {
                data.putParcelable("panelSurface:" + layer, createIgnoredReader().getSurface());
            }
            data.putParcelable("panelServicePFD", remote);
            data.putBundle("panelBundle", environment);

            Message message = Message.obtain(null, MSG_CREATE_PANEL_APP);
            message.setData(data);
            waitingSince = SystemClock.elapsedRealtime();
            new Messenger(binder).send(message);
            Thread pump = new Thread(this::pump, "v71-panel-io");
            pump.start();
        } catch (IOException | RemoteException | RuntimeException error) {
            Log.w(TAG, "could not start " + panel, error);
            end("The panel could not be started: " + error.getMessage());
        } finally {
            closeQuietly(remote);
        }
    }

    @Override public void onServiceDisconnected(ComponentName name) { end("The panel process stopped."); }

    @Override public void onBindingDied(ComponentName name) { end("The panel package was replaced or stopped."); }

    @Override public void onNullBinding(ComponentName name) { end("The panel service refused the connection."); }

    private final Runnable watchdog = new Runnable() {
        @Override public void run() {
            if (isClosed()) return;
            long now = SystemClock.elapsedRealtime();
            long waiting = waitingSince;
            if (socket == null && now - bindStartedAt > BIND_TIMEOUT_MS) {
                end("The panel service did not start in time.");
            } else if (waiting != 0 && now - waiting > REPLY_TIMEOUT_MS) {
                end("The panel stopped responding.");
            } else {
                main.postDelayed(this, WATCHDOG_MS);
            }
        }
    };

    private boolean isClosed() {
        synchronized (lock) { return closed; }
    }

    private void end(final String reason) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post(() -> end(reason));
            return;
        }
        if (isClosed()) return;
        Log.w(TAG, panel + " ended: " + reason);
        shutDown();
        listener.onPanelEnded(this, reason);
    }

    private void shutDown() {
        synchronized (lock) {
            if (closed) return;
            closed = true;
            lock.notifyAll();
        }
        main.removeCallbacks(watchdog);
        if (socket != null) {
            try {
                // Unblocks the reader thread; the panel destroys itself when its end closes.
                Os.shutdown(socket.getFileDescriptor(), OsConstants.SHUT_RDWR);
            } catch (ErrnoException ignored) {
                // The panel side is already gone.
            }
            closeQuietly(socket);
        }
        if (bound) {
            bound = false;
            context.unbindService(this);
        }
        frame = null;
        if (imageThread.getLooper() == null) return;
        new Handler(imageThread.getLooper()).post(() -> {
            for (ImageReader reader : readers) reader.close();
            imageThread.quit();
        });
    }

    private static void closeQuietly(ParcelFileDescriptor descriptor) {
        if (descriptor == null) return;
        try {
            descriptor.close();
        } catch (IOException ignored) {
            // Nothing left to release.
        }
    }

    // ---- Panel pixels -------------------------------------------------------------------------

    private ImageReader createMainReader() {
        ImageReader reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, MAX_IMAGES,
                HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE);
        reader.setOnImageAvailableListener(new FrameSink(), new Handler(imageThread.getLooper()));
        readers.add(reader);
        return reader;
    }

    /** v71 draws the tile being dragged into its own layer; HZOS Shell does not show drag previews. */
    private ImageReader createIgnoredReader() {
        ImageReader reader = ImageReader.newInstance(width / 4, height / 4, PixelFormat.RGBA_8888, 2,
                HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE);
        reader.setOnImageAvailableListener(source -> {
            Image image = source.acquireLatestImage();
            if (image != null) image.close();
        }, new Handler(imageThread.getLooper()));
        readers.add(reader);
        return reader;
    }

    private final class FrameSink implements ImageReader.OnImageAvailableListener {
        /** Older images stay open until the render thread can no longer be sampling them. */
        private final ArrayDeque<Image> shown = new ArrayDeque<>();

        @Override public void onImageAvailable(ImageReader source) {
            Image image;
            try {
                image = source.acquireLatestImage();
            } catch (IllegalStateException error) {
                Log.w(TAG, "no free panel image", error);
                return;
            }
            if (image == null) return;
            waitUntilDrawn(image);
            try (HardwareBuffer buffer = image.getHardwareBuffer()) {
                Bitmap bitmap = buffer == null ? null
                        : Bitmap.wrapHardwareBuffer(buffer, ColorSpace.get(ColorSpace.Named.SRGB));
                if (bitmap == null || isClosed()) {
                    image.close();
                    return;
                }
                frame = bitmap;
            }
            shown.add(image);
            while (shown.size() > MAX_IMAGES - 2) shown.remove().close();
            main.post(() -> {
                if (!isClosed()) listener.onPanelFrame(PanelSession.this);
            });
        }

        private void waitUntilDrawn(Image image) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return;
            try (SyncFence fence = image.getFence()) {
                if (fence.isValid()) fence.await(Duration.ofMillis(100));
            } catch (IOException error) {
                Log.w(TAG, "panel frame fence unavailable", error);
            }
        }
    }

    // ---- Control socket -----------------------------------------------------------------------

    private void pump() {
        PanelWire.Reader reader = new PanelWire.Reader();
        byte[] buffer = new byte[128 * 1024];
        try {
            // The ParcelFileDescriptor owns the descriptor; these streams only borrow it.
            FileInputStream in = new FileInputStream(socket.getFileDescriptor());
            FileOutputStream out = new FileOutputStream(socket.getFileDescriptor());
            boolean configured = false;
            while (!configured) {
                for (String message : read(in, reader, buffer)) {
                    Log.i(TAG, panel + " " + message);
                    if (message.startsWith("layerResize " + PanelWire.MAIN_LAYER + " ")) {
                        recordMainLayerSize(message);
                    }
                    if (message.startsWith("configure ")) {
                        configured = true;
                        if (panel.foregroundAfterConfigure) {
                            synchronized (lock) {
                                outgoing.add(foreground ? "foreground" : "background");
                                lock.notifyAll();
                            }
                        }
                    }
                }
            }
            waitingSince = 0;
            for (List<String> batch = nextBatch(); batch != null; batch = nextBatch()) {
                waitingSince = SystemClock.elapsedRealtime();
                out.write(PanelWire.encode(batch));
                boolean answered = false;
                while (!answered) {
                    for (String message : read(in, reader, buffer)) {
                        answered |= PanelWire.endsReply(message);
                        handle(message);
                    }
                }
                waitingSince = 0;
            }
        } catch (IOException error) {
            end("The panel closed its connection.");
        }
    }

    private static List<String> read(FileInputStream in, PanelWire.Reader reader, byte[] buffer)
            throws IOException {
        int length = in.read(buffer);
        if (length <= 0) throw new IOException("end of stream");
        return reader.feed(buffer, length);
    }

    private void recordMainLayerSize(String message) {
        String[] fields = message.split("\\s+");
        if (fields.length < 4) return;
        try {
            int nextWidth = Integer.parseInt(fields[2]);
            int nextHeight = Integer.parseInt(fields[3]);
            if (nextWidth > 0 && nextHeight > 0) {
                mainLayerWidth = Math.min(width, nextWidth);
                mainLayerHeight = Math.min(height, nextHeight);
                main.post(() -> {
                    if (!isClosed()) listener.onPanelFrame(PanelSession.this);
                });
            }
        } catch (NumberFormatException error) {
            Log.w(TAG, "invalid main layer size from " + panel + ": " + message);
        }
    }

    /** Waits for the next frame time and collects what to send; null once the session is closed. */
    private List<String> nextBatch() {
        synchronized (lock) {
            long started = SystemClock.elapsedRealtime();
            while (!closed) {
                long now = SystemClock.elapsedRealtime();
                boolean active = !visible || !pointers.isEmpty() || now - lastInputAt < ACTIVE_WINDOW_MS;
                long remaining = started + (active ? ACTIVE_FRAME_MS : IDLE_FRAME_MS) - now;
                boolean paused = visible && !foreground && outgoing.isEmpty();
                if (!paused && remaining <= 0) break;
                try {
                    if (paused) lock.wait();
                    else lock.wait(remaining);
                } catch (InterruptedException error) {
                    return null;
                }
            }
            if (closed) return null;

            List<String> batch = new ArrayList<>(outgoing);
            outgoing.clear();
            Pointer next = pointers.poll();
            // Collapse plain movement, but never a press or release.
            while (next != null && next.sameState(pointer) && pointers.peek() != null
                    && pointers.peek().sameState(next)) next = pointers.poll();
            if (next != null) pointer = next;
            long buttons = pointer.pressed ? PanelWire.BUTTON_TOUCH : 0L;
            if (backPressed) buttons |= PanelWire.BUTTON_BACK;
            if (scrollX != 0f || scrollY != 0f) buttons |= PanelWire.BUTTON_JOYSTICK_MOVE;
            batch.add(PanelWire.layeredInput(PanelWire.MAIN_LAYER, pointer.x, 1f - pointer.y, buttons,
                    pointer.inside ? PanelWire.FLAGS_INSIDE : 0L, scrollX, scrollY));
            backPressed = false;
            scrollX = 0f;
            scrollY = 0f;
            return batch;
        }
    }

    private void handle(final String message) {
        if (message.equals("nop") || message.equals("swap") || message.startsWith("telemetry ")) return;
        Log.d(TAG, panel + " > " + (message.length() > 160 ? message.substring(0, 160) + "…" : message));
        if (message.startsWith("layerResize " + PanelWire.MAIN_LAYER + " ")) {
            recordMainLayerSize(message);
        } else if (message.equals("quitAndHide")) {
            end("The panel closed itself.");
        } else if (message.equals("layerVisibility " + PanelWire.MAIN_LAYER + " 1")) {
            synchronized (lock) {
                visible = true;
                outgoing.add(foreground ? "foreground" : "background");
            }
            // The first frame usually arrives before this message.
            main.post(() -> {
                if (!isClosed()) listener.onPanelFrame(PanelSession.this);
            });
        } else {
            main.post(() -> {
                if (!isClosed()) listener.onPanelCommand(PanelSession.this, message);
            });
        }
    }
}
