import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Looper;
import android.os.Parcel;
import android.os.RemoteException;

/**
 * Minimal stand-in for Meta's system_server service {@code interoperable_volumetric_window}
 * ({@code internal.horizonos.vwr.IInteroperableVolumetricWindowManager}).
 *
 * <p>Without this service the v2.10 XR runtime's ClientMgr init blocks forever in
 * {@code VolumetricWindowManagerImpl::getService() -> ServiceManagerShim::waitForService()} and is
 * killed by DeadlockObserver after 30 s. Every transaction is answered with status=0 plus one
 * 32-bit zero, which reads back as false / 0 / null / empty list for the AIDL client, so init can
 * continue past the lookup. It is installed by {@code hzxr.sh start}.
 */
public final class VolumetricStub extends Binder implements IInterface {
    private static final String NAME = "interoperable_volumetric_window";
    private static final String DESCRIPTOR = "internal.horizonos.vwr.IInteroperableVolumetricWindowManager";
    private static int logged;

    private VolumetricStub() {
        attachInterface(this, DESCRIPTOR);
    }

    @Override
    public IBinder asBinder() {
        return this;
    }

    @Override
    protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
        if (code == INTERFACE_TRANSACTION) {
            reply.writeString(DESCRIPTOR);
            return true;
        }
        if (code == DUMP_TRANSACTION) return true;
        if (logged++ < 24) {
            System.out.println(NAME + " txn " + code + " from uid " + getCallingUid());
        }
        reply.writeNoException();
        reply.writeInt(0);
        return true;
    }

    public static void main(String[] args) throws Exception {
        Class.forName("android.os.ServiceManager")
                .getMethod("addService", String.class, IBinder.class)
                .invoke(null, NAME, new VolumetricStub());
        System.out.println(NAME + " published");
        Looper.prepare();
        Looper.loop();
    }
}
