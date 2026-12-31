import android.app.Application;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.res.Resources;
import android.os.Looper;
import android.os.Process;

import java.io.File;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/**
 * Hosts Meta's v2.10 CMSHeadset package ({@code com.oculus.os.cm}) in a standalone root app_process.
 *
 * <p>The package is not installed, so the normal startup ends in
 * {@code LoadedApk.initializeJavaContextClassLoader()} throwing for the missing PackageInfo. This builds the
 * ActivityThread, LoadedApk and Context by hand from the APK and then runs HeadsetApplication's own lifecycle, which
 * publishes {@code cm_wifi} and {@code cms_hmd_rpc}. It is started by {@code hzxr.sh}.
 *
 * <p>The ActivityThread is never attached to the activity manager, which therefore does not know this process: anything
 * that identifies the caller by its IApplicationThread (receivers, service bindings, content providers) is up to the
 * server to refuse.
 */
public final class CmsHost {
    private static final String PACKAGE = "com.oculus.os.cm";
    private static final String APPLICATION = PACKAGE + ".HeadsetApplication";
    private static final String LIBRARY = "cmsservice-headset";
    /**
     * GSI APEX libraries that stock Meta's flattened /system/lib64 makes reachable automatically. They cannot be
     * loaded under their own names from LD_LIBRARY_PATH (app_process itself breaks if libnativehelper.so is found
     * there), so they are staged renamed under hzlibs and loaded into this class loader's namespace before CMS.
     */
    private static final String[] PRELOAD = {"libnativehelper-hzos.so", "libdl_android-hzos.so"};
    /** libcmsservice-headset.so updates the controller firmware on its own unless this is true. */
    private static final String GUARD = "persist.ovr.skipctrlfwupdate";
    private static final int TARGET_SDK = 34;
    private static final String[] DATA_DIRS = {"files", "cache", "code_cache", "no_backup", "databases", "shared_prefs"};

    private CmsHost() {
    }

    public static void main(String[] args) {
        try {
            run(args);
        } catch (Throwable t) {
            fail("startup failed", t);
        }
    }

    private static void run(String[] args) throws Exception {
        if (args.length < 2 || args[0].isEmpty() || args[1].isEmpty()) {
            refuse("usage: CmsHost <CMSHeadset.apk> <dataDir> [<libDir>]");
        }
        File apk = new File(args[0]);
        if (!apk.isFile() || !apk.canRead()) refuse("not a readable file: " + apk);
        File data = new File(args[1]);
        if (!data.isDirectory() && !data.mkdirs()) refuse("cannot create data directory: " + data);
        if (!data.canWrite()) refuse("data directory is not writable: " + data);
        String libDir = args.length > 2 && !args[2].isEmpty() ? args[2] : null;
        log("starting " + PACKAGE + " from " + apk + ", data " + data + ", libs " + libDir + ", uid " + Process.myUid());

        // Nothing above or in here may touch a com.oculus.os.cm class: HeadsetApplication.<clinit> loads the library.
        requireGuard();
        preloadRuntimeLibraries(libDir);

        // ActivityThread's field initializers bind its handler and executor to the current looper.
        Looper.prepareMainLooper();
        Object thread = createActivityThread();
        log("ActivityThread ready");

        ApplicationInfo info = createApplicationInfo(apk, data, libDir);
        ClassLoader loader = CmsHost.class.getClassLoader();
        Object loadedApk = createLoadedApk(thread, info, loader);
        log("LoadedApk ready");

        Context context = createContext(thread, loadedApk);
        log("context ready: package " + context.getPackageName() + ", op package " + context.getOpPackageName()
                + ", bool/config_P2pEventsToTelemetry = 0x"
                + Integer.toHexString(context.getResources().getIdentifier("config_P2pEventsToTelemetry", "bool",
                context.getPackageName())));

        log("loading " + APPLICATION + ", lib" + LIBRARY + ".so = " + findLibrary(loader));
        Application app = createApplication(loader);
        log("HeadsetApplication constructed");

        // getApplicationContext() returns LoadedApk.mApplication. DeviceConfig, which CMS reads its gatekeepers from,
        // goes through ActivityThread.currentApplication(), which is mInitialApplication, without a null check.
        field(loadedApk.getClass(), "mApplication").set(loadedApk, app);
        field(thread.getClass(), "mInitialApplication").set(thread, app);
        invoke(method(Application.class, "attach", Context.class), app, context);
        setOuterContext(context, app);
        log("HeadsetApplication attached");

        log("calling HeadsetApplication.onCreate()");
        try {
            app.onCreate();
        } catch (Throwable t) {
            fail("HeadsetApplication.onCreate() failed", t);
        }
        log("HeadsetApplication.onCreate() returned");

        Looper.loop();
        throw new IllegalStateException("main looper exited");
    }

    /** Exits unless the property that keeps CMS from flashing the controllers is exactly "true". */
    private static void requireGuard() throws Exception {
        Method get = method(Class.forName("android.os.SystemProperties"), "get", String.class, String.class);
        String value = (String) invoke(get, null, GUARD, "");
        log("guard " + GUARD + " = \"" + value + "\"");
        if (!"true".equals(value)) {
            refuse("refusing to start: " + GUARD + " must be set to true before CMSHeadset is loaded, otherwise it may"
                    + " update the controller firmware");
        }
    }

    /**
     * libhzos.meta.so needs libnativehelper.so and libvndksupport.so needs libdl_android.so. On this GSI both live in
     * APEX directories that the class loader linker namespace cannot read; loading staged renamed copies with
     * System.load() registers their SONAMEs in that namespace so DT_NEEDED lookup of libcmsservice-headset.so succeeds.
     */
    private static void preloadRuntimeLibraries(String libDir) {
        if (libDir == null || libDir.isEmpty()) {
            refuse("missing libDir for staged runtime libraries " + String.join(", ", PRELOAD));
        }
        for (String name : PRELOAD) {
            File library = new File(libDir, name);
            if (!library.isFile()) refuse("missing staged runtime library: " + library);
            System.load(library.getAbsolutePath());
            log("preloaded " + library);
        }
    }

    /** The part of ActivityThread.attach(true, 0) this process needs: no "android" application, no Instrumentation. */
    private static Object createActivityThread() throws Exception {
        Class<?> type = Class.forName("android.app.ActivityThread");
        Constructor<?> constructor = type.getDeclaredConstructor();
        constructor.setAccessible(true);
        Object thread = newInstance(constructor);
        field(type, "mSystemThread").setBoolean(thread, true);
        field(type, "sCurrentActivityThread").set(null, thread);
        return thread;
    }

    private static ApplicationInfo createApplicationInfo(File apk, File data, String libDir) throws Exception {
        for (String name : DATA_DIRS) {
            File dir = new File(data, name);
            if (!dir.isDirectory() && !dir.mkdirs()) throw new IllegalStateException("cannot create " + dir);
        }
        ApplicationInfo info = new ApplicationInfo();
        info.packageName = PACKAGE;
        info.processName = PACKAGE;
        info.className = APPLICATION;
        info.sourceDir = apk.getPath();
        info.publicSourceDir = apk.getPath();
        info.dataDir = data.getPath();
        info.deviceProtectedDataDir = data.getPath();
        field(ApplicationInfo.class, "credentialProtectedDataDir").set(info, data.getPath());
        // Informational only: the class loader takes its library path from LD_LIBRARY_PATH.
        info.nativeLibraryDir = libDir;
        info.uid = Process.myUid();
        info.targetSdkVersion = TARGET_SDK;
        info.compileSdkVersion = TARGET_SDK;
        info.flags = ApplicationInfo.FLAG_SYSTEM | ApplicationInfo.FLAG_HAS_CODE;
        info.enabled = true;
        return info;
    }

    /**
     * Neither getPackageInfoNoCheck() nor the LoadedApk constructor queries the package manager, but the class loader
     * that getResources() asks for would be created with IPackageManager.notifyPackageUse(). The APK is already on
     * CLASSPATH, so this process's own loader is set first, which also keeps a single copy of the CMS classes.
     */
    private static Object createLoadedApk(Object thread, ApplicationInfo info, ClassLoader loader) throws Exception {
        Class<?> compatibility = Class.forName("android.content.res.CompatibilityInfo");
        Object defaults = field(compatibility, "DEFAULT_COMPATIBILITY_INFO").get(null);
        Object loadedApk = invoke(method(thread.getClass(), "getPackageInfoNoCheck", ApplicationInfo.class, compatibility),
                thread, info, defaults);
        field(loadedApk.getClass(), "mClassLoader").set(loadedApk, loader);
        return loadedApk;
    }

    private static Context createContext(Object thread, Object loadedApk) throws Exception {
        // The op package is the platform name for our uid ("root"), not the uninstalled APK package, so AppOpsService
        // checkPackage() calls from ConnectivityService and WifiServiceImpl accept it (docs/CMS_IDENTITY_COMPAT.md).
        Context context = CmsCompat.createAppContext(thread, loadedApk);
        // ResourcesManager only logs an APK it cannot open and returns null.
        Resources resources = context.getResources();
        if (resources == null) throw new IllegalStateException("no resources, see logcat for ResourcesManager");
        return context;
    }

    private static Application createApplication(ClassLoader loader) {
        try {
            Constructor<?> constructor = Class.forName(APPLICATION, true, loader).getDeclaredConstructor();
            constructor.setAccessible(true);
            return (Application) newInstance(constructor);
        } catch (Throwable t) {
            fail("cannot construct " + APPLICATION, t);
            throw new AssertionError(t);
        }
    }

    private static void setOuterContext(Context context, Application app) throws Exception {
        Method set;
        try {
            set = method(context.getClass(), "setOuterContext", Context.class);
        } catch (NoSuchMethodException e) {
            log("ContextImpl.setOuterContext() is missing, continuing without it");
            return;
        }
        invoke(set, context, app);
    }

    /** Resolves the CMS library without loading it, null if LD_LIBRARY_PATH does not have it. */
    private static String findLibrary(ClassLoader loader) throws Exception {
        return (String) invoke(method(ClassLoader.class, "findLibrary", String.class), loader, LIBRARY);
    }

    private static Method method(Class<?> type, String name, Class<?>... parameters) throws NoSuchMethodException {
        Method method = type.getDeclaredMethod(name, parameters);
        method.setAccessible(true);
        return method;
    }

    private static Field field(Class<?> type, String name) throws NoSuchFieldException {
        Field field = type.getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }

    private static Object invoke(Method method, Object target, Object... args) throws Exception {
        try {
            return method.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw unwrap(e);
        }
    }

    private static Object newInstance(Constructor<?> constructor) throws Exception {
        try {
            return constructor.newInstance();
        } catch (InvocationTargetException e) {
            throw unwrap(e);
        }
    }

    private static Exception unwrap(InvocationTargetException e) {
        Throwable cause = e.getCause();
        if (cause instanceof Error) throw (Error) cause;
        return cause instanceof Exception ? (Exception) cause : e;
    }

    private static void log(String message) {
        System.out.println("[CmsHost] " + message);
        System.out.flush();
    }

    private static void refuse(String message) {
        System.err.println("[CmsHost] " + message);
        System.err.flush();
        System.exit(2);
    }

    private static void fail(String message, Throwable t) {
        System.err.println("[CmsHost] " + message);
        t.printStackTrace();
        System.err.flush();
        System.exit(1);
    }
}
