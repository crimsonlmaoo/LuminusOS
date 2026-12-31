package org.hzos.shell;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.BitmapRegionDecoder;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.util.Log;
import android.view.View;

import java.io.IOException;
import java.io.InputStream;

/**
 * Backdrop for one eye: the forward view of the 360-degree skybox that v71's ShellEnv ships. It is a
 * flat crop; there is no head tracking behind it. Without the staged asset the backdrop stays plain.
 */
final class EnvironmentView extends View {
    private static final String TAG = "HzosShell";
    /** Part of the 360-degree image that fills one eye. */
    private static final float FIELD_OF_VIEW = 90f / 360f;
    /** Keeps the panel the brightest thing in view. */
    private static final int DIM = 0x59000000;

    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final Rect target = new Rect();
    private final Bitmap sky;

    EnvironmentView(Context context, Bitmap sky) {
        super(context);
        this.sky = sky;
    }

    static Bitmap load(Context context, int resource) {
        if (resource == 0) return null;
        try (InputStream stream = context.getResources().openRawResource(resource)) {
            BitmapRegionDecoder decoder = BitmapRegionDecoder.newInstance(stream, false);
            if (decoder == null) return null;
            int side = Math.min(Math.round(decoder.getWidth() * FIELD_OF_VIEW), decoder.getHeight());
            int left = (decoder.getWidth() - side) / 2;
            int top = (decoder.getHeight() - side) / 2;
            BitmapFactory.Options options = new BitmapFactory.Options();
            options.inPreferredConfig = Bitmap.Config.RGB_565;
            Bitmap bitmap = decoder.decodeRegion(new Rect(left, top, left + side, top + side), options);
            decoder.recycle();
            return bitmap;
        } catch (IOException | RuntimeException | OutOfMemoryError error) {
            Log.w(TAG, "v71 skybox unavailable", error);
            return null;
        }
    }

    @Override protected void onDraw(Canvas canvas) {
        if (sky == null) return;
        int side = Math.max(getWidth(), getHeight());
        target.set((getWidth() - side) / 2, (getHeight() - side) / 2,
                (getWidth() + side) / 2, (getHeight() + side) / 2);
        canvas.drawBitmap(sky, null, target, paint);
        canvas.drawColor(DIM);
    }
}
