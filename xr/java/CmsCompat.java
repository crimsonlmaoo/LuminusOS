import android.app.AppOpsManager;
import android.content.Context;
import android.os.IBinder;
import android.os.Process;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/**
 * App-op attribution for {@link CmsHost}, whose package is not installed. See docs/CMS_IDENTITY_COMPAT.md.
 *
 * <p>ConnectivityService and WifiServiceImpl pass {@code Context.getOpPackageName()} to AppOpsManager.checkPackage(),
 * which rejects a package PackageManager does not know, for uid 0 as well. This names the process by what it is: the
 * name Android itself gives the uid it runs as ("root" for 0, "android" for 1000). Only the op package changes.
 * getPackageName() has to stay com.oculus.os.cm, because CMS looks its own resources up by it.
 */
final class CmsCompat {
    private CmsCompat() {
    }

    /**
     * Replaces the two-argument ContextImpl.createAppContext() call. Must run after the LoadedApk is ready and before
     * Application.attach(): the op package is copied into the AttributionSource and into every derived context, and
     * the managers CMS creates read it from there. Changing the uid after this call would make it wrong.
     */
    static Context createAppContext(Object thread, Object loadedApk) throws Exception {
        String opPackage = opPackageName(Process.myUid());
        Method create = Class.forName("android.app.ContextImpl").getDeclaredMethod("createAppContext",
                thread.getClass(), loadedApk.getClass(), String.class);
        Context context = (Context) invoke(create, null, thread, loadedApk, opPackage);
        if (!opPackage.equals(context.getOpPackageName())) {
            throw new IllegalStateException("op package is " + context.getOpPackageName() + ", not " + opPackage);
        }
        return context;
    }

    /** The platform's name for a uid without its own package, checked with the service that will be asked later. */
    private static String opPackageName(int uid) throws Exception {
        Method resolve = AppOpsManager.class.getDeclaredMethod("resolvePackageName", int.class, String.class);
        String name = (String) invoke(resolve, null, uid, null);
        // Never fall back to some installed package: that would attribute this process to an app it is not.
        if (name == null) throw new IllegalStateException("uid " + uid + " has no platform package name");

        Method getService = Class.forName("android.os.ServiceManager").getDeclaredMethod("getService", String.class);
        Method asInterface = Class.forName("com.android.internal.app.IAppOpsService$Stub")
                .getDeclaredMethod("asInterface", IBinder.class);
        Object appOps = invoke(asInterface, null, invoke(getService, null, Context.APP_OPS_SERVICE));
        if (appOps == null) throw new IllegalStateException("no appops service");
        Method check = Class.forName("com.android.internal.app.IAppOpsService")
                .getDeclaredMethod("checkPackage", int.class, String.class);
        int mode = (Integer) invoke(check, appOps, uid, name);
        if (mode != AppOpsManager.MODE_ALLOWED) {
            throw new IllegalStateException("AppOpsService refuses " + name + " for uid " + uid + ", mode " + mode);
        }
        return name;
    }

    private static Object invoke(Method method, Object target, Object... args) throws Exception {
        method.setAccessible(true);
        try {
            return method.invoke(target, args);
        } catch (InvocationTargetException e) {
            Throwable cause = e.getCause();
            if (cause instanceof Error) throw (Error) cause;
            throw cause instanceof Exception ? (Exception) cause : e;
        }
    }
}
