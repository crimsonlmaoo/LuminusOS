package org.hzos.shell;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.List;

/** Shell-owned notification feed, rendered in the same view tree in flat and XR Shell modes. */
final class NotificationSurface extends FrameLayout {
    interface Actions {
        void open(NotificationEntry entry);
        void run(NotificationEntry.Action action);
        void dismiss(String key);
        void enableAccess();
        void close();
    }

    private static final int TEXT = 0xFFF2F2F2;
    private static final int SECONDARY = 0xFFB8BCC2;
    private static final int SURFACE = 0xFF1C1E20;
    private static final int PRESSED = 0x40FFFFFF;
    private final Actions actions;
    private final LinearLayout card;
    private final TextView heading;
    private final TextView accessStatus;
    private final TextView accessButton;
    private final TextView empty;
    private final LinearLayout notifications;

    NotificationSurface(Context context, Actions actions) {
        super(context);
        this.actions = actions;
        setBackgroundColor(0xA6000000);
        setClickable(true);
        setFocusable(true);

        card = new LinearLayout(context);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(shape(SURFACE, 28));
        card.setPadding(dp(24), dp(16), dp(24), dp(20));
        FrameLayout.LayoutParams cardParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        addView(card, cardParams);

        LinearLayout header = new LinearLayout(context);
        header.setGravity(Gravity.CENTER_VERTICAL);
        heading = text("Notifications", 23, TEXT);
        heading.setTypeface(null, android.graphics.Typeface.BOLD);
        header.addView(heading, new LinearLayout.LayoutParams(0, dp(48), 1f));
        TextView close = button("Close", actions::close);
        close.setContentDescription("Close notifications");
        header.addView(close, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(42)));
        card.addView(header);

        accessStatus = text("", 13, SECONDARY);
        accessStatus.setPadding(0, dp(2), 0, dp(6));
        card.addView(accessStatus);
        accessButton = button("Enable notification access", actions::enableAccess);
        accessButton.setContentDescription("Open Android notification access settings");
        card.addView(accessButton, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(42)));

        ScrollView scroller = new ScrollView(context);
        scroller.setFillViewport(true);
        notifications = new LinearLayout(context);
        notifications.setOrientation(LinearLayout.VERTICAL);
        notifications.setPadding(0, dp(8), 0, dp(4));
        scroller.addView(notifications, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        card.addView(scroller, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        empty = text("No notifications", 16, SECONDARY);
        empty.setGravity(Gravity.CENTER);
        empty.setPadding(dp(24), dp(24), dp(24), dp(24));
    }

    void show(boolean visible) {
        setVisibility(visible ? View.VISIBLE : View.GONE);
        if (visible) requestFocus();
    }

    void setNotifications(List<NotificationEntry> entries, boolean accessGranted, boolean connected) {
        heading.setText(entries.isEmpty() ? "Notifications" : "Notifications Â· " + entries.size());
        accessButton.setVisibility(accessGranted ? View.GONE : View.VISIBLE);
        if (!accessGranted) {
            accessStatus.setText("Enable LuminusOS Home in Android notification access settings to receive notifications.");
        } else if (!connected) {
            accessStatus.setText("Notification access is enabled. Waiting for Android's listener connection.");
        } else {
            accessStatus.setText("Android notifications");
        }
        notifications.removeAllViews();
        if (entries.isEmpty()) {
            empty.setText(accessGranted ? "No notifications" : "No notifications yet");
            notifications.addView(empty, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
            return;
        }
        for (NotificationEntry entry : entries) notifications.addView(row(entry));
    }

    private View row(NotificationEntry entry) {
        LinearLayout row = new LinearLayout(getContext());
        row.setOrientation(LinearLayout.VERTICAL);
        row.setPadding(dp(16), dp(12), dp(16), dp(12));
        row.setBackground(shape(0xFF292C2F, 18));
        LinearLayout.LayoutParams rowParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rowParams.bottomMargin = dp(10);
        notifications.addView(row, rowParams);

        LinearLayout top = new LinearLayout(getContext());
        top.setGravity(Gravity.CENTER_VERTICAL);
        TextView app = text(entry.appName, 13, SECONDARY);
        top.addView(app, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView dismiss = smallButton("Dismiss", () -> actions.dismiss(entry.key));
        dismiss.setContentDescription("Dismiss notification from " + entry.appName);
        top.addView(dismiss);
        row.addView(top);

        String channel = entry.channelName.isEmpty() ? "" : " Â· " + entry.channelName;
        TextView identity = text(entry.packageName + channel, 11, SECONDARY);
        identity.setPadding(0, dp(3), 0, dp(4));
        row.addView(identity);
        TextView title = text(entry.title.isEmpty() ? "Notification" : entry.title, 17, TEXT);
        title.setTypeface(null, android.graphics.Typeface.BOLD);
        row.addView(title);
        if (!entry.text.isEmpty()) {
            TextView body = text(entry.text, 14, TEXT);
            body.setPadding(0, dp(4), 0, 0);
            row.addView(body);
        }
        if (!entry.actionsHidden && !entry.actions.isEmpty()) {
            LinearLayout actionRow = new LinearLayout(getContext());
            actionRow.setGravity(Gravity.CENTER_VERTICAL);
            actionRow.setPadding(0, dp(8), 0, 0);
            for (NotificationEntry.Action action : entry.actions) {
                TextView button = smallButton(action.title, () -> actions.run(action));
                actionRow.addView(button, new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT, dp(38)));
            }
            row.addView(actionRow);
        }
        if (entry.contentIntent != null) {
            row.setClickable(true);
            row.setFocusable(true);
            row.setOnClickListener(view -> actions.open(entry));
            row.setContentDescription("Open notification from " + entry.appName + ": " + entry.title);
        }
        return row;
    }

    private TextView smallButton(String label, Runnable action) {
        TextView view = button(label, action);
        view.setTextSize(12);
        view.setPadding(dp(12), 0, dp(12), 0);
        return view;
    }

    private TextView button(String label, Runnable action) {
        TextView view = text(label, 14, TEXT);
        view.setGravity(Gravity.CENTER);
        view.setPadding(dp(14), 0, dp(14), 0);
        view.setMinHeight(dp(38));
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(PRESSED), shape(0x24FFFFFF, 18),
                shape(0xFFFFFFFF, 18)));
        view.setFocusable(true);
        view.setOnClickListener(clicked -> action.run());
        return view;
    }

    private TextView text(String value, float size, int color) {
        TextView view = new TextView(getContext());
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        return view;
    }

    private GradientDrawable shape(int color, float radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(dp(radius));
        return drawable;
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}

