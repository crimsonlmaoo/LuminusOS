package org.hzos.shell;

/** Bottom-aligned aspect-preserving placement for the v71 dock's cropped layer. */
final class DockGeometry {
    final float left;
    final float top;
    final float right;
    final float bottom;
    final int sourceWidth;
    final int sourceHeight;

    private DockGeometry(float left, float top, float right, float bottom,
                         int sourceWidth, int sourceHeight) {
        this.left = left;
        this.top = top;
        this.right = right;
        this.bottom = bottom;
        this.sourceWidth = sourceWidth;
        this.sourceHeight = sourceHeight;
    }

    static DockGeometry fit(float paneWidth, float paneHeight, int sourceWidth, int sourceHeight) {
        int safeWidth = Math.max(1, sourceWidth);
        int safeHeight = Math.max(1, sourceHeight);
        float width = Math.max(1f, paneWidth);
        float height = width * safeHeight / safeWidth;
        if (height > paneHeight) {
            height = Math.max(1f, paneHeight);
            width = height * safeWidth / safeHeight;
        }
        float left = (paneWidth - width) / 2f;
        float bottom = paneHeight;
        return new DockGeometry(left, bottom - height, left + width, bottom, safeWidth, safeHeight);
    }

    boolean contains(float x, float y) {
        return x >= left && x <= right && y >= top && y <= bottom;
    }

    /** Parent bottom margin that places a shortcut just above the dock crop. */
    float shortcutBottomMargin(float gap) {
        return Math.max(0f, bottom - top + gap);
    }

    float sourceX(float x, int frameWidth) {
        return clamp((x - left) / Math.max(1f, right - left)) * sourceWidth / Math.max(1f, frameWidth);
    }

    float sourceY(float y, int frameHeight) {
        return clamp((y - top) / Math.max(1f, bottom - top)) * sourceHeight / Math.max(1f, frameHeight);
    }

    private static float clamp(float value) { return Math.max(0f, Math.min(1f, value)); }
}
