import android.graphics.Rect;
import android.os.IBinder;
import android.view.SurfaceControl;

import java.lang.reflect.Constructor;
import java.lang.reflect.Method;

/**
 * Head-locked flat screen without any XR runtime: SurfaceFlinger shows the Android desktop once per eye.
 *
 * <p>The GSI spreads one desktop across both eyes, so each eye sees a different half. This mirrors the
 * WindowManager root twice, scaled into the middle of each eye, on black. Nothing follows the head, so the
 * picture stays fixed in view. There is no lens distortion or chromatic correction.
 *
 * <p>Run as root: {@code CLASSPATH=hzos-xr-tools.jar app_process /system/bin FlatStereo
 * [scale=0.36] [shift=0] [y=0] [layer=1500000]}. The layers go away when the process exits.
 */
public final class FlatStereo {
    public static void main(String[] args) throws Exception {
        float scale = option(args, "scale", 0.36f);
        // Pixels each picture moves towards the nose; raise it if the two images do not fuse.
        float shift = option(args, "shift", 0f);
        float yOffset = option(args, "y", 0f);
        int layer = (int) option(args, "layer", 1500000f);

        Object windowManager = Class.forName("android.view.WindowManagerGlobal")
                .getMethod("getWindowManagerService").invoke(null);
        android.graphics.Point size = new android.graphics.Point();
        find(windowManager.getClass(), "getInitialDisplaySize").invoke(windowManager, 0, size);
        float eyeWidth = size.x / 2f;
        float width = size.x * scale, height = size.y * scale;
        System.out.println("display " + size.x + "x" + size.y + ", picture " + width + "x" + height + " per eye");

        SurfaceControl.Transaction transaction = new SurfaceControl.Transaction();
        SurfaceControl root = builder("hzos_flat_stereo", "setContainerLayer");
        call(transaction, "setLayerStack", root, 0);
        transaction.setLayer(root, layer);
        call(transaction, "show", root);

        SurfaceControl black = builder("hzos_flat_stereo_black", "setColorLayer");
        transaction.reparent(black, root).setLayer(black, 0);
        call(transaction, "setColor", black, new float[] {0f, 0f, 0f});
        call(transaction, "setWindowCrop", black, new Rect(0, 0, size.x, size.y));
        call(transaction, "show", black);

        SurfaceControl[] eyes = new SurfaceControl[2];
        for (int eye = 0; eye < 2; eye++) {
            // The crop on the container keeps each picture inside its own eye.
            SurfaceControl clip = builder("hzos_flat_stereo_eye" + eye, "setContainerLayer");
            transaction.reparent(clip, root).setLayer(clip, 1);
            call(transaction, "setWindowCrop", clip,
                    new Rect((int) (eye * eyeWidth), 0, (int) ((eye + 1) * eyeWidth), size.y));
            call(transaction, "show", clip);

            Constructor<SurfaceControl> empty = SurfaceControl.class.getDeclaredConstructor();
            empty.setAccessible(true);
            eyes[eye] = empty.newInstance();
            Object mirrored = find(windowManager.getClass(), "mirrorDisplay").invoke(windowManager, 0, eyes[eye]);
            if (!Boolean.TRUE.equals(mirrored) || !eyes[eye].isValid()) {
                throw new IllegalStateException("mirrorDisplay failed for eye " + eye);
            }
            float centre = eyeWidth * (eye + 0.5f) + (eye == 0 ? shift : -shift);
            transaction.reparent(eyes[eye], clip).setLayer(eyes[eye], 1);
            call(transaction, "setMatrix", eyes[eye], scale, 0f, 0f, scale);
            transaction.setPosition(eyes[eye], centre - width / 2, (size.y - height) / 2 + yOffset);
            call(transaction, "show", eyes[eye]);
        }
        transaction.apply();
        System.out.println("flat stereo is on; stop this process to remove it");
        Thread.sleep(Long.MAX_VALUE);
    }

    private static float option(String[] args, String name, float fallback) {
        for (String arg : args) {
            if (arg.startsWith(name + "=")) {
                return Float.parseFloat(arg.substring(name.length() + 1));
            }
        }
        return fallback;
    }

    private static SurfaceControl builder(String name, String kind) throws Exception {
        SurfaceControl.Builder builder = new SurfaceControl.Builder().setName(name);
        find(SurfaceControl.Builder.class, kind).invoke(builder);
        return builder.build();
    }

    private static void call(SurfaceControl.Transaction transaction, String name, Object... args) throws Exception {
        for (Method method : SurfaceControl.Transaction.class.getMethods()) {
            if (method.getName().equals(name) && accepts(method.getParameterTypes(), args)) {
                method.invoke(transaction, args);
                return;
            }
        }
        throw new NoSuchMethodException("SurfaceControl.Transaction." + name);
    }

    private static boolean accepts(Class<?>[] types, Object[] args) {
        if (types.length != args.length) {
            return false;
        }
        for (int i = 0; i < types.length; i++) {
            Class<?> type = types[i];
            if (type == int.class ? !(args[i] instanceof Integer)
                    : type == float.class ? !(args[i] instanceof Float) : !type.isInstance(args[i])) {
                return false;
            }
        }
        return true;
    }

    private static Method find(Class<?> type, String name) throws NoSuchMethodException {
        for (Method method : type.getMethods()) {
            if (method.getName().equals(name)) {
                method.setAccessible(true);
                return method;
            }
        }
        throw new NoSuchMethodException(type + "." + name);
    }
}
