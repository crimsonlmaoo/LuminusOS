package org.hzos.shell;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;

import java.util.ArrayList;
import java.util.List;

/**
 * Luminus Home: the shell's own home surface and dock, drawn with Android views.
 *
 * One instance serves every pane. The state lives here and the views only show it, so both eyes of a
 * stereo display stay identical. {@link ShellActivity} decides which surface is in front.
 */
final class LuminusHome implements LuminusApps.Listener {
    enum Page { HOME, APPS }

    /** What Luminus Home needs from the shell around it. */
    interface Actions {
        void press();
        /** Brings Luminus Home to the front. */
        void showHome();
        void launch(LuminusApps.App app);
        void openAppInfo(LuminusApps.App app);
        void openSettings();
        void openQuickSettings();
        void openDeviceSetup();
        void openLegacyLibrary();
        boolean hasQuickSettings();
        boolean hasDeviceSetup();
        boolean hasLegacyLibrary();
    }

    /** Largest size an app icon is shown at. */
    static final int ICON_DP = 128;

    final Actions actions;
    final LuminusApps apps;
    private final Context context;
    private final LuminusStyle style;
    private final List<LuminusHomeView> panels = new ArrayList<>();
    private final List<LuminusDockView> docks = new ArrayList<>();
    /** Keeps the greeting and the "5 minutes ago" lines right while the shell stays open. */
    private final BroadcastReceiver clock = new BroadcastReceiver() {
        @Override public void onReceive(Context received, Intent intent) {
            for (LuminusHomeView panel : panels) if (panel.isShown()) panel.bind();
        }
    };

    private Page page = Page.HOME;
    private int appsPage;
    /** The v71 panel shown instead of Luminus Home, or null. */
    private V71Panel activePanel;
    private boolean started;

    /** Which optional entries this image can serve; read again whenever packages change. */
    boolean quickSettings;
    boolean deviceSetup;
    boolean legacyLibrary;

    LuminusHome(Context context, int densityDpi, Actions actions, String... hiddenPackages) {
        this.context = context;
        this.actions = actions;
        style = new LuminusStyle(context, densityDpi);
        readAvailability();
        apps = new LuminusApps(context, style.dp(ICON_DP), this, hiddenPackages);
    }

    LuminusHomeView createPanel() {
        LuminusHomeView panel = new LuminusHomeView(style, this);
        panels.add(panel);
        panel.bind();
        return panel;
    }

    LuminusDockView createDock() {
        LuminusDockView dock = new LuminusDockView(style, this);
        docks.add(dock);
        dock.bind();
        return dock;
    }

    void start() {
        if (started) return;
        started = true;
        IntentFilter filter = new IntentFilter(Intent.ACTION_TIME_TICK);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(clock, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            context.registerReceiver(clock, filter);
        }
        bind();
    }

    void stop() {
        if (!started) return;
        started = false;
        context.unregisterReceiver(clock);
    }

    void release() {
        stop();
        apps.release();
    }

    void recordLaunch(Intent intent) {
        apps.recordLaunch(intent);
        bind();
    }

    @Override public void onAppsChanged() {
        readAvailability();
        bind();
    }

    private void readAvailability() {
        quickSettings = actions.hasQuickSettings();
        deviceSetup = actions.hasDeviceSetup();
        legacyLibrary = actions.hasLegacyLibrary();
    }

    // ---- State --------------------------------------------------------------------------------

    Page page() { return page; }

    V71Panel activePanel() { return activePanel; }

    /** Called on every shell render, so it only touches the docks when something changed. */
    void setActivePanel(V71Panel panel) {
        if (activePanel == panel) return;
        activePanel = panel;
        for (LuminusDockView dock : docks) dock.bind();
    }

    /** Opens one of Luminus Home's own pages, whatever the shell is showing. */
    void open(Page next) {
        page = next;
        appsPage = 0;
        bind();
        actions.showHome();
    }

    /** Back inside Luminus Home; nothing happens on the first page. */
    void back() {
        if (page != Page.HOME) open(Page.HOME);
    }

    int appsPageCount() {
        int perPage = LuminusHomeView.APPS_PER_PAGE;
        return Math.max(1, (apps.all().size() + perPage - 1) / perPage);
    }

    /** Clamped, because uninstalling apps can remove the page being shown. */
    int appsPage() { return Math.min(appsPage, appsPageCount() - 1); }

    void turnAppsPage(int by) {
        appsPage = Math.max(0, Math.min(appsPage() + by, appsPageCount() - 1));
        bind();
    }

    private void bind() {
        for (LuminusHomeView panel : panels) panel.bind();
        for (LuminusDockView dock : docks) dock.bind();
    }
}


