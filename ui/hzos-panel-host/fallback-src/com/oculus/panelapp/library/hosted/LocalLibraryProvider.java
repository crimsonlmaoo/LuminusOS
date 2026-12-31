package com.oculus.panelapp.library.hosted;

import android.content.BroadcastReceiver;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** A local subset of the OCMS Library provider for a GSI with no Meta content service. */
public final class LocalLibraryProvider extends ContentProvider {
    private static final String AUTHORITY = "com.oculus.ocms.library";
    private static final Uri APPS_URI = Uri.parse("content://" + AUTHORITY + "/apps");
    private static final String[] COLUMNS = {
        "user_id", "item_id", "name", "comfort_rating", "application_grouping_id",
        "image_source_square", "image_source_main", "image_source_tiny", "small_landscape_image",
        "package_name", "latest_version_code", "latest_version_name", "latest_target_sdk_version",
        "installation_size", "downloaded_size", "android_permissions", "installable_on_external_storage",
        "status", "cloud_storage_status", "supported_input_devices", "entitlement_hash",
        "app_scoped_user_id", "recent_activity", "unseen", "min_recommended_version_code",
        "min_required_version_code", "microphone_usage", "total_activity", "apk_full_size",
        "category", "platform", "head_tracking", "grant_reason", "ent_active_state",
        "medium_landscape_image", "sequence_number", "report_method", "update_type", "is_side_loaded"
    };

    private BroadcastReceiver packageReceiver;

    @Override
    public boolean onCreate() {
        Context context = getContext();
        if (context != null) {
            packageReceiver = new BroadcastReceiver() {
                @Override
                public void onReceive(Context receiverContext, Intent intent) {
                    receiverContext.getContentResolver().notifyChange(APPS_URI, null);
                }
            };
            IntentFilter filter = new IntentFilter();
            filter.addAction(Intent.ACTION_PACKAGE_ADDED);
            filter.addAction(Intent.ACTION_PACKAGE_REPLACED);
            filter.addAction(Intent.ACTION_PACKAGE_REMOVED);
            filter.addAction(Intent.ACTION_PACKAGE_FULLY_REMOVED);
            filter.addDataScheme("package");
            context.registerReceiver(packageReceiver, filter, Context.RECEIVER_EXPORTED);
        }
        return true;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs,
            String sortOrder) {
        MatrixCursor cursor = new MatrixCursor(COLUMNS);
        Context context = getContext();
        if (context == null || uri.getPathSegments().isEmpty()
                || !"apps".equals(uri.getPathSegments().get(0))) {
            return cursor;
        }
        String requestedPackage = uri.getPathSegments().size() > 1 ? uri.getPathSegments().get(1) : null;
        PackageManager packageManager = context.getPackageManager();
        Map<String, ApplicationInfo> apps = new LinkedHashMap<>();

        Intent launcher = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        addActivities(packageManager.queryIntentActivities(launcher, 0), apps);
        // OpenXR apps on Quest can publish only the Oculus VR category instead of an Android
        // launcher category. Keep those apps in the Library's local Apps list as well.
        Intent vr = new Intent(Intent.ACTION_MAIN).addCategory("com.oculus.intent.category.VR");
        addActivities(packageManager.queryIntentActivities(vr, 0), apps);
        Intent shellMain = new Intent("com.oculus.vrshell.SHELL_MAIN");
        addServices(packageManager.queryIntentServices(shellMain, 0), apps);

        for (Map.Entry<String, ApplicationInfo> entry : apps.entrySet()) {
            String packageName = entry.getKey();
            ApplicationInfo applicationInfo = entry.getValue();
            if (packageName.equals(context.getPackageName()) || (applicationInfo.flags & ApplicationInfo.FLAG_SYSTEM) != 0
                    || (applicationInfo.flags & ApplicationInfo.FLAG_UPDATED_SYSTEM_APP) != 0
                    || (requestedPackage != null && !requestedPackage.equals(packageName))) {
                continue;
            }
            try {
                PackageInfo packageInfo = packageManager.getPackageInfo(packageName, 0);
                String label = String.valueOf(packageManager.getApplicationLabel(applicationInfo));
                long apkSize = fileSize(applicationInfo.sourceDir);
                String icon = applicationInfo.icon == 0 ? null
                        : "android.resource://" + packageName + "/" + applicationInfo.icon;
                // AppConverter/App.<init> rejects an empty entitlement hash ("null entitlement hash",
                // device-tested 2026-12-30), so every row gets a stable 64-hex placeholder derived from the
                // package name. Nothing verifies it here; it only has to be present and unique per row.
                String entitlement = entitlementHash(packageName);
                cursor.addRow(new Object[] {
                    "local", packageName, label, "NOT_RATED", packageName,
                    icon, null, icon, icon,
                    packageName, packageInfo.getLongVersionCode(), packageInfo.versionName,
                    applicationInfo.targetSdkVersion, apkSize, apkSize, "", 0,
                    "INSTALLED", "DISABLED", "", entitlement, "",
                    packageInfo.lastUpdateTime, 0, 0, 0, "NONE", 0, apkSize,
                    "APPS", "ANDROID", "UNKNOWN", "UNKNOWN", "PERMANENT",
                    icon, packageInfo.lastUpdateTime, "PLATFORM", "UNSET", 1
                });
            } catch (PackageManager.NameNotFoundException ignored) {
                // A package can disappear between the query and row construction.
            }
        }
        cursor.setNotificationUri(context.getContentResolver(), APPS_URI);
        return cursor;
    }

    private static void addActivities(List<ResolveInfo> matches, Map<String, ApplicationInfo> apps) {
        for (ResolveInfo match : matches) {
            if (match.activityInfo != null && match.activityInfo.applicationInfo != null) {
                ApplicationInfo info = match.activityInfo.applicationInfo;
                apps.put(info.packageName, info);
            }
        }
    }

    private static void addServices(List<ResolveInfo> matches, Map<String, ApplicationInfo> apps) {
        for (ResolveInfo match : matches) {
            if (match.serviceInfo != null && match.serviceInfo.applicationInfo != null) {
                ApplicationInfo info = match.serviceInfo.applicationInfo;
                apps.put(info.packageName, info);
            }
        }
    }

    private static String entitlementHash(String packageName) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest(("hzos-local:" + packageName).getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder(bytes.length * 2);
            for (byte b : bytes) {
                hex.append(Character.forDigit((b >> 4) & 0xf, 16)).append(Character.forDigit(b & 0xf, 16));
            }
            return hex.toString();
        } catch (Exception e) {
            return "hzoslocal" + Integer.toHexString(packageName.hashCode());
        }
    }

    private static long fileSize(String path) {
        try {
            return new File(path).length();
        } catch (RuntimeException ignored) {
            return 0;
        }
    }

    @Override
    public String getType(Uri uri) {
        return uri.getPathSegments().size() > 1
                ? "vnd.android.cursor.item/vnd.oculus.library-app"
                : "vnd.android.cursor.dir/vnd.oculus.library-app";
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public void shutdown() {
        if (packageReceiver != null && getContext() != null) {
            getContext().unregisterReceiver(packageReceiver);
            packageReceiver = null;
        }
        super.shutdown();
    }
}
