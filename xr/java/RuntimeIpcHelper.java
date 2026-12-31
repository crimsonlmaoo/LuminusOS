import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Looper;
import android.os.Parcel;
import android.os.RemoteException;

import java.util.Arrays;

/**
 * Stand-in for the "runtimeipchelper" service that Meta's system_server publishes.
 *
 * <p>The v2.10 RIPC libraries use it to start the runtime service on demand and to read the current user.
 * It runs as root, so it only ever starts the XR runtime package.
 */
public final class RuntimeIpcHelper extends Binder implements IInterface {
    private static final String DESCRIPTOR = "oculus.internal.IRuntimeIpcHelper";
    private static final String RUNTIME = "com.oculus.systemdriver";
    private static final int START_SERVICE = 1;
    private static final int GET_CURRENT_USER_ID = 2;

    private RuntimeIpcHelper() {
        attachInterface(this, DESCRIPTOR);
    }

    @Override
    public IBinder asBinder() {
        return this;
    }

    @Override
    protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
        switch (code) {
            case START_SERVICE:
                data.enforceInterface(DESCRIPTOR);
                startService(data.readString(), data.readString(), data.readInt() != 0);
                reply.writeNoException();
                return true;
            case GET_CURRENT_USER_ID:
                data.enforceInterface(DESCRIPTOR);
                reply.writeNoException();
                reply.writeInt(0);
                return true;
            default:
                return super.onTransact(code, data, reply, flags);
        }
    }

    private static void startService(String first, String second, boolean flag) {
        System.out.println("startService(" + first + ", " + second + ", " + flag + ") from uid " + getCallingUid());
        String name = first != null && first.equals(RUNTIME) ? second : null;
        if (name == null || !name.matches("[A-Za-z0-9_.$/]+")) {
            System.out.println("ignored: only " + RUNTIME + " may be started");
            return;
        }
        String component = RUNTIME + "/" + name.substring(name.indexOf('/') + 1);
        String[] command = {"am", "start-foreground-service", "-n", component};
        long identity = clearCallingIdentity();
        try {
            new ProcessBuilder(command).inheritIO().start();
        } catch (java.io.IOException e) {
            System.out.println(Arrays.toString(command) + " failed: " + e);
        } finally {
            restoreCallingIdentity(identity);
        }
    }

    public static void main(String[] args) throws Exception {
        Class.forName("android.os.ServiceManager").getMethod("addService", String.class, IBinder.class)
                .invoke(null, "runtimeipchelper", new RuntimeIpcHelper());
        System.out.println("runtimeipchelper published");
        Looper.prepare();
        Looper.loop();
    }
}
