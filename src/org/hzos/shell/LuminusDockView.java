package org.hzos.shell;

import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextClock;

/**
 * Luminus dock. It fills the strip of the v71 Navigator dock, because the XR client cuts exactly that
 * rectangle out of the frame and shows it as the detached dock.
 */
final class LuminusDockView extends FrameLayout {
    private final LuminusHome home;
    private final LuminusStyle.Item homeItem;
    private final LuminusStyle.Item appsItem;
    private final LuminusStyle.Item quickItem;
    private final LuminusStyle.Item settingsItem;
    private final LuminusStyle.Item legacyItem;

    LuminusDockView(LuminusStyle style, LuminusHome home) {
        super(style.context);
        this.home = home;
        setLayoutDirection(LAYOUT_DIRECTION_LTR);
        GradientDrawable bar = new GradientDrawable();
        bar.setColor(LuminusStyle.SIDEBAR);
        // Just inside the 24 px corners the XR client masks, so no backdrop shows between them.
        float radius = style.dp(18);
        bar.setCornerRadii(new float[] {radius, radius, radius, radius, 0f, 0f, 0f, 0f});
        setBackground(bar);
        setClickable(true);

        TextClock clock = new TextClock(style.context);
        clock.setTextColor(LuminusStyle.TEXT);
        clock.setTextSize(TypedValue.COMPLEX_UNIT_PX, style.dp(18));
        LayoutParams clockParams = new LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER_VERTICAL | Gravity.LEFT);
        clockParams.leftMargin = style.dp(64);
        addView(clock, clockParams);

        LinearLayout items = new LinearLayout(style.context);
        items.setPadding(style.dp(8), style.dp(8), style.dp(8), style.dp(8));
        items.setBackground(style.rounded(LuminusStyle.RAISED, 30));
        homeItem = add(style, items, "Home", R.drawable.ic_luminus_home,
                () -> home.open(LuminusHome.Page.HOME));
        appsItem = add(style, items, "Apps", R.drawable.ic_luminus_apps,
                () -> home.open(LuminusHome.Page.APPS));
        quickItem = add(style, items, "Quick", R.drawable.ic_luminus_quick, home.actions::openQuickSettings);
        quickItem.setContentDescription("Quick settings");
        settingsItem = add(style, items, "Settings", R.drawable.ic_luminus_settings, home.actions::openSettings);
        legacyItem = add(style, items, "Legacy", R.drawable.ic_luminus_legacy, home.actions::openLegacyLibrary);
        legacyItem.setContentDescription("Legacy v71 Library, compatibility route");
        addView(items, new LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));
    }

    private LuminusStyle.Item add(LuminusStyle style, LinearLayout items, String label, int icon, Runnable action) {
        LuminusStyle.Item item = style.column(label, icon, () -> {
            home.actions.press();
            action.run();
        });
        items.addView(item, new LinearLayout.LayoutParams(style.dp(84), ViewGroup.LayoutParams.WRAP_CONTENT));
        return item;
    }

    void bind() {
        V71Panel panel = home.activePanel();
        homeItem.setActive(panel == null && home.page() == LuminusHome.Page.HOME);
        appsItem.setActive(panel == null && home.page() == LuminusHome.Page.APPS);
        quickItem.setActive(panel == V71Panel.QUICK_SETTINGS);
        settingsItem.setActive(panel == V71Panel.SETTINGS);
        legacyItem.setActive(panel == V71Panel.LIBRARY);
        quickItem.setVisibility(home.quickSettings ? View.VISIBLE : View.GONE);
        legacyItem.setVisibility(home.legacyLibrary ? View.VISIBLE : View.GONE);
    }
}
