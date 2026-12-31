package com.hzos.flatxr;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Receives Volume Down press/release from the focused XR shell activity (org.hzos.shell). */
public final class ShellKeyReceiver extends BroadcastReceiver {
    public static final String ACTION_SHELL_KEY = "com.hzos.flatxr.action.SHELL_KEY";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !ACTION_SHELL_KEY.equals(intent.getAction())) return;
        FlatXrActivity.onShellVolumeKey(intent.getBooleanExtra("down", false));
    }
}
