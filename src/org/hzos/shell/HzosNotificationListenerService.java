package org.hzos.shell;

import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.hardware.display.DisplayManager;
import android.os.PowerManager;
import android.os.UserHandle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import android.view.Display;

import java.util.ArrayList;
import java.util.List;

/** Android's standard listener endpoint. Access is granted only by the user in Android Settings. */
public final class HzosNotificationListenerService extends NotificationListenerService
        implements NotificationStore.Dismisser {
    private static final String TAG = "HzosNotifications";
    private boolean connected;

    private final BroadcastReceiver displayStateReceiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            refreshActive(getCurrentRanking());
        }
    };

    @Override public void onCreate() {
        super.onCreate();
        IntentFilter filter = new IntentFilter();
        filter.addAction(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON);
        filter.addAction(Intent.ACTION_USER_PRESENT);
        registerReceiver(displayStateReceiver, filter);
    }

    @Override public void onListenerConnected() {
        super.onListenerConnected();
        connected = true;
        NotificationStore.setDismisser(this, true);
        refreshActive(getCurrentRanking());
        Log.i(TAG, "listener connected; active notifications synchronized");
    }

    @Override public void onListenerDisconnected() {
        connected = false;
        NotificationStore.replace(new ArrayList<>());
        NotificationStore.setDismisser(null, false);
        super.onListenerDisconnected();
        Log.i(TAG, "listener disconnected");
    }

    @Override public void onNotificationPosted(StatusBarNotification sbn, RankingMap rankingMap) {
        NotificationEntry entry = entry(sbn, rankingMap);
        if (entry == null) return;
        NotificationStore.put(entry);
        Log.i(TAG, "notification posted package=" + entry.packageName);
    }

    @Override public void onNotificationRemoved(StatusBarNotification sbn, RankingMap rankingMap,
                                                int reason) {
        if (sbn != null) NotificationStore.remove(sbn.getKey());
        Log.i(TAG, "notification removed reason=" + reason);
    }

    @Override public void onNotificationRankingUpdate(RankingMap rankingMap) {
        refreshActive(rankingMap);
        Log.i(TAG, "notification ranking updated");
    }

    @Override public void onDestroy() {
        if (connected) NotificationStore.setDismisser(null, false);
        try {
            unregisterReceiver(displayStateReceiver);
        } catch (IllegalArgumentException ignored) { }
        super.onDestroy();
    }

    @Override public boolean dismiss(String key) {
        if (!connected || key == null) return false;
        try {
            cancelNotification(key);
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "could not dismiss notification", error);
            return false;
        }
    }

    private void refreshActive(RankingMap rankingMap) {
        if (!connected) return;
        StatusBarNotification[] active;
        try {
            active = getActiveNotifications();
        } catch (RuntimeException error) {
            Log.w(TAG, "could not load active notifications", error);
            return;
        }
        List<NotificationEntry> entries = new ArrayList<>();
        if (active != null) {
            for (StatusBarNotification sbn : active) {
                NotificationEntry entry = entry(sbn, rankingMap);
                if (entry != null) entries.add(entry);
            }
        }
        NotificationStore.replace(entries);
    }

    private NotificationEntry entry(StatusBarNotification sbn, RankingMap rankingMap) {
        if (sbn == null || sbn.getNotification() == null) return null;
        Notification notification = sbn.getNotification();
        Ranking ranking = new Ranking();
        int rank = Integer.MAX_VALUE;
        int importance = NotificationManagerImportance.DEFAULT;
        int visibility = notification.visibility;
        if (rankingMap != null && rankingMap.getRanking(sbn.getKey(), ranking)) {
            rank = ranking.getRank();
            importance = ranking.getImportance();
            int override = ranking.getLockscreenVisibilityOverride();
            if (override != Ranking.VISIBILITY_NO_OVERRIDE) visibility = override;
        }
        String packageName = sbn.getPackageName();
        String appName = applicationName(packageName);
        String channelId = notification.getChannelId();
        String channelName = channelName(packageName, sbn.getUser(), channelId);
        return NotificationEntry.create(sbn.getKey(), packageName, appName,
                channelId == null ? "" : channelId, channelName, sbn.getGroupKey(), notification,
                sbn.getPostTime(), rank, importance, visibility, redactPrivateContent());
    }

    private String applicationName(String packageName) {
        try {
            PackageManager packages = getPackageManager();
            ApplicationInfo info = packages.getApplicationInfo(packageName, 0);
            CharSequence label = packages.getApplicationLabel(info);
            return label == null ? packageName : label.toString();
        } catch (PackageManager.NameNotFoundException | RuntimeException error) {
            return packageName;
        }
    }

    private String channelName(String packageName, UserHandle user, String channelId) {
        if (channelId == null || channelId.isEmpty()) return "";
        try {
            List<NotificationChannel> channels = getNotificationChannels(packageName, user);
            if (channels == null) return "";
            for (NotificationChannel channel : channels) {
                if (channelId.equals(channel.getId())) {
                    CharSequence name = channel.getName();
                    return name == null ? "" : name.toString();
                }
            }
            return "";
        } catch (RuntimeException error) {
            return "";
        }
    }

    private boolean redactPrivateContent() {
        KeyguardManager keyguard = getSystemService(KeyguardManager.class);
        PowerManager power = getSystemService(PowerManager.class);
        DisplayManager displays = getSystemService(DisplayManager.class);
        Display display = displays == null ? null : displays.getDisplay(Display.DEFAULT_DISPLAY);
        boolean dozing = display != null && (display.getState() == Display.STATE_DOZE
                || display.getState() == Display.STATE_DOZE_SUSPEND);
        return (keyguard != null && (keyguard.isDeviceLocked() || keyguard.isKeyguardLocked()))
                || dozing || (power != null && !power.isInteractive());
    }

    /** Kept local to this source so no hidden importance constants are needed. */
    private static final class NotificationManagerImportance {
        static final int DEFAULT = 3;
    }
}
