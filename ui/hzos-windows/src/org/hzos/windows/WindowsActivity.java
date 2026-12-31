package org.hzos.windows;

import android.app.Activity;
import android.app.ActivityOptions;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Point;
import android.graphics.Rect;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

public final class WindowsActivity extends Activity {
    private static final int FREEFORM_MODE = 5;
    private static final String CALCULATOR = "org.hzos.apps.calculator";
    private static final String CALENDAR = "org.hzos.apps.calendar";
    private static final String NOTES = "org.hzos.apps.notes";
    private static final String CLOCK = "org.hzos.apps.clock";

    private static final int COLOR_BG = 0xFF0B1020;
    private static final int COLOR_CARD = 0xFF151D31;
    private static final int COLOR_TEXT = 0xFFF4F6FC;
    private static final int COLOR_MUTED = 0xFFADB8CC;
    private static final int COLOR_ACCENT = 0xFF6C7CFF;

    private TextView status;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Window window = getWindow();
        window.setStatusBarColor(COLOR_BG);
        window.setNavigationBarColor(COLOR_BG);
        window.getDecorView().setSystemUiVisibility(0);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(COLOR_BG);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(24), dp(22), dp(24), dp(24));
        scroll.addView(page, new ScrollView.LayoutParams(
                ScrollView.LayoutParams.MATCH_PARENT, ScrollView.LayoutParams.WRAP_CONTENT));

        addText(page, "HZOS WINDOWS", 13, COLOR_ACCENT, true, dp(2));
        addText(page, "Movable Android app windows", 25, COLOR_TEXT, true, dp(8));
        addText(page, "Launches exported HZOS sample apps in Android freeform tasks. Use each window's caption to move it and drag an edge or corner to resize it.",
                15, COLOR_MUTED, false, dp(18));

        addText(page, "Open one window", 17, COLOR_TEXT, true, dp(12));
        addButton(page, "Calculator - left", (view) -> openWindow(CALCULATOR, "Calculator", 0));
        addButton(page, "Calendar - right", (view) -> openWindow(CALENDAR, "Calendar", 1));
        addButton(page, "Notes - left", (view) -> openWindow(NOTES, "Notes", 0));
        addButton(page, "Clock - right", (view) -> openWindow(CLOCK, "Clock", 1));

        addText(page, "Side-by-side demo", 17, COLOR_TEXT, true, dp(14));
        addButton(page, "Open Calculator + Calendar", (view) -> openPair());

        status = new TextView(this);
        status.setTextColor(COLOR_MUTED);
        status.setTextSize(13);
        status.setText("Ready. The sample apps must already be installed.");
        status.setGravity(Gravity.CENTER_VERTICAL);
        status.setPadding(dp(14), dp(12), dp(14), dp(12));
        status.setBackgroundColor(COLOR_CARD);
        LinearLayout.LayoutParams statusParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        statusParams.topMargin = dp(12);
        page.addView(status, statusParams);

        addText(page, "Freeform mode is requested with windowingMode=5 and launch bounds. Android applies its own minimum size and may adjust the rectangles to fit the display.",
                12, COLOR_MUTED, false, dp(14));
        setContentView(scroll);
    }

    private void openPair() {
        openWindow(CALCULATOR, "Calculator", 0);
        openWindow(CALENDAR, "Calendar", 1);
    }

    private void openWindow(String packageName, String label, int side) {
        PackageManager packageManager = getPackageManager();
        Intent launch = packageManager.getLaunchIntentForPackage(packageName);
        if (launch == null) {
            status.setText(label + " is not installed. Build and install ui/hzos-testapps first.");
            return;
        }

        Rect bounds = windowBounds(side);
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_MULTIPLE_TASK);
        ActivityOptions options = ActivityOptions.makeBasic();
        options.setLaunchBounds(bounds);
        Bundle bundle = options.toBundle();
        // Android 14 on the HZOS GSI accepts this framework option from a normal app.
        bundle.putInt("android.activity.windowingMode", FREEFORM_MODE);

        status.setText("Requested " + label + " in freeform: " + bounds.flattenToString()
                + ". Move it by the caption; resize an edge or corner.");
        try {
            startActivity(launch, bundle);
        } catch (ActivityNotFoundException | SecurityException error) {
            status.setText("Could not launch " + label + ": " + error.getMessage());
        }
    }

    private Rect windowBounds(int side) {
        Point display = new Point();
        getWindowManager().getDefaultDisplay().getRealSize(display);
        int width = Math.max(display.x, dp(480));
        int height = Math.max(display.y, dp(320));
        int margin = dp(20);
        int gap = dp(12);
        int availableWidth = Math.max(dp(420), width - margin * 2 - gap);
        int windowWidth = availableWidth / 2;
        int windowHeight = Math.min(height - margin * 2, dp(560));
        int left = margin + (side == 0 ? 0 : windowWidth + gap);
        int top = margin;
        return new Rect(left, top, left + windowWidth, top + windowHeight);
    }

    private void addText(LinearLayout parent, String value, int sizeSp, int color,
                         boolean bold, int topMargin) {
        TextView text = new TextView(this);
        text.setText(value);
        text.setTextColor(color);
        text.setTextSize(sizeSp);
        if (bold) {
            text.setTypeface(null, android.graphics.Typeface.BOLD);
        }
        text.setLineSpacing(dp(3), 1.0f);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.topMargin = topMargin;
        parent.addView(text, params);
    }

    private void addButton(LinearLayout parent, String label, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextColor(COLOR_TEXT);
        button.setTextSize(15);
        button.setAllCaps(false);
        button.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
        button.setBackgroundTintList(ColorStateList.valueOf(COLOR_ACCENT));
        button.setOnClickListener(action);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48));
        params.topMargin = dp(8);
        parent.addView(button, params);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
