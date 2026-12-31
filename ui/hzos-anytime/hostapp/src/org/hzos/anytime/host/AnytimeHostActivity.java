package org.hzos.anytime.host;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ColorSpace;
import android.graphics.Paint;
import android.graphics.RectF;
import android.hardware.HardwareBuffer;
import android.media.Image;
import android.media.ImageReader;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Message;
import android.os.Messenger;
import android.os.ParcelFileDescriptor;
import android.os.RemoteException;
import android.os.SystemClock;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.util.Log;
import android.view.MotionEvent;
import android.view.Surface;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** Standalone single-pane preview for the genuine v71 Anytime dock. */
public final class AnytimeHostActivity extends Activity {
    private static final String TAG = "HzosAnytimeHost";
    private static final String ACTION_SHELL_MAIN = "com.oculus.vrshell.SHELL_MAIN";
    private static final ComponentName PANEL = new ComponentName(
            "com.oculus.systemux", "com.oculus.panelapp.anytimeui.AnytimeUIPanelService");
    private static final String[] EXTRA_LAYERS = {
            "debugToolsLayer", "dropTargetLayer", "toast", "draggable", "backgroundControlsLayer"
    };

    private PreviewView preview;
    private PanelSession session;
    private String status = "Binding v71 Anytime UI…";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        window.setFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN, WindowManager.LayoutParams.FLAG_FULLSCREEN);
        window.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        preview = new PreviewView(this);
        setContentView(preview);
        session = new PanelSession(this);
        session.start();
    }

    @Override public void onDestroy() {
        if (session != null) session.close();
        super.onDestroy();
    }

    private void updateStatus(String value) {
        status = value;
        runOnUiThread(() -> { if (preview != null) preview.invalidate(); });
    }

    private final class PreviewView extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        private volatile Bitmap bitmap;
        private float touchU;
        private float touchV;
        private boolean touching;

        PreviewView(Context context) { super(context); setFocusable(true); }

        void setFrame(Bitmap value) { bitmap = value; postInvalidateOnAnimation(); }

        float pointerU() { return touchU; }
        float pointerV() { return touchV; }
        boolean pointerInside() { return touching; }
        boolean pointerDown() { return touching; }

        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            float width = getWidth();
            float height = getHeight();
            canvas.drawColor(Color.rgb(18, 20, 26));
            paint.setColor(Color.rgb(27, 33, 44));
            canvas.drawOval(-width * 0.2f, height * 0.36f, width * 0.72f, height * 1.34f, paint);
            paint.setColor(Color.rgb(31, 27, 41));
            canvas.drawOval(width * 0.42f, -height * 0.22f, width * 1.25f, height * 0.74f, paint);
            paint.setColor(Color.argb(110, 8, 10, 14));
            canvas.drawRect(0, 0, width, height, paint);

            Bitmap current = bitmap;
            if (current != null && !current.isRecycled()) {
                float dstHeight = width * current.getHeight() / (float) current.getWidth();
                RectF destination = new RectF(0f, height - dstHeight, width, height);
                paint.setColor(Color.WHITE);
                paint.setAlpha(255);
                canvas.drawBitmap(current, null, destination, paint);
            }
            paint.setColor(Color.argb(210, 232, 238, 247));
            paint.setTextSize(Math.max(14f, getResources().getDisplayMetrics().density * 14f));
            canvas.drawText(status, 20f, 30f, paint);
        }

        @Override public boolean onTouchEvent(MotionEvent event) {
            float width = Math.max(1f, getWidth());
            float height = Math.max(1f, getHeight());
            float dstHeight = width * 640f / 1024f;
            float top = height - dstHeight;
            touchU = Math.max(0f, Math.min(1f, event.getX() / width));
            touchV = Math.max(0f, Math.min(1f, (event.getY() - top) / dstHeight));
            touching = event.getActionMasked() != MotionEvent.ACTION_UP
                    && event.getActionMasked() != MotionEvent.ACTION_CANCEL
                    && event.getY() >= top && event.getY() <= height;
            if (event.getActionMasked() == MotionEvent.ACTION_DOWN
                    || event.getActionMasked() == MotionEvent.ACTION_MOVE
                    || event.getActionMasked() == MotionEvent.ACTION_UP
                    || event.getActionMasked() == MotionEvent.ACTION_CANCEL) {
                return true;
            }
            return super.onTouchEvent(event);
        }
    }

    private final class PanelSession implements ServiceConnection {
        private static final int MSG_CREATE_PANEL_APP = 2;
        private static final int WIDTH_DP = 1024;
        private static final int HEIGHT_DP = 640;
        private static final int MAX_IMAGES = 5;
        private final Context context = getApplicationContext();
        private final Handler main = new Handler(getMainLooper());
        private final HandlerThread imageThread = new HandlerThread("aui-host-images");
        private final ArrayList<ImageReader> readers = new ArrayList<>();
        private volatile boolean closed;
        private volatile boolean visible;
        private volatile ParcelFileDescriptor socket;
        private boolean bound;
        private int renderWidth;
        private int renderHeight;
        private int densityDpi;

        PanelSession(Context ignored) { }

        void start() {
            densityDpi = getResources().getDisplayMetrics().densityDpi;
            if (densityDpi <= 0) densityDpi = 160;
            renderWidth = Math.round(WIDTH_DP * densityDpi / 160f);
            renderHeight = Math.round(HEIGHT_DP * densityDpi / 160f);
            imageThread.start();
            Intent intent = new Intent(ACTION_SHELL_MAIN).setComponent(PANEL);
            try {
                bound = context.bindService(intent, this, Context.BIND_AUTO_CREATE | Context.BIND_IMPORTANT);
            } catch (SecurityException error) {
                Log.e(TAG, "bind refused; install HZOS Shell and hosted SystemUX with the same debug key", error);
                updateStatus("Bind refused: install Shell + hosted SystemUX with the HZOS debug key");
                return;
            }
            if (!bound) updateStatus("AnytimeUIPanelService not found");
        }

        void close() {
            closed = true;
            if (socket != null) {
                try { Os.shutdown(socket.getFileDescriptor(), OsConstants.SHUT_RDWR); }
                catch (ErrnoException ignored) { }
                try { socket.close(); } catch (IOException ignored) { }
            }
            if (bound) {
                bound = false;
                try { context.unbindService(this); } catch (IllegalArgumentException ignored) { }
            }
            if (imageThread.getLooper() != null) {
                new Handler(imageThread.getLooper()).post(() -> {
                    for (ImageReader reader : readers) reader.close();
                    imageThread.quitSafely();
                });
            }
        }

        @Override public void onServiceConnected(ComponentName name, IBinder binder) {
            if (closed) return;
            ParcelFileDescriptor remote = null;
            try {
                ParcelFileDescriptor[] pair = ParcelFileDescriptor.createSocketPair();
                socket = pair[0];
                remote = pair[1];
                Bundle data = new Bundle();
                data.putParcelable("panelSurface", createReader(renderWidth, renderHeight, true).getSurface());
                for (String layer : EXTRA_LAYERS) {
                    data.putParcelable("panelSurface:" + layer,
                            createReader(Math.max(1, renderWidth / 4), Math.max(1, renderHeight / 4), false).getSurface());
                }
                data.putParcelable("panelServicePFD", remote);
                Bundle environment = new Bundle();
                environment.putString("_oc_shell_render_scale", Float.toString(densityDpi / 160f));
                data.putBundle("panelBundle", environment);
                Message create = Message.obtain(null, MSG_CREATE_PANEL_APP);
                create.setData(data);
                new Messenger(binder).send(create);
                Thread pump = new Thread(this::pump, "aui-host-panel-io");
                pump.start();
                updateStatus("Anytime service connected; waiting for configure…");
            } catch (IOException | RemoteException | RuntimeException error) {
                Log.e(TAG, "could not create Anytime panel", error);
                updateStatus("Panel startup failed: " + error.getClass().getSimpleName());
                close();
            } finally {
                if (remote != null) try { remote.close(); } catch (IOException ignored) { }
            }
        }

        @Override public void onServiceDisconnected(ComponentName name) {
            updateStatus("Anytime service disconnected");
        }

        @Override public void onBindingDied(ComponentName name) {
            updateStatus("Anytime service binding died");
        }

        @Override public void onNullBinding(ComponentName name) {
            updateStatus("Anytime service refused binding");
        }

        private int lastFrameWidth;
        private int lastFrameHeight;

        /** Trims fully transparent margins: AnytimeUI draws its 1065x85 dock inside a larger surface. */
        private Bitmap cropToAlpha(Bitmap source) {
            int width = source.getWidth();
            int height = source.getHeight();
            int[] pixels = new int[width * height];
            source.getPixels(pixels, 0, width, 0, 0, width, height);
            int minX = width, minY = height, maxX = -1, maxY = -1;
            for (int y = 0; y < height; y++) {
                int row = y * width;
                for (int x = 0; x < width; x++) {
                    if ((pixels[row + x] >>> 24) > 8) {
                        if (x < minX) minX = x;
                        if (x > maxX) maxX = x;
                        if (y < minY) minY = y;
                        if (y > maxY) maxY = y;
                    }
                }
            }
            if (maxX < minX || maxY < minY) return null;
            return Bitmap.createBitmap(source, minX, minY, maxX - minX + 1, maxY - minY + 1);
        }

        private ImageReader createReader(int width, int height, boolean show) {
            ImageReader reader = ImageReader.newInstance(width, height, android.graphics.PixelFormat.RGBA_8888,
                    show ? MAX_IMAGES : 2, HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE);
            reader.setOnImageAvailableListener(source -> {
                Image image = null;
                try {
                    image = source.acquireLatestImage();
                    if (image == null) return;
                    if (show && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        HardwareBuffer buffer = image.getHardwareBuffer();
                        Bitmap wrapped = buffer == null ? null
                                : Bitmap.wrapHardwareBuffer(buffer, ColorSpace.get(ColorSpace.Named.SRGB));
                        Bitmap copy = wrapped == null ? null : wrapped.copy(Bitmap.Config.ARGB_8888, false);
                        if (wrapped != null) wrapped.recycle();
                        if (copy != null) {
                            image.close();
                            image = null;
                            Bitmap content = cropToAlpha(copy);
                            copy.recycle();
                            if (content != null) {
                                if (content != preview.bitmap && (lastFrameWidth != content.getWidth()
                                        || lastFrameHeight != content.getHeight())) {
                                    lastFrameWidth = content.getWidth();
                                    lastFrameHeight = content.getHeight();
                                    Log.i(TAG, "panel frame content " + lastFrameWidth + "x" + lastFrameHeight);
                                }
                                Bitmap old = preview.bitmap;
                                preview.setFrame(content);
                                if (old != null && !old.isRecycled() && old != content) old.recycle();
                                visible = true;
                                updateStatus("v71 Anytime dock " + content.getWidth() + "x" + content.getHeight());
                            } else if (!visible) {
                                updateStatus("panel frames are empty (transparent)");
                            }
                        }
                    }
                } catch (RuntimeException error) {
                    Log.w(TAG, "could not acquire v71 panel frame", error);
                } finally {
                    if (image != null) image.close();
                }
            }, new Handler(imageThread.getLooper()));
            readers.add(reader);
            return reader;
        }

        private void pump() {
            SocketReader reader = new SocketReader();
            byte[] bytes = new byte[64 * 1024];
            try {
                FileInputStream in = new FileInputStream(socket.getFileDescriptor());
                FileOutputStream out = new FileOutputStream(socket.getFileDescriptor());
                boolean configured = false;
                while (!closed && !configured) {
                    for (String command : read(in, reader, bytes)) {
                        Log.i(TAG, "panel > " + command);
                        if (command.startsWith("configure ")) {
                            configured = true;
                            updateStatus("Configured: " + command);
                        } else handle(command);
                    }
                }
                // HZOS Shell's panel host announces foreground/background lifecycle on the socket;
                // AnytimeUI's BarView does not start drawing until it receives "foreground".
                out.write("foreground\0".getBytes(StandardCharsets.UTF_8));
                while (!closed) {
                    float u = preview == null ? 0f : preview.pointerU();
                    float v = preview == null ? 0f : 1f - preview.pointerV();
                    long buttons = preview != null && preview.pointerDown() ? (1L << 22) : 0L;
                    long flags = preview != null && preview.pointerInside() ? 3L : 0L;
                    String input = String.format(Locale.ROOT,
                            "layeredInput #main %f %f %d %d %f %f %f", u, v, buttons, flags, 0f, 0f, 0f);
                    out.write((input + "\0").getBytes(StandardCharsets.UTF_8));
                    long deadline = SystemClock.elapsedRealtime() + 80;
                    boolean answered = false;
                    while (!closed && !answered && SystemClock.elapsedRealtime() < deadline) {
                        for (String command : read(in, reader, bytes)) {
                            if (command.equals("nop") || command.equals("swap") || command.equals("quitAndHide"))
                                answered = true;
                            handle(command);
                        }
                    }
                    if (!answered) Thread.sleep(16L);
                    else Thread.sleep(16L);
                }
            } catch (IOException error) {
                if (!closed) {
                    Log.e(TAG, "panel socket closed", error);
                    updateStatus("Panel socket closed: " + error.getMessage());
                }
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
            }
        }

        private void handle(String command) {
            if (command.equals("nop") || command.equals("swap") || command.startsWith("telemetry ")) return;
            Log.i(TAG, "panel > " + command);
            if (command.equals("layerVisibility #main 1")) {
                visible = true;
                updateStatus("v71 Anytime dock is visible");
            } else if (command.startsWith("launch ")) {
                launch(command.substring("launch ".length()));
            } else if (command.equals("quitAndHide")) {
                updateStatus("Anytime panel asked to hide");
            }
        }

        private void launch(String payload) {
            try {
                JSONObject object = new JSONObject(payload);
                String componentName = object.optString("componentName", "");
                String uri = object.optString("uri", "");
                Intent intent = new Intent(Intent.ACTION_VIEW);
                if (!uri.isEmpty()) intent.setData(android.net.Uri.parse(uri));
                ComponentName component = ComponentName.unflattenFromString(componentName);
                if (component != null) intent.setComponent(component);
                else if (!componentName.isEmpty() && !componentName.startsWith("systemux://")) {
                    Intent app = getPackageManager().getLaunchIntentForPackage(componentName);
                    if (app != null) intent = app;
                }
                if (component == null && intent.getData() == null && componentName.startsWith("systemux://"))
                    intent.setData(android.net.Uri.parse(componentName));
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                final Intent launchIntent = intent;
                runOnUiThread(() -> {
                    try { startActivity(launchIntent); }
                    catch (RuntimeException error) { updateStatus("Launch failed: " + error.getMessage()); }
                });
            } catch (Exception error) {
                Log.w(TAG, "could not parse launch command: " + payload, error);
            }
        }
    }

    private static List<String> read(FileInputStream in, SocketReader reader, byte[] bytes) throws IOException {
        int count = in.read(bytes);
        if (count <= 0) throw new IOException("end of stream");
        return reader.feed(bytes, count);
    }

    private static final class SocketReader {
        private final ByteArrayOutputStream partial = new ByteArrayOutputStream();
        List<String> feed(byte[] data, int length) {
            ArrayList<String> messages = new ArrayList<>();
            int start = 0;
            for (int i = 0; i < length; i++) {
                if (data[i] != 0) continue;
                partial.write(data, start, i - start);
                if (partial.size() > 0) messages.add(new String(partial.toByteArray(), StandardCharsets.UTF_8));
                partial.reset();
                start = i + 1;
            }
            partial.write(data, start, length - start);
            return messages;
        }
    }
}
