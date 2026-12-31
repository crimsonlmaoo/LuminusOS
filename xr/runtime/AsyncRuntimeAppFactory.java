package com.hzos.xr.app;

import android.app.AppComponentFactory;
import android.app.Service;
import android.content.Intent;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;

import com.oculus.vrruntimeservice.VrRuntimeService;

/**
 * Runs the stock VrRuntimeService.onCreate() on its own thread.
 *
 * <p>Its native init takes about 23 s on the GSI and ActivityManager kills a service whose onCreate() holds the
 * main thread for 20 s. stage.py points the manifest's appComponentFactory here, so the component name that
 * clients and the RIPC broker use does not change. The class name has exactly as many characters as the
 * androidx.core.app.CoreComponentFactory it replaces in the binary manifest.
 */
public final class AsyncRuntimeAppFactory extends AppComponentFactory {
    private static final String TAG = "HzosXrRuntime";

    @Override
    public Service instantiateService(ClassLoader loader, String name, Intent intent)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        return name.equals(VrRuntimeService.class.getName())
                ? new AsyncService() : super.instantiateService(loader, name, intent);
    }

    /** Must stay a subclass: native code and the stock receivers hold on to the VrRuntimeService instance. */
    static final class AsyncService extends VrRuntimeService {
        private volatile boolean ready;

        @Override
        public void onCreate() {
            // The stock code creates Handlers and registers listeners, so its thread needs a Looper that keeps running.
            HandlerThread thread = new HandlerThread("VrRuntimeInit");
            thread.start();
            new Handler(thread.getLooper()).post(this::initialize);
        }

        private void initialize() {
            long start = System.nanoTime();
            Log.i(TAG, "stock onCreate started off the main thread");
            // The GSI framework has no horizonos.os.preferences.PreferencesManager system service; register one
            // before the stock code asks for it (UserContext, LatestPreferencesManager X.9J, VolumeReceiver).
            SystemServiceHooks.installPreferencesManager(getApplicationContext() != null ? getApplicationContext() : this);
            super.onCreate();
            ready = true;
            Log.i(TAG, "stock onCreate finished in " + (System.nanoTime() - start) / 1_000_000 + " ms");
        }

        // These reach native code that does not exist until init has finished.
        @Override
        public void onTrimMemory(int level) {
            if (ready) {
                super.onTrimMemory(level);
            }
        }

        @Override
        public void onLowMemory() {
            if (ready) {
                super.onLowMemory();
            }
        }

        @Override
        public void onDestroy() {
            if (ready) {
                super.onDestroy();
            }
        }
    }
}
