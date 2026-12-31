package org.hzos.shell;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.widget.TextView;

/** Colors, sizes and basic controls shared by the Luminus Home panel and dock. */
final class LuminusStyle {
    static final int BASE = 0xFF15171D;
    static final int SIDEBAR = 0xFF101217;
    static final int RAISED = 0xFF242731;
    static final int TEXT = 0xFFF4F2ED;
    static final int MUTED = 0xFFA6ABB8;
    static final int ACCENT = 0xFFFFC66B;
    private static final int ON_ACCENT = 0xFF1B1408;
    private static final int PRESSED = 0x40FFFFFF;

    final Context context;
    private final Typeface medium = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    private final int densityDpi;

    LuminusStyle(Context context, int densityDpi) {
        this.context = context;
        this.densityDpi = densityDpi;
    }

    /** Panel dp, the same unit ShellActivity uses, so the layout scales with the panel and not the display. */
    int dp(float value) { return Math.round(value * densityDpi / 160f); }

    TextView text(String value, float size, int color) {
        TextView view = new TextView(context);
        applyText(view, value, size, color);
        return view;
    }

    TextView title(String value, float size) {
        TextView view = text(value, size, TEXT);
        view.setTypeface(medium);
        return view;
    }

    private void applyText(TextView view, String value, float size, int color) {
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_PX, dp(size));
        view.setTextColor(color);
        view.setSingleLine(true);
        view.setEllipsize(TextUtils.TruncateAt.END);
    }

    GradientDrawable rounded(int color, float radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        return shape;
    }

    RippleDrawable pressable(Drawable content, float radius) {
        return new RippleDrawable(ColorStateList.valueOf(PRESSED), content, rounded(0xFFFFFFFF, radius));
    }

    /** Icon beside the label, for the sidebar and for buttons. An icon of 0 means none. */
    Item row(String label, int icon, int idleFill, Runnable action) {
        Item item = new Item(label, 14, icon, idleFill, action);
        item.setCompoundDrawablesRelative(item.icon, null, null, null);
        item.setCompoundDrawablePadding(dp(10));
        item.setGravity(Gravity.CENTER_VERTICAL);
        item.setPadding(dp(16), 0, dp(16), 0);
        return item;
    }

    /** Icon above the label, for the dock. */
    Item column(String label, int icon, Runnable action) {
        Item item = new Item(label, 12, icon, 0, action);
        item.setCompoundDrawablesRelative(null, item.icon, null, null);
        item.setCompoundDrawablePadding(dp(4));
        item.setGravity(Gravity.CENTER_HORIZONTAL);
        item.setPadding(dp(8), dp(10), dp(8), dp(8));
        return item;
    }

    /** A control that can be shown as the active one. */
    final class Item extends TextView {
        private static final float RADIUS_DP = 22f;

        private final Drawable icon;
        private final GradientDrawable fill;
        private final int idleFill;

        private Item(String label, float size, int iconResource, int idleFill, Runnable action) {
            super(LuminusStyle.this.context);
            this.idleFill = idleFill;
            applyText(this, label, size, TEXT);
            setTypeface(medium);
            icon = iconResource == 0 ? null : getContext().getDrawable(iconResource).mutate();
            if (icon != null) icon.setBounds(0, 0, dp(22), dp(22));
            fill = rounded(idleFill, RADIUS_DP);
            setBackground(pressable(fill, RADIUS_DP));
            setFocusable(true);
            setOnClickListener(clicked -> action.run());
            setActive(false);
        }

        void setActive(boolean active) {
            int color = active ? ON_ACCENT : TEXT;
            fill.setColor(active ? ACCENT : idleFill);
            setTextColor(color);
            if (icon != null) icon.setTint(color);
            setSelected(active);
        }
    }
}
