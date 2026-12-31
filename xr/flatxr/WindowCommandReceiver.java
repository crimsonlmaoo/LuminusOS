package com.hzos.flatxr;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Receives window-manager requests:
 * - {@code com.hzos.flatxr.action.OPEN_WINDOW} with {@code uri} (Intent URI) from HZOS Shell: open a separate
 *   XR app window (own VirtualDisplay + SurfaceTexture + quad),
 * - {@code com.hzos.flatxr.action.CLOSE_WINDOW} with {@code slot},
 * - {@code com.hzos.flatxr.action.CLOSE_ALL_WINDOWS}.
 */
public final class WindowCommandReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        FlatXrActivity.onWindowCommand(intent);
    }
}
