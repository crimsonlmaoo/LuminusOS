package com.hzos.flatxr;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.util.Log;
import android.view.KeyEvent;
import android.view.accessibility.AccessibilityEvent;

/**
 * Global Volume Down filter for the XR window manager. When an app window is focused on its own display the
 * shell activity no longer receives hardware keys, so this accessibility key filter catches Volume Down in
 * any XR focus state and forwards press/release to {@link FlatXrActivity}.
 */
public final class XrKeyService extends AccessibilityService {
    private static final String TAG = "XrKeyService";

    @Override
    protected void onServiceConnected() {
        AccessibilityServiceInfo info = getServiceInfo();
        if (info != null) {
            Log.i(TAG, "connected: flags=" + Integer.toHexString(info.flags) + " capabilities="
                    + Integer.toHexString(info.getCapabilities()) + " events=" + Integer.toHexString(info.eventTypes));
            info.flags |= AccessibilityServiceInfo.FLAG_REQUEST_FILTER_KEY_EVENTS;
            try {
                setServiceInfo(info);
                Log.i(TAG, "requested key filter flag, flags=" + Integer.toHexString(info.flags));
            } catch (RuntimeException error) {
                Log.w(TAG, "setServiceInfo failed", error);
            }
        } else {
            Log.i(TAG, "connected without service info");
        }
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
    }

    @Override
    public void onInterrupt() {
    }

    @Override
    protected boolean onKeyEvent(KeyEvent event) {
        if (event.getKeyCode() == KeyEvent.KEYCODE_VOLUME_DOWN) {
            Log.d(TAG, "volume down action=" + event.getAction() + " repeat=" + event.getRepeatCount());
            if (event.getAction() == KeyEvent.ACTION_DOWN) {
                if (event.getRepeatCount() == 0) FlatXrActivity.onShellVolumeKey(true);
            } else if (event.getAction() == KeyEvent.ACTION_UP) {
                FlatXrActivity.onShellVolumeKey(false);
            }
            return true;
        }
        return super.onKeyEvent(event);
    }
}
