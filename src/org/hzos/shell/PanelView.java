package org.hzos.shell;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.RectF;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.View;

/** Shows a hosted panel in one eye and forwards the pointer. Both eyes share one session. */
final class PanelView extends View {
    /** The panel moves 0.25 scroll units per unit it receives; one wheel notch should move 1. */
    private static final float SCROLL_GAIN = 4f;

    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final RectF bounds = new RectF();
    private final Rect source = new Rect();
    private PanelSession session;
    private boolean touchCaptured;

    PanelView(Context context) { super(context); }

    void setSession(PanelSession session) {
        if (this.session != session) touchCaptured = false;
        this.session = session;
        setContentDescription(session == null ? null : session.panel.title);
        invalidate();
    }

    @Override protected void onDraw(Canvas canvas) {
        Bitmap frame = session == null ? null : session.frame();
        if (frame == null || !canvas.isHardwareAccelerated()) return;
        if (session.panel.dock) {
            DockGeometry geometry = dockGeometry(frame);
            source.set(0, 0, geometry.sourceWidth, geometry.sourceHeight);
            bounds.set(geometry.left, geometry.top, geometry.right, geometry.bottom);
            canvas.drawBitmap(frame, source, bounds, paint);
        } else {
            bounds.set(0, 0, getWidth(), getHeight());
            canvas.drawBitmap(frame, null, bounds, paint);
        }
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        if (session == null || !session.isVisible()) return false;
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                if (session.panel.dock && !dockGeometry(session.frame()).contains(event.getX(), event.getY())) {
                    return false;
                }
                touchCaptured = true;
                point(event, true);
                return true;
            case MotionEvent.ACTION_MOVE:
                if (session.panel.dock && !touchCaptured) return false;
                point(event, true);
                return true;
            case MotionEvent.ACTION_UP:
                if (session.panel.dock && !touchCaptured) return false;
                point(event, false);
                session.removePointer();
                touchCaptured = false;
                return true;
            case MotionEvent.ACTION_CANCEL:
                session.removePointer();
                touchCaptured = false;
                return true;
            default:
                return true;
        }
    }

    @Override public boolean onHoverEvent(MotionEvent event) {
        if (session == null || !session.isVisible()) return false;
        if (session.panel.dock && event.getActionMasked() != MotionEvent.ACTION_HOVER_EXIT
                && !dockGeometry(session.frame()).contains(event.getX(), event.getY())) {
            session.removePointer();
            return false;
        }
        if (event.getActionMasked() == MotionEvent.ACTION_HOVER_EXIT) {
            // A button press also ends the hover; the touch events that follow carry on from here.
            if (event.getButtonState() == 0) session.removePointer();
        } else {
            point(event, false);
        }
        return true;
    }

    @Override public boolean onGenericMotionEvent(MotionEvent event) {
        if (session == null || event.getActionMasked() != MotionEvent.ACTION_SCROLL
                || !event.isFromSource(InputDevice.SOURCE_CLASS_POINTER)) return super.onGenericMotionEvent(event);
        point(event, false);
        session.scroll(event.getAxisValue(MotionEvent.AXIS_HSCROLL) * SCROLL_GAIN,
                event.getAxisValue(MotionEvent.AXIS_VSCROLL) * SCROLL_GAIN);
        return true;
    }

    private void point(MotionEvent event, boolean pressed) {
        if (session.panel.dock) {
            Bitmap frame = session.frame();
            if (frame == null) return;
            DockGeometry geometry = dockGeometry(frame);
            session.movePointer(geometry.sourceX(event.getX(), frame.getWidth()),
                    geometry.sourceY(event.getY(), frame.getHeight()), pressed);
            return;
        }
        float x = Math.max(0f, Math.min(1f, event.getX() / Math.max(1, getWidth())));
        float y = Math.max(0f, Math.min(1f, event.getY() / Math.max(1, getHeight())));
        session.movePointer(x, y, pressed);
    }

    private DockGeometry dockGeometry(Bitmap frame) {
        return DockGeometry.fit(getWidth(), getHeight(),
                Math.min(session.mainLayerWidth(), frame.getWidth()),
                Math.min(session.mainLayerHeight(), frame.getHeight()));
    }
}
