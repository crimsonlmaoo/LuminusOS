package org.hzos.shell;

import android.content.ComponentName;

/** The v71 panel services HZOS Shell can host. Sizes are the ones v71 uses, in panel dp. */
enum V71Panel {
    LIBRARY("Library", "com.oculus.panelapp.library",
            "com.oculus.panelapp.library.LibraryStandalonePanelService", false, false, "draggable"),
    QUICK_SETTINGS("Quick settings", "com.oculus.panelapp.settings",
            "com.oculus.panelapp.quicksettings.QuickSettingsStandalonePanelService", false, false),
    SETTINGS("Settings", "com.oculus.panelapp.settings",
            "com.oculus.panelapp.settings.SettingsStandalonePanelService", false, false),
    ANYTIME("Navigator dock", "com.oculus.systemux",
            "com.oculus.panelapp.anytimeui.AnytimeUIPanelService", true, true,
            "debugToolsLayer", "dropTargetLayer", "toast", "draggable", "backgroundControlsLayer");

    static final int WIDTH_DP = 1024;
    static final int HEIGHT_DP = 640;
    static final String ROUTE_PREFIX = "systemux://";

    final String title;
    final ComponentName component;
    /** The main layer is a short dock frame placed along the bottom of each eye. */
    final boolean dock;
    /** AnytimeUI needs foreground immediately after configure before it starts drawing. */
    final boolean foregroundAfterConfigure;
    /** Layers from the service's layer_definition besides #main; each needs its own surface. */
    final String[] extraLayers;

    V71Panel(String title, String packageName, String className, boolean dock,
             boolean foregroundAfterConfigure, String... extraLayers) {
        this.title = title;
        this.component = new ComponentName(packageName, className);
        this.dock = dock;
        this.foregroundAfterConfigure = foregroundAfterConfigure;
        this.extraLayers = extraLayers;
    }

    static V71Panel forComponent(ComponentName target) {
        for (V71Panel panel : values()) if (panel.component.equals(target)) return panel;
        return null;
    }

    /** Panel behind a v71 SystemUXRoute, or null when no hosted panel serves it. */
    static V71Panel forRoute(String route) {
        String path = route.substring(ROUTE_PREFIX.length());
        if (path.equals("library")) return LIBRARY;
        if (path.equals("quick_settings")) return QUICK_SETTINGS;
        return settingsUri(route, "") != null ? SETTINGS : null;
    }

    /** Deep link the Settings panel expects for a route, or null if the route is not a settings page. */
    static String settingsUri(String route, String uri) {
        String path = route.substring(ROUTE_PREFIX.length());
        if (path.equals("settings")) return uri;
        if (path.startsWith("settings/")) return path.substring("settings".length());
        if (path.equals("wifi") || path.startsWith("wifi/")) return "/wifi";
        if (path.equals("bluetooth")) return "/bluetooth";
        if (path.equals("controller-settings")) return "/controllers";
        if (path.equals("datetime")) return "/time";
        return null;
    }
}
