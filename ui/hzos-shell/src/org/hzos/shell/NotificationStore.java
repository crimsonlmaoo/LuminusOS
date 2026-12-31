package org.hzos.shell;

import android.os.Handler;
import android.os.Looper;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Process-local snapshot shared by the listener service and each Shell display. */
final class NotificationStore {
    interface Observer { void onNotificationsChanged(); }
    interface Dismisser { boolean dismiss(String key); }

    private static final Object LOCK = new Object();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Map<String, NotificationEntry> ENTRIES = new LinkedHashMap<>();
    private static final List<Observer> OBSERVERS = new ArrayList<>();
    private static WeakReference<Dismisser> dismisser = new WeakReference<>(null);
    private static boolean connected;

    private NotificationStore() { }

    static void setDismisser(Dismisser value, boolean isConnected) {
        synchronized (LOCK) {
            dismisser = new WeakReference<>(value);
            connected = isConnected;
        }
        changed();
    }

    static boolean isConnected() {
        synchronized (LOCK) { return connected; }
    }

    static boolean dismiss(String key) {
        Dismisser current;
        synchronized (LOCK) { current = dismisser.get(); }
        return current != null && current.dismiss(key);
    }

    static void replace(List<NotificationEntry> entries) {
        synchronized (LOCK) {
            ENTRIES.clear();
            for (NotificationEntry entry : entries) ENTRIES.put(entry.key, entry);
        }
        changed();
    }

    static void put(NotificationEntry entry) {
        synchronized (LOCK) { ENTRIES.put(entry.key, entry); }
        changed();
    }

    static void remove(String key) {
        synchronized (LOCK) { ENTRIES.remove(key); }
        changed();
    }

    static List<NotificationEntry> snapshot() {
        List<NotificationEntry> copy;
        synchronized (LOCK) { copy = new ArrayList<>(ENTRIES.values()); }
        Collections.sort(copy, new Comparator<NotificationEntry>() {
            @Override public int compare(NotificationEntry left, NotificationEntry right) {
                int byTime = Long.compare(right.postTime, left.postTime);
                return byTime != 0 ? byTime : Integer.compare(left.rank, right.rank);
            }
        });
        return copy;
    }

    static void addObserver(Observer observer) {
        synchronized (LOCK) {
            if (!OBSERVERS.contains(observer)) OBSERVERS.add(observer);
        }
        observer.onNotificationsChanged();
    }

    static void removeObserver(Observer observer) {
        synchronized (LOCK) { OBSERVERS.remove(observer); }
    }

    private static void changed() {
        MAIN.post(() -> {
            List<Observer> observers;
            synchronized (LOCK) { observers = new ArrayList<>(OBSERVERS); }
            for (Observer observer : observers) observer.onNotificationsChanged();
        });
    }
}
