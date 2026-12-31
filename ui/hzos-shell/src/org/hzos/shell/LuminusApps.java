package org.hzos.shell;

import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.drawable.Drawable;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.text.format.DateUtils;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Installed apps, and which of them were opened from this shell.
 *
 * The shell keeps the history itself, in its private storage, so it needs no usage-access permission.
 * Labels and icons are read on a worker thread; everything else is main thread only.
 */
final class LuminusApps {
    interface Listener { void onAppsChanged(); }

    static final class App {
        final ComponentName component;
        final String label;
        /** Null when the app has no usable icon. */
        final Bitmap icon;
        /** Dark color taken from the icon, for the surfaces behind it. */
        final int tint;
        final boolean system;

        App(ComponentName component, String label, Bitmap icon, int tint, boolean system) {
            this.component = component;
            this.label = label;
            this.icon = icon;
            this.tint = tint;
            this.system = system;
        }
    }

    private static final class Launch {
        /** Flattened component, or a package name when the caller did not name an activity. */
        final String target;
        final long time;

        Launch(String target, long time) {
            this.target = target;
            this.time = time;
        }
    }

    private static final String TAG = "LuminusHome";
    private static final String PREFERENCES = "luminus_home";
    private static final String KEY_LAUNCHES = "launches";
    private static final String CATEGORY_VR = "com.oculus.intent.category.VR";
    private static final int MAX_LAUNCHES = 24;
    private static final int DEFAULT_TINT = 0xFF39404F;
    /** Installing an app sends several package broadcasts in a row. */
    private static final long REFRESH_DELAY_MS = 400L;

    private final Context context;
    private final PackageManager packages;
    private final SharedPreferences preferences;
    private final Set<String> hiddenPackages;
    private final int iconSize;
    private final Listener listener;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService loader = Executors.newSingleThreadExecutor(
            task -> new Thread(task, "luminus-apps"));
    private final Runnable refresh = this::refresh;
    private final BroadcastReceiver packageChanges = new BroadcastReceiver() {
        @Override public void onReceive(Context received, Intent intent) {
            main.removeCallbacks(refresh);
            main.postDelayed(refresh, REFRESH_DELAY_MS);
        }
    };

    private List<App> apps = new ArrayList<>();
    /** Most recent first. Ordered by position, because the headset's clock is not always right. */
    private final List<Launch> launches;
    private boolean loaded;
    private boolean released;

    LuminusApps(Context context, int iconSize, Listener listener, String... hiddenPackages) {
        this.context = context.getApplicationContext();
        this.packages = context.getPackageManager();
        this.preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE);
        this.hiddenPackages = new HashSet<>(Arrays.asList(hiddenPackages));
        this.iconSize = iconSize;
        this.listener = listener;
        launches = readLaunches();

        IntentFilter filter = new IntentFilter();
        filter.addAction(Intent.ACTION_PACKAGE_ADDED);
        filter.addAction(Intent.ACTION_PACKAGE_REMOVED);
        filter.addAction(Intent.ACTION_PACKAGE_CHANGED);
        filter.addAction(Intent.ACTION_PACKAGE_REPLACED);
        filter.addDataScheme("package");
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            this.context.registerReceiver(packageChanges, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            this.context.registerReceiver(packageChanges, filter);
        }
        refresh();
    }

    void release() {
        if (released) return;
        released = true;
        context.unregisterReceiver(packageChanges);
        main.removeCallbacksAndMessages(null);
        loader.shutdownNow();
    }

    boolean isLoaded() { return loaded; }

    /** All apps, sorted by label. */
    List<App> all() { return apps; }

    /** Apps opened from the shell that are still installed, most recent first. */
    List<App> recent() {
        LinkedHashSet<App> recent = new LinkedHashSet<>();
        for (Launch launch : launches) {
            App app = resolve(launch.target);
            if (app != null) recent.add(app);
        }
        return new ArrayList<>(recent);
    }

    /** What to feature before anything has been opened: an app the user installed, if there is one. */
    App suggestion() {
        for (App app : apps) if (!app.system) return app;
        return apps.isEmpty() ? null : apps.get(0);
    }

    /** "3 days ago", or an empty string when the app has not been opened from the shell. */
    String lastOpened(App app) {
        for (Launch launch : launches) {
            if (resolve(launch.target) != app) continue;
            long now = System.currentTimeMillis();
            // The clock can be behind the recorded time until the headset has synced it.
            if (launch.time > now) return "Recently";
            if (now - launch.time < DateUtils.MINUTE_IN_MILLIS) return "Just now";
            return DateUtils.getRelativeTimeSpanString(launch.time, now, DateUtils.MINUTE_IN_MILLIS).toString();
        }
        return "";
    }

    /** Remembers a launch. Intents that do not name a listed app, such as settings pages, are ignored. */
    void recordLaunch(Intent intent) {
        ComponentName component = intent.getComponent();
        String target = component == null ? intent.getPackage() : component.flattenToString();
        if (target == null) return;
        App app = resolve(target);
        if (loaded && app == null) return;
        launches.removeIf(launch -> launch.target.equals(target)
                || (app != null && resolve(launch.target) == app));
        launches.add(0, new Launch(target, System.currentTimeMillis()));
        while (launches.size() > MAX_LAUNCHES) launches.remove(launches.size() - 1);
        writeLaunches();
    }

    /** Falls back to another activity of the same package, since updates can rename the launcher activity. */
    private App resolve(String target) {
        ComponentName component = ComponentName.unflattenFromString(target);
        String packageName = component == null ? target : component.getPackageName();
        App fallback = null;
        for (App app : apps) {
            if (app.component.equals(component)) return app;
            if (fallback == null && app.component.getPackageName().equals(packageName)) fallback = app;
        }
        return fallback;
    }

    // ---- History ------------------------------------------------------------------------------

    private List<Launch> readLaunches() {
        List<Launch> result = new ArrayList<>();
        try {
            JSONArray stored = new JSONArray(preferences.getString(KEY_LAUNCHES, "[]"));
            for (int i = 0; i < stored.length() && i < MAX_LAUNCHES; i++) {
                JSONObject entry = stored.getJSONObject(i);
                result.add(new Launch(entry.getString("target"), entry.getLong("time")));
            }
        } catch (JSONException | ClassCastException error) {
            Log.w(TAG, "launch history is unreadable; starting a new one", error);
            result.clear();
        }
        return result;
    }

    private void writeLaunches() {
        JSONArray stored = new JSONArray();
        try {
            for (Launch launch : launches) {
                stored.put(new JSONObject().put("target", launch.target).put("time", launch.time));
            }
        } catch (JSONException error) {
            Log.w(TAG, "launch history could not be saved", error);
            return;
        }
        preferences.edit().putString(KEY_LAUNCHES, stored.toString()).apply();
    }

    // ---- Catalog ------------------------------------------------------------------------------

    private void refresh() {
        if (released) return;
        loader.execute(() -> {
            List<App> found = load();
            main.post(() -> {
                if (released) return;
                if (found != null) apps = found;
                loaded = true;
                listener.onAppsChanged();
            });
        });
    }

    /** Runs on the loader thread. Null when the package manager could not answer. */
    private List<App> load() {
        List<App> found = new ArrayList<>();
        try {
            Set<ComponentName> seen = new HashSet<>();
            Set<String> launcherPackages = new HashSet<>();
            for (ResolveInfo info : query(Intent.CATEGORY_LAUNCHER)) {
                if (add(found, seen, info)) launcherPackages.add(info.activityInfo.packageName);
            }
            // Immersive apps often have no Android launcher entry.
            for (ResolveInfo info : query(CATEGORY_VR)) {
                if (info.activityInfo != null && !launcherPackages.contains(info.activityInfo.packageName)) {
                    add(found, seen, info);
                }
            }
        } catch (RuntimeException error) {
            Log.w(TAG, "installed apps could not be read", error);
            return null;
        }
        found.sort((left, right) -> left.label.compareToIgnoreCase(right.label));
        return found;
    }

    private List<ResolveInfo> query(String category) {
        return packages.queryIntentActivities(new Intent(Intent.ACTION_MAIN).addCategory(category), 0);
    }

    private boolean add(List<App> found, Set<ComponentName> seen, ResolveInfo info) {
        ActivityInfo activity = info.activityInfo;
        if (activity == null || !activity.exported || hiddenPackages.contains(activity.packageName)) return false;
        ComponentName component = new ComponentName(activity.packageName, activity.name);
        if (!seen.add(component)) return false;
        Bitmap icon = loadIcon(info);
        boolean system = activity.applicationInfo != null
                && (activity.applicationInfo.flags & ApplicationInfo.FLAG_SYSTEM) != 0;
        found.add(new App(component, loadLabel(info), icon, tint(icon), system));
        return true;
    }

    private String loadLabel(ResolveInfo info) {
        try {
            CharSequence label = info.loadLabel(packages);
            if (label != null && !label.toString().trim().isEmpty()) return label.toString().trim();
        } catch (RuntimeException error) {
            Log.w(TAG, "no label for " + info.activityInfo.packageName, error);
        }
        return info.activityInfo.packageName;
    }

    /** Draws the icon once at its largest shown size, so a tile is a single small texture afterwards. */
    private Bitmap loadIcon(ResolveInfo info) {
        try {
            Drawable icon = info.loadIcon(packages);
            if (icon == null) return null;
            int width = iconSize;
            int height = iconSize;
            if (icon.getIntrinsicWidth() > 0 && icon.getIntrinsicHeight() > 0) {
                float scale = (float) iconSize / Math.max(icon.getIntrinsicWidth(), icon.getIntrinsicHeight());
                width = Math.max(1, Math.round(icon.getIntrinsicWidth() * scale));
                height = Math.max(1, Math.round(icon.getIntrinsicHeight() * scale));
            }
            Bitmap bitmap = Bitmap.createBitmap(iconSize, iconSize, Bitmap.Config.ARGB_8888);
            int left = (iconSize - width) / 2;
            int top = (iconSize - height) / 2;
            icon.setBounds(left, top, left + width, top + height);
            icon.draw(new Canvas(bitmap));
            return bitmap;
        } catch (RuntimeException | OutOfMemoryError error) {
            Log.w(TAG, "no icon for " + info.activityInfo.packageName, error);
            return null;
        }
    }

    /** Average icon color, weighted towards saturated pixels and darkened to sit behind light text. */
    private static int tint(Bitmap icon) {
        if (icon == null) return DEFAULT_TINT;
        float[] hsv = new float[3];
        float red = 0f;
        float green = 0f;
        float blue = 0f;
        float total = 0f;
        int step = Math.max(1, icon.getWidth() / 20);
        for (int y = step / 2; y < icon.getHeight(); y += step) {
            for (int x = step / 2; x < icon.getWidth(); x += step) {
                int pixel = icon.getPixel(x, y);
                if (Color.alpha(pixel) < 128) continue;
                Color.colorToHSV(pixel, hsv);
                float weight = 0.05f + hsv[1] * hsv[2];
                red += Color.red(pixel) * weight;
                green += Color.green(pixel) * weight;
                blue += Color.blue(pixel) * weight;
                total += weight;
            }
        }
        if (total == 0f) return DEFAULT_TINT;
        Color.RGBToHSV(Math.round(red / total), Math.round(green / total), Math.round(blue / total), hsv);
        hsv[1] = Math.min(hsv[1], 0.75f);
        hsv[2] = Math.max(0.28f, Math.min(hsv[2], 0.46f));
        return Color.HSVToColor(hsv);
    }
}


