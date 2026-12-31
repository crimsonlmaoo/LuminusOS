import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Looper;
import android.os.Parcel;
import android.os.RemoteException;

import java.io.FileDescriptor;
import java.io.PrintWriter;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

/**
 * A small raw-Binder replacement for Meta's {@code IVrPowerManager} system service.
 *
 * <p>The AOSP GSI does not provide the Meta service expected by the XR runtime. This
 * implementation publishes the same Binder name and wire protocol, and reports the display's
 * interactive state using the raw state values understood by the runtime.
 */
public final class VrPowerManagerService extends Binder implements IInterface {
    private static final String SERVICE_NAME = "oculus.internal.power.IVrPowerManager/default";
    private static final String SERVICE_ALIAS = "vrpowermanager";
    private static final String DESCRIPTOR = "oculus.internal.power.IVrPowerManager";
    private static final String CLIENT_DESCRIPTOR = "oculus.internal.power.IVrPowerManagerClient";
    private static final int REGISTER_CLIENT = 1;
    private static final int UNREGISTER_CLIENT = 2;
    private static final int ACQUIRE_LOCK = 3;
    private static final int RELEASE_LOCK = 4;
    private static final int IS_LOCKED = 5;
    private static final int GET_INTERFACE_HASH = 0xfffffe;
    private static final int GET_INTERFACE_VERSION = 0xffffff;
    private static final int STATE_HEADSET_MOUNTED = 1;
    private static final int STATE_HEADSET_UNMOUNTED = 2;
    private static final int STATE_STANDBY = 3;
    private static final int STATE_WAITING_FOR_SLEEP_MSG = 4;
    private static final int STATE_WARM_UP = 5;

    private static final Object LOCK = new Object();
    private static final Map<IBinder, ClientDeathRecipient> CLIENTS = new IdentityHashMap<>();
    private static final Map<IBinder, Integer> LOCK_HOLDERS = new IdentityHashMap<>();
    private static volatile VrPowerManagerService publishedService;

    private volatile int currentState;
    private boolean powerWarningActive;

    private VrPowerManagerService(int initialState) {
        attachInterface(this, DESCRIPTOR);
        currentState = initialState;
    }

    @Override
    public IBinder asBinder() {
        return this;
    }

    @Override
    protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
        switch (code) {
            case REGISTER_CLIENT: {
                data.enforceInterface(DESCRIPTOR);
                IBinder client = data.readStrongBinder();
                registerClient(client);
                writeNoException(reply);
                return true;
            }
            case UNREGISTER_CLIENT: {
                data.enforceInterface(DESCRIPTOR);
                IBinder client = data.readStrongBinder();
                unregisterClient(client);
                writeNoException(reply);
                return true;
            }
            case ACQUIRE_LOCK: {
                data.enforceInterface(DESCRIPTOR);
                IBinder token = data.readStrongBinder();
                int lockType = data.readInt();
                acquireLock(token, lockType, getCallingUid());
                writeNoException(reply);
                return true;
            }
            case RELEASE_LOCK: {
                data.enforceInterface(DESCRIPTOR);
                IBinder token = data.readStrongBinder();
                int lockType = data.readInt();
                releaseLock(token, lockType, getCallingUid());
                writeNoException(reply);
                return true;
            }
            case IS_LOCKED: {
                data.enforceInterface(DESCRIPTOR);
                int lockType = data.readInt();
                boolean locked = isLocked(lockType);
                log("isPowerStateLocked(" + lockType + ")=" + locked + " uid=" + getCallingUid()
                        + " clients=" + clientCount());
                writeNoException(reply);
                if (reply != null) reply.writeInt(locked ? 1 : 0);
                return true;
            }
            case GET_INTERFACE_HASH:
                data.enforceInterface(DESCRIPTOR);
                writeNoException(reply);
                if (reply != null) reply.writeString("notfrozen");
                return true;
            case GET_INTERFACE_VERSION:
                data.enforceInterface(DESCRIPTOR);
                writeNoException(reply);
                if (reply != null) reply.writeInt(3);
                return true;
            default:
                return super.onTransact(code, data, reply, flags);
        }
    }

    private static void writeNoException(Parcel reply) {
        if (reply != null) reply.writeNoException();
    }

    private void registerClient(IBinder client) {
        if (client == null) {
            log("registerClient(null) ignored uid=" + getCallingUid() + " clients=" + clientCount());
            return;
        }

        synchronized (LOCK) {
            if (!CLIENTS.containsKey(client)) {
                ClientDeathRecipient recipient = new ClientDeathRecipient(client);
                try {
                    client.linkToDeath(recipient, 0);
                    CLIENTS.put(client, recipient);
                } catch (RemoteException e) {
                    log("registerClient: dead client uid=" + getCallingUid() + " clients=" + CLIENTS.size());
                    return;
                }
            }
        }

        log("registerClient uid=" + getCallingUid() + " clients=" + clientCount());
        int state = currentState;
        if (isExposedState(state)) sendState(client, state);
    }

    private void unregisterClient(IBinder client) {
        ClientDeathRecipient recipient;
        synchronized (LOCK) {
            recipient = CLIENTS.remove(client);
        }
        if (recipient != null && client != null) {
            try {
                client.unlinkToDeath(recipient, 0);
            } catch (RuntimeException ignored) {
                // The client may have died while unregistering.
            }
        }
        log("unregisterClient uid=" + getCallingUid() + " clients=" + clientCount());
    }

    private void acquireLock(IBinder token, int lockType, int uid) {
        if (token != null && lockType > 0) {
            synchronized (LOCK) {
                int mask = LOCK_HOLDERS.containsKey(token) ? LOCK_HOLDERS.get(token) : 0;
                LOCK_HOLDERS.put(token, mask | lockBit(lockType));
            }
        }
        log("acquirePowerStateLock(" + lockType + ") uid=" + uid + " clients=" + clientCount());
    }

    private void releaseLock(IBinder token, int lockType, int uid) {
        if (token != null && lockType > 0) {
            synchronized (LOCK) {
                Integer oldMask = LOCK_HOLDERS.get(token);
                if (oldMask != null) {
                    int newMask = oldMask & ~lockBit(lockType);
                    if (newMask == 0) LOCK_HOLDERS.remove(token);
                    else LOCK_HOLDERS.put(token, newMask);
                }
            }
        }
        log("releasePowerStateLock(" + lockType + ") uid=" + uid + " clients=" + clientCount());
    }

    private boolean isLocked(int lockType) {
        if (lockType <= 0) return false;
        int bit = lockBit(lockType);
        synchronized (LOCK) {
            for (Integer mask : LOCK_HOLDERS.values()) {
                if ((mask & bit) != 0) return true;
            }
        }
        return false;
    }

    private static int lockBit(int lockType) {
        return 1 << ((lockType - 1) & 31);
    }

    private void onClientDeath(IBinder client, ClientDeathRecipient recipient) {
        synchronized (LOCK) {
            if (CLIENTS.get(client) == recipient) CLIENTS.remove(client);
            LOCK_HOLDERS.remove(client);
        }
        log("client died; clients=" + clientCount());
    }

    private void setState(int state, boolean interactive) {
        int previous = currentState;
        if (previous == state) return;
        currentState = state;
        log("state " + previous + " -> " + state + " (interactive=" + interactive + ")");

        if (!isExposedState(state)) return;
        List<IBinder> snapshot;
        synchronized (LOCK) {
            snapshot = new ArrayList<>(CLIENTS.keySet());
        }
        for (IBinder client : snapshot) sendState(client, state);
    }

    private static boolean isExposedState(int state) {
        return state == STATE_HEADSET_MOUNTED || state == STATE_HEADSET_UNMOUNTED
                || state == STATE_STANDBY || state == STATE_WARM_UP;
    }

    private void sendState(IBinder client, int state) {
        if (!isExposedState(state)) return;
        Parcel data = Parcel.obtain();
        try {
            data.writeInterfaceToken(CLIENT_DESCRIPTOR);
            data.writeInt(state);
            if (!client.transact(1, data, null, IBinder.FLAG_ONEWAY)) {
                dropDeadClient(client, "callback transaction rejected");
            }
        } catch (RemoteException | RuntimeException e) {
            dropDeadClient(client, "callback failed: " + e.getClass().getSimpleName());
        } finally {
            data.recycle();
        }
    }

    private void dropDeadClient(IBinder client, String reason) {
        ClientDeathRecipient recipient;
        synchronized (LOCK) {
            recipient = CLIENTS.remove(client);
            LOCK_HOLDERS.remove(client);
        }
        if (recipient != null) {
            try {
                client.unlinkToDeath(recipient, 0);
            } catch (RuntimeException ignored) {
                // The remote endpoint is already unavailable.
            }
            log("removed client (" + reason + "); clients=" + clientCount());
        }
    }

    @Override
    protected void dump(FileDescriptor fd, PrintWriter writer, String[] args) {
        synchronized (LOCK) {
            writer.println("VrPowerManagerService state=" + currentState);
            writer.println("clients=" + CLIENTS.size());
            writer.println("lockHolders=" + LOCK_HOLDERS.size());
        }
        writer.flush();
    }

    private int clientCount() {
        synchronized (LOCK) {
            return CLIENTS.size();
        }
    }

    private static boolean readInteractive() {
        try {
            Class<?> serviceManager = Class.forName("android.os.ServiceManager");
            Method getService = serviceManager.getDeclaredMethod("getService", String.class);
            getService.setAccessible(true);
            IBinder powerBinder = (IBinder) getService.invoke(null, "power");
            if (powerBinder == null) throw new IllegalStateException("power service is unavailable");

            Class<?> stub = Class.forName("android.os.IPowerManager$Stub");
            Method asInterface = stub.getDeclaredMethod("asInterface", IBinder.class);
            asInterface.setAccessible(true);
            Object power = asInterface.invoke(null, powerBinder);
            if (power == null) throw new IllegalStateException("IPowerManager proxy is unavailable");

            Class<?> powerInterface = Class.forName("android.os.IPowerManager");
            Method isInteractive = powerInterface.getDeclaredMethod("isInteractive");
            isInteractive.setAccessible(true);
            return (Boolean) isInteractive.invoke(power);
        } catch (Throwable failure) {
            Throwable cause = failure instanceof InvocationTargetException
                    && ((InvocationTargetException) failure).getCause() != null
                    ? ((InvocationTargetException) failure).getCause() : failure;
            throw new IllegalStateException(cause);
        }
    }

    private synchronized void pollInteractive() {
        try {
            boolean interactive = readInteractive();
            if (powerWarningActive) {
                powerWarningActive = false;
                log("power service is available again");
            }
            setState(interactive ? STATE_HEADSET_MOUNTED : STATE_STANDBY, interactive);
        } catch (Throwable failure) {
            if (!powerWarningActive) {
                powerWarningActive = true;
                log("warning: cannot read display interactive state (" + failure.getMessage()
                        + "); falling back to raw state 1");
            }
            setState(STATE_HEADSET_MOUNTED, true);
        }
    }

    private static void publish(String name, VrPowerManagerService service) throws Exception {
        Class<?> serviceManager = Class.forName("android.os.ServiceManager");
        Method addService = serviceManager.getDeclaredMethod("addService", String.class, IBinder.class);
        addService.setAccessible(true);
        addService.invoke(null, name, service);
    }

    private static void log(String message) {
        System.out.println("[VrPowerManager] " + message);
        System.out.flush();
    }

    private static final class ClientDeathRecipient implements IBinder.DeathRecipient {
        private final IBinder client;

        ClientDeathRecipient(IBinder client) {
            this.client = client;
        }

        @Override
        public void binderDied() {
            VrPowerManagerService service = publishedService;
            if (service != null) service.onClientDeath(client, this);
        }
    }

    public static void main(String[] args) throws Exception {
        Integer forcedState = null;
        int pollMs = 500;
        for (int i = 0; i < args.length; i++) {
            if ("--state".equals(args[i]) && i + 1 < args.length) {
                forcedState = Integer.parseInt(args[++i]);
                if (forcedState < STATE_HEADSET_MOUNTED || forcedState > STATE_WARM_UP) {
                    throw new IllegalArgumentException("--state must be from 1 through 5");
                }
            } else if ("--poll-ms".equals(args[i]) && i + 1 < args.length) {
                pollMs = Integer.parseInt(args[++i]);
                if (pollMs < 100) throw new IllegalArgumentException("--poll-ms must be at least 100");
            } else {
                throw new IllegalArgumentException("usage: VrPowerManagerService [--state 1..5] [--poll-ms >=100]");
            }
        }

        boolean autoMode = forcedState == null;
        boolean initialInteractive = true;
        boolean initialReadFailed = false;
        int initialState;
        if (autoMode) {
            try {
                initialInteractive = readInteractive();
            } catch (Throwable failure) {
                initialInteractive = true;
                initialReadFailed = true;
                System.out.flush();
                log("warning: cannot read display interactive state (" + failure.getMessage()
                        + "); falling back to raw state 1");
            }
            initialState = initialInteractive ? STATE_HEADSET_MOUNTED : STATE_STANDBY;
        } else {
            initialState = forcedState;
            log("forced raw state " + initialState
                    + (initialState == STATE_WAITING_FOR_SLEEP_MSG ? " (not exposed to clients)" : ""));
        }

        VrPowerManagerService service = new VrPowerManagerService(initialState);
        service.powerWarningActive = initialReadFailed;
        publishedService = service;

        try {
            publish(SERVICE_NAME, service);
            log("published " + SERVICE_NAME);
        } catch (Throwable failure) {
            log("error: failed to publish " + SERVICE_NAME + ": " + failure);
            throw new IllegalStateException("required service publication failed", failure);
        }
        try {
            publish(SERVICE_ALIAS, service);
            log("published alias " + SERVICE_ALIAS);
        } catch (Throwable failure) {
            log("warning: failed to publish alias " + SERVICE_ALIAS + ": " + failure);
        }

        if (autoMode) {
            final int intervalMs = pollMs;
            Thread poller = new Thread(() -> {
                while (true) {
                    try {
                        Thread.sleep(intervalMs);
                    } catch (InterruptedException ignored) {
                        // This process has no shutdown path; continue polling.
                    }
                    service.pollInteractive();
                }
            }, "VrPowerManager-poller");
            poller.setDaemon(true);
            poller.start();
        }

        Looper.prepare();
        Looper.loop();
    }
}
