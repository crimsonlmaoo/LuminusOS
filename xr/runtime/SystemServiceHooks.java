package com.hzos.xr.app;

import android.content.Context;
import android.util.Log;

import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Map;

/**
 * Gives the runtime's Java code a working {@code horizonos.os.preferences.PreferencesManager}.
 *
 * <p>On stock, system_server's Oculus-modified framework registers that manager as a system service.
 * The GSI's AOSP framework does not know the class, so {@code context.getSystemService(PreferencesManager.class)}
 * returns null and both VrRuntimeService$UserContext and the obfuscated LatestPreferencesManager (X.9J) throw
 * NullPointerException while the runtime initializes. The class itself is already on this APK's class path
 * (the merged framework dex); it only needs a ServiceFetcher in SystemServiceRegistry.
 */
public final class SystemServiceHooks {
    private static final String TAG = "HzosXrRuntime";
    private static final String PREFERENCES_MANAGER = "horizonos.os.preferences.PreferencesManager";
    private static boolean preferencesInstalled;

    private SystemServiceHooks() {}

    private static String firstEntry(Map<Object, Object> map) {
        for (Map.Entry<Object, Object> e : map.entrySet()) {
            return (e.getKey() == null ? "null" : e.getKey().getClass().getSimpleName()) + "->"
                    + (e.getValue() == null ? "null" : e.getValue().getClass().getSimpleName());
        }
        return "empty";
    }

    @SuppressWarnings("unchecked")
    private static Map<Object, Object> registryMap(Class<?> registry, String field) throws Exception {
        Field declared = registry.getDeclaredField(field);
        declared.setAccessible(true);
        return (Map<Object, Object>) declared.get(null);
    }

    /** Idempotent; safe to call from any thread before the runtime service starts. */
    public static synchronized boolean installPreferencesManager(Context context) {
        if (preferencesInstalled) {
            return true;
        }
        try {
            final Class<?> manager = Class.forName(PREFERENCES_MANAGER);
            final String name = PREFERENCES_MANAGER;
            Class<?> registry = Class.forName("android.app.SystemServiceRegistry");
            // Device-inspected layout of this GSI's SystemServiceRegistry (Android 14):
            //   SYSTEM_SERVICE_NAMES          Class<?> -> String service name (what getSystemServiceName reads)
            //   SYSTEM_SERVICE_CLASS_NAMES    other bookkeeping (String -> String), not needed here
            //   SYSTEM_SERVICE_FETCHERS       String -> ServiceFetcher<?> (what getSystemService(name) reads)
            // getSystemService(Class) resolves the class to a name via SYSTEM_SERVICE_NAMES, then looks the
            // fetcher up by that name. Putting the class into SYSTEM_SERVICE_CLASS_NAMES does nothing.
            Map<Object, Object> classToName = registryMap(registry, "SYSTEM_SERVICE_NAMES");
            Map<Object, Object> fetchers = registryMap(registry, "SYSTEM_SERVICE_FETCHERS");
            if (classToName.containsKey(manager) || fetchers.containsKey(name)) {
                preferencesInstalled = true;
                return true;
            }
            Class<?> fetcher = Class.forName("android.app.SystemServiceRegistry$ServiceFetcher");
            // SystemServiceRegistry$ServiceFetcher.getService(ContextImpl ctx): the AOSP registry types it
            // with ContextImpl, which is a Context (and is exactly the argument it passes).
            Object proxy = Proxy.newProxyInstance(registry.getClassLoader(), new Class<?>[]{fetcher},
                    new InvocationHandler() {
                        @Override
                        public Object invoke(Object self, Method method, Object[] args) throws Throwable {
                            String name = method.getName();
                            if (name.equals("getService") && args != null && args.length == 1
                                    && args[0] instanceof Context) {
                                return manager.getConstructor(Context.class).newInstance(args[0]);
                            }
                            if (name.equals("toString")) {
                                return "HzosPreferencesManagerFetcher";
                            }
                            if (name.equals("hashCode")) {
                                return System.identityHashCode(self);
                            }
                            if (name.equals("equals")) {
                                return self == args[0];
                            }
                            return null;
                        }
                    });
            classToName.put(manager, name);
            fetchers.put(name, proxy);
            preferencesInstalled = true;
            Object resolved = null;
            Object resolvedByName = null;
            String direct;
            if (context != null) {
                try {
                    direct = String.valueOf(manager.getConstructor(Context.class).newInstance(context).getClass().getName());
                } catch (Throwable t) {
                    direct = "ERROR " + t;
                }
                try {
                    resolved = context.getSystemService((Class) manager);
                } catch (Throwable t) {
                    Log.e(TAG, "lookup by class after registration failed", t);
                }
                try {
                    resolvedByName = context.getSystemService(name);
                } catch (Throwable t) {
                    Log.e(TAG, "lookup by name after registration failed", t);
                }
            } else {
                direct = "no context";
            }
            String lookupName;
            try {
                Method m = registry.getMethod("getSystemServiceName", Class.class);
                lookupName = String.valueOf(m.invoke(null, manager));
            } catch (Throwable t) {
                lookupName = "ERROR " + t;
            }
            Log.i(TAG, "registered " + PREFERENCES_MANAGER + " with SystemServiceRegistry (class->name="
                    + classToName.get(manager) + ", name->fetcher=" + (fetchers.get(name) != null)
                    + ", direct=" + direct
                    + ", byClass=" + (resolved == null ? "null" : resolved.getClass().getName())
                    + ", byName=" + (resolvedByName == null ? "null" : resolvedByName.getClass().getName())
                    + ", lookupName=" + lookupName + ")");
            return true;
        } catch (Throwable t) { // the runtime must still get a chance to start and report its own errors
            Log.e(TAG, "could not register " + PREFERENCES_MANAGER, t);
            return false;
        }
    }
}
