package org.hzos.shell;

import android.app.Notification;
import android.app.PendingIntent;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Immutable, Shell-owned notification data safe to render on the current display. */
final class NotificationEntry {
    static final class Action {
        final String title;
        final PendingIntent pendingIntent;

        Action(String title, PendingIntent pendingIntent) {
            this.title = title;
            this.pendingIntent = pendingIntent;
        }
    }

    final String key;
    final String packageName;
    final String appName;
    final String channelId;
    final String channelName;
    final String groupKey;
    final String title;
    final String text;
    final PendingIntent contentIntent;
    final List<Action> actions;
    final long postTime;
    final int rank;
    final int importance;
    final int visibility;
    final boolean groupSummary;
    final boolean contentHidden;
    final boolean actionsHidden;

    private NotificationEntry(String key, String packageName, String appName, String channelId,
                              String channelName, String groupKey, String title, String text,
                              PendingIntent contentIntent, List<Action> actions, long postTime,
                              int rank, int importance, int visibility, boolean groupSummary,
                              boolean contentHidden, boolean actionsHidden) {
        this.key = key;
        this.packageName = packageName;
        this.appName = appName;
        this.channelId = channelId;
        this.channelName = channelName;
        this.groupKey = groupKey;
        this.title = title;
        this.text = text;
        this.contentIntent = contentIntent;
        this.actions = Collections.unmodifiableList(new ArrayList<>(actions));
        this.postTime = postTime;
        this.rank = rank;
        this.importance = importance;
        this.visibility = visibility;
        this.groupSummary = groupSummary;
        this.contentHidden = contentHidden;
        this.actionsHidden = actionsHidden;
    }

    static NotificationEntry create(String key, String packageName, String appName,
                                    String channelId, String channelName, String groupKey,
                                    Notification notification, long postTime, int rank,
                                    int importance, int visibility, boolean redactPrivate) {
        boolean secret = visibility == Notification.VISIBILITY_SECRET;
        boolean privateSuppressed = redactPrivate && visibility != Notification.VISIBILITY_PUBLIC;
        Notification displayNotification = notification;
        if (secret) {
            displayNotification = null;
        } else if (privateSuppressed) {
            displayNotification = notification.publicVersion;
        }

        boolean contentHidden = displayNotification == null;
        boolean actionsHidden = secret || privateSuppressed;
        String safeTitle = contentHidden ? "Content hidden" : text(displayNotification, Notification.EXTRA_TITLE);
        String safeText = contentHidden ? "" : notificationText(displayNotification);
        String safeChannelName = actionsHidden ? "" : channelName;
        List<Action> actions = new ArrayList<>();
        Notification.Action[] sourceActions = notification.actions;
        if (sourceActions != null) {
            for (Notification.Action action : sourceActions) {
                if (action == null || action.actionIntent == null) continue;
                CharSequence label = action.title;
                actions.add(new Action(actionsHidden || label == null ? "Action" : label.toString(),
                        action.actionIntent));
            }
        }
        return new NotificationEntry(key, packageName, appName, channelId, safeChannelName,
                groupKey, safeTitle, safeText, notification.contentIntent, actions, postTime,
                rank, importance, visibility, (notification.flags & Notification.FLAG_GROUP_SUMMARY) != 0,
                contentHidden, actionsHidden);
    }

    private static String notificationText(Notification notification) {
        CharSequence value = notification.extras == null ? null
                : notification.extras.getCharSequence(Notification.EXTRA_TEXT);
        if ((value == null || value.length() == 0) && notification.extras != null) {
            value = notification.extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
        }
        return value == null ? "" : value.toString();
    }

    private static String text(Notification notification, String key) {
        CharSequence value = notification.extras == null ? null : notification.extras.getCharSequence(key);
        return value == null ? "" : value.toString();
    }
}
