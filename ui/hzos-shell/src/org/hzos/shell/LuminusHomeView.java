package org.hzos.shell;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.LinearGradient;
import android.graphics.Outline;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.Shader;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;

/**
 * The Luminus Home panel for one eye: sidebar, greeting, featured app and recent apps, or the app grid.
 *
 * Views are created once and only rebound afterwards. Nothing scrolls or animates: pages keep both eyes
 * identical, suit the gaze pointer, and leave the display idle while nothing changes.
 */
final class LuminusHomeView extends LinearLayout {
    private static final int MATCH = ViewGroup.LayoutParams.MATCH_PARENT;
    private static final int WRAP = ViewGroup.LayoutParams.WRAP_CONTENT;
    private static final int COLUMNS = 5;
    private static final int ROWS = 3;
    static final int APPS_PER_PAGE = COLUMNS * ROWS;
    private static final int SIDEBAR_DP = 232;
    private static final int CORNER_DP = 20;
    private static final int GAP_DP = 16;
    /** Distance of the featured icon's center from the card's right edge; the rings share that center. */
    private static final int FEATURED_CENTER_DP = 132;

    private final LuminusStyle style;
    private final LuminusHome home;

    private final LuminusStyle.Item homeItem;
    private final LuminusStyle.Item appsItem;
    private final LuminusStyle.Item deviceItem;
    private final View legacySection;

    private final View homePage;
    private TextView greeting;
    private TextView greetingDetail;
    private Glow glow;
    private AppIcon featuredIcon;
    private TextView featuredEyebrow;
    private TextView featuredTitle;
    private TextView featuredDetail;
    private View featuredActions;
    private LuminusApps.App featured;
    private TextView rowTitle;
    private final List<Tile> rowTiles = new ArrayList<>();

    private final View appsPage;
    private TextView appsDetail;
    private final List<Tile> gridTiles = new ArrayList<>();
    private View pager;
    private LuminusStyle.Item previousPage;
    private LuminusStyle.Item nextPage;
    private TextView pageLabel;

    LuminusHomeView(LuminusStyle style, LuminusHome home) {
        super(style.context);
        this.style = style;
        this.home = home;
        setOrientation(HORIZONTAL);
        setLayoutDirection(LAYOUT_DIRECTION_LTR);
        setBackground(style.rounded(LuminusStyle.BASE, CORNER_DP));
        // Touches between the controls must not reach the surfaces behind the panel.
        setClickable(true);

        LinearLayout sidebar = column();
        GradientDrawable side = new GradientDrawable();
        side.setColor(LuminusStyle.SIDEBAR);
        float radius = style.dp(CORNER_DP);
        side.setCornerRadii(new float[] {radius, radius, 0f, 0f, 0f, 0f, radius, radius});
        sidebar.setBackground(side);
        sidebar.setPadding(style.dp(16), style.dp(28), style.dp(16), style.dp(20));
        sidebar.addView(buildBrand());
        homeItem = addNavigation(sidebar, "Home", R.drawable.ic_luminus_home,
                () -> home.open(LuminusHome.Page.HOME));
        appsItem = addNavigation(sidebar, "Apps", R.drawable.ic_luminus_apps,
                () -> home.open(LuminusHome.Page.APPS));
        addNavigation(sidebar, "Settings", R.drawable.ic_luminus_settings, home.actions::openSettings);
        deviceItem = addNavigation(sidebar, "Device setup", R.drawable.ic_luminus_device,
                home.actions::openDeviceSetup);
        sidebar.addView(new View(style.context), new LayoutParams(MATCH, 0, 1f));
        LinearLayout legacy = column();
        TextView compatibility = style.text("Compatibility", 12, LuminusStyle.MUTED);
        compatibility.setPadding(style.dp(16), 0, 0, 0);
        legacy.addView(compatibility);
        addNavigation(legacy, "Legacy v71 Library", R.drawable.ic_luminus_legacy, home.actions::openLegacyLibrary);
        sidebar.addView(legacy);
        legacySection = legacy;
        addView(sidebar, new LayoutParams(style.dp(SIDEBAR_DP), MATCH));

        FrameLayout content = new FrameLayout(style.context);
        content.setPadding(style.dp(32), style.dp(28), style.dp(32), style.dp(28));
        homePage = buildHomePage();
        content.addView(homePage);
        appsPage = buildAppsPage();
        content.addView(appsPage);
        addView(content, new LayoutParams(0, MATCH, 1f));
    }

    // ---- State --------------------------------------------------------------------------------

    void bind() {
        boolean showApps = home.page() == LuminusHome.Page.APPS;
        homeItem.setActive(!showApps);
        appsItem.setActive(showApps);
        deviceItem.setVisibility(home.deviceSetup ? VISIBLE : GONE);
        legacySection.setVisibility(home.legacyLibrary ? VISIBLE : GONE);
        homePage.setVisibility(showApps ? GONE : VISIBLE);
        appsPage.setVisibility(showApps ? VISIBLE : GONE);
        if (showApps) bindAppsPage();
        else bindHomePage();
    }

    private void bindHomePage() {
        LuminusApps apps = home.apps;
        List<LuminusApps.App> recent = apps.recent();
        boolean opened = !recent.isEmpty();
        greeting.setText(greetingFor(Calendar.getInstance().get(Calendar.HOUR_OF_DAY)));
        greetingDetail.setText(opened ? "Pick up where you left off." : "Choose something to open.");

        featured = opened ? recent.get(0) : apps.suggestion();
        glow.setColor(featured == null ? LuminusStyle.RAISED : featured.tint);
        featuredIcon.setVisibility(featured == null ? INVISIBLE : VISIBLE);
        featuredActions.setVisibility(featured == null ? GONE : VISIBLE);
        if (featured == null) {
            featuredEyebrow.setText("Apps");
            featuredTitle.setText(apps.isLoaded() ? "No apps installed yet" : "Finding your apps");
            featuredDetail.setText(apps.isLoaded() ? "Apps you install will appear here." : "");
        } else {
            featuredIcon.bind(featured);
            featuredEyebrow.setText(opened ? "Continue" : "Installed on this headset");
            featuredTitle.setText(featured.label);
            featuredDetail.setText(opened ? "Last opened: " + apps.lastOpened(featured) : "Not opened from here yet");
        }

        // With nothing else in the history, the row shows installed apps and says so.
        boolean jumpBack = recent.size() > 1;
        List<LuminusApps.App> row = new ArrayList<>(jumpBack ? recent : apps.all());
        row.remove(featured);
        rowTitle.setText(jumpBack ? "Jump back in" : row.isEmpty() ? "" : "On this headset");
        for (int i = 0; i < rowTiles.size(); i++) {
            LuminusApps.App app = i < row.size() ? row.get(i) : null;
            rowTiles.get(i).bind(app, app == null || !jumpBack ? "" : apps.lastOpened(app));
        }
    }

    private void bindAppsPage() {
        List<LuminusApps.App> all = home.apps.all();
        int page = home.appsPage();
        int pages = home.appsPageCount();
        if (!home.apps.isLoaded()) appsDetail.setText("Finding your apps");
        else if (all.isEmpty()) appsDetail.setText("No apps installed yet");
        else appsDetail.setText(all.size() == 1 ? "1 app on this headset" : all.size() + " apps on this headset");
        for (int i = 0; i < gridTiles.size(); i++) {
            int index = page * APPS_PER_PAGE + i;
            gridTiles.get(i).bind(index < all.size() ? all.get(index) : null, "");
        }
        pager.setVisibility(pages > 1 ? VISIBLE : INVISIBLE);
        pageLabel.setText("Page " + (page + 1) + " of " + pages);
        setAvailable(previousPage, page > 0);
        setAvailable(nextPage, page < pages - 1);
    }

    private static void setAvailable(View view, boolean available) {
        view.setEnabled(available);
        view.setAlpha(available ? 1f : 0.4f);
    }

    private static String greetingFor(int hour) {
        if (hour >= 5 && hour < 12) return "Good morning";
        if (hour >= 12 && hour < 18) return "Good afternoon";
        return "Good evening";
    }

    // ---- Views --------------------------------------------------------------------------------

    private LinearLayout column() {
        LinearLayout layout = new LinearLayout(style.context);
        layout.setOrientation(VERTICAL);
        return layout;
    }

    private LinearLayout row() {
        LinearLayout layout = new LinearLayout(style.context);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    private Runnable pressed(Runnable action) {
        return () -> {
            home.actions.press();
            action.run();
        };
    }

    private View buildBrand() {
        LinearLayout brand = row();
        brand.setPadding(style.dp(12), 0, 0, style.dp(20));
        ImageView mark = new ImageView(style.context);
        mark.setImageResource(R.drawable.ic_luminus_mark);
        brand.addView(mark, new LayoutParams(style.dp(36), style.dp(36)));
        LinearLayout names = column();
        names.setPadding(style.dp(12), 0, 0, 0);
        names.addView(style.title("Luminus", 18));
        names.addView(style.text("Home", 13, LuminusStyle.MUTED));
        brand.addView(names);
        return brand;
    }

    private LuminusStyle.Item addNavigation(LinearLayout parent, String label, int icon, Runnable action) {
        LuminusStyle.Item item = style.row(label, icon, 0, pressed(action));
        LayoutParams params = new LayoutParams(MATCH, style.dp(48));
        params.topMargin = style.dp(8);
        parent.addView(item, params);
        return item;
    }

    private View buildHomePage() {
        LinearLayout page = column();
        greeting = style.title("", 30);
        page.addView(greeting);
        greetingDetail = style.text("", 15, LuminusStyle.MUTED);
        page.addView(greetingDetail);

        LayoutParams card = new LayoutParams(MATCH, 0, 1f);
        card.topMargin = style.dp(18);
        card.bottomMargin = style.dp(16);
        page.addView(buildFeatured(), card);

        LinearLayout heading = row();
        rowTitle = style.title("", 19);
        heading.addView(rowTitle, new LayoutParams(0, WRAP, 1f));
        heading.addView(style.row("All apps", 0, LuminusStyle.RAISED,
                pressed(() -> home.open(LuminusHome.Page.APPS))), new LayoutParams(WRAP, style.dp(40)));
        page.addView(heading);

        LayoutParams tiles = new LayoutParams(MATCH, WRAP);
        tiles.topMargin = style.dp(10);
        page.addView(buildTiles(rowTiles, 116, true), tiles);
        return page;
    }

    private View buildFeatured() {
        FrameLayout card = new FrameLayout(style.context);
        glow = new Glow(style.dp(24), style.dp(FEATURED_CENTER_DP), style.dp(2));
        card.setBackground(glow);
        card.setClipToOutline(true);

        int iconSize = style.dp(LuminusHome.ICON_DP);
        featuredIcon = new AppIcon(style.context, LuminusHome.ICON_DP);
        FrameLayout.LayoutParams icon = new FrameLayout.LayoutParams(iconSize, iconSize,
                Gravity.CENTER_VERTICAL | Gravity.RIGHT);
        icon.rightMargin = style.dp(FEATURED_CENTER_DP) - iconSize / 2;
        card.addView(featuredIcon, icon);

        LinearLayout words = column();
        featuredEyebrow = style.text("", 13, LuminusStyle.ACCENT);
        words.addView(featuredEyebrow);
        featuredTitle = style.title("", 28);
        words.addView(featuredTitle);
        featuredDetail = style.text("", 14, LuminusStyle.TEXT);
        words.addView(featuredDetail);
        LinearLayout buttons = row();
        buttons.setPadding(0, style.dp(16), 0, 0);
        LuminusStyle.Item launch = style.row("Launch", R.drawable.ic_luminus_launch, 0, pressed(() -> {
            if (featured != null) home.actions.launch(featured);
        }));
        launch.setActive(true);
        buttons.addView(launch, new LayoutParams(WRAP, style.dp(44)));
        LayoutParams info = new LayoutParams(WRAP, style.dp(44));
        info.leftMargin = style.dp(10);
        buttons.addView(style.row("App info", 0, LuminusStyle.RAISED, pressed(() -> {
            if (featured != null) home.actions.openAppInfo(featured);
        })), info);
        words.addView(buttons);
        featuredActions = buttons;
        FrameLayout.LayoutParams wordsParams = new FrameLayout.LayoutParams(MATCH, WRAP, Gravity.BOTTOM);
        wordsParams.setMargins(style.dp(28), 0, style.dp(FEATURED_CENTER_DP * 2), style.dp(24));
        card.addView(words, wordsParams);
        return card;
    }

    private View buildAppsPage() {
        LinearLayout page = column();
        page.addView(style.title("Apps", 30));
        appsDetail = style.text("", 15, LuminusStyle.MUTED);
        page.addView(appsDetail);
        for (int i = 0; i < ROWS; i++) {
            LayoutParams params = new LayoutParams(MATCH, 0, 1f);
            params.topMargin = style.dp(GAP_DP);
            page.addView(buildTiles(gridTiles, 100, false), params);
        }
        LinearLayout controls = row();
        controls.setGravity(Gravity.CENTER);
        previousPage = style.row("Previous", 0, LuminusStyle.RAISED, pressed(() -> home.turnAppsPage(-1)));
        controls.addView(previousPage, new LayoutParams(WRAP, style.dp(44)));
        pageLabel = style.text("", 14, LuminusStyle.MUTED);
        pageLabel.setGravity(Gravity.CENTER);
        controls.addView(pageLabel, new LayoutParams(style.dp(140), WRAP));
        nextPage = style.row("Next", 0, LuminusStyle.RAISED, pressed(() -> home.turnAppsPage(1)));
        controls.addView(nextPage, new LayoutParams(WRAP, style.dp(44)));
        page.addView(controls);
        pager = controls;
        return page;
    }

    private View buildTiles(List<Tile> tiles, int boxHeight, boolean withDetail) {
        LinearLayout row = new LinearLayout(style.context);
        for (int i = 0; i < COLUMNS; i++) {
            Tile tile = new Tile(style.context, boxHeight, withDetail);
            LayoutParams params = new LayoutParams(0, WRAP, 1f);
            if (i > 0) params.leftMargin = style.dp(GAP_DP);
            row.addView(tile, params);
            tiles.add(tile);
        }
        return row;
    }

    /** One app: its icon on a box in the app's color, with the name below. */
    private final class Tile extends LinearLayout {
        private static final int ICON_DP = 64;

        private final GradientDrawable box;
        private final AppIcon icon;
        private final TextView label;
        private final TextView detail;
        private LuminusApps.App app;

        Tile(Context context, int boxHeight, boolean withDetail) {
            super(context);
            setOrientation(VERTICAL);
            box = style.rounded(LuminusStyle.RAISED, 18);
            // The whole tile is the target. Android passes its pressed state on to the box, which shows it.
            FrameLayout frame = new FrameLayout(context);
            frame.setBackground(style.pressable(box, 18));
            icon = new AppIcon(context, ICON_DP);
            frame.addView(icon, new FrameLayout.LayoutParams(style.dp(ICON_DP), style.dp(ICON_DP), Gravity.CENTER));
            addView(frame, new LayoutParams(MATCH, style.dp(boxHeight)));
            label = style.title("", 14);
            label.setPadding(style.dp(2), style.dp(6), 0, 0);
            addView(label, new LayoutParams(MATCH, WRAP));
            detail = style.text("", 12, LuminusStyle.MUTED);
            detail.setPadding(style.dp(2), 0, 0, 0);
            detail.setVisibility(withDetail ? VISIBLE : GONE);
            addView(detail, new LayoutParams(MATCH, WRAP));
            setFocusable(true);
            setOnClickListener(clicked -> {
                if (app == null) return;
                home.actions.press();
                home.actions.launch(app);
            });
        }

        void bind(LuminusApps.App shown, String opened) {
            app = shown;
            setVisibility(shown == null ? INVISIBLE : VISIBLE);
            if (shown == null) return;
            box.setColor(shown.tint);
            icon.bind(shown);
            label.setText(shown.label);
            detail.setText(opened);
            setContentDescription("Open " + shown.label + (opened.isEmpty() ? "" : ", last opened " + opened));
        }
    }

    /** The app's icon, or the first letter of its name when it has none. */
    private final class AppIcon extends FrameLayout {
        private final ImageView image;
        private final TextView letter;

        AppIcon(Context context, int size) {
            super(context);
            image = new ImageView(context);
            addView(image, new FrameLayout.LayoutParams(MATCH, MATCH));
            letter = style.title("", size * 0.45f);
            letter.setGravity(Gravity.CENTER);
            letter.setBackground(style.rounded(0x33000000, size / 4f));
            addView(letter, new FrameLayout.LayoutParams(MATCH, MATCH));
        }

        void bind(LuminusApps.App app) {
            image.setImageBitmap(app.icon);
            image.setVisibility(app.icon == null ? GONE : VISIBLE);
            letter.setVisibility(app.icon == null ? VISIBLE : GONE);
            letter.setText(app.label.substring(0, app.label.offsetByCodePoints(0, 1)).toUpperCase());
        }
    }

    /** Featured card backdrop: the app's color rising from the right, with rings around its icon. */
    private static final class Glow extends Drawable {
        private static final int RINGS = 4;

        private final Paint fill = new Paint();
        private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final float radius;
        private final float centerFromRight;
        private int color = LuminusStyle.RAISED;

        Glow(float radius, float centerFromRight, float stroke) {
            this.radius = radius;
            this.centerFromRight = centerFromRight;
            ring.setStyle(Paint.Style.STROKE);
            ring.setStrokeWidth(stroke);
        }

        void setColor(int next) {
            if (color == next) return;
            color = next;
            updateShader(getBounds());
            invalidateSelf();
        }

        @Override protected void onBoundsChange(Rect bounds) { updateShader(bounds); }

        private void updateShader(Rect bounds) {
            if (bounds.isEmpty()) return;
            fill.setShader(new LinearGradient(bounds.left, bounds.bottom, bounds.right, bounds.top,
                    new int[] {0xFF1B1D25, 0xFF1F222B, color}, new float[] {0f, 0.4f, 1f}, Shader.TileMode.CLAMP));
        }

        @Override public void draw(Canvas canvas) {
            Rect bounds = getBounds();
            canvas.drawRect(bounds, fill);
            float x = bounds.right - centerFromRight;
            float y = bounds.exactCenterY();
            for (int i = 0; i < RINGS; i++) {
                ring.setColor(LuminusStyle.ACCENT);
                ring.setAlpha(72 - i * 16);
                canvas.drawCircle(x, y, centerFromRight * (0.75f + i * 0.3f), ring);
            }
        }

        /** The card clips to this, which rounds the backdrop and cuts off the outer rings. */
        @Override public void getOutline(Outline outline) { outline.setRoundRect(getBounds(), radius); }

        @Override public void setAlpha(int alpha) { }

        @Override public void setColorFilter(ColorFilter filter) { }

        @Override public int getOpacity() { return PixelFormat.TRANSLUCENT; }
    }
}

