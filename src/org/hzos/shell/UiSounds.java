package org.hzos.shell;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.SoundPool;
import android.util.Log;

import java.util.HashSet;
import java.util.Set;

/** v71 VrShell interface sounds. Missing resources stay silent. */
final class UiSounds {
    private static final String TAG = "HzosShell";
    private static final float VOLUME = 0.22f;

    private final Context context;
    private final Set<Integer> loaded = new HashSet<>();
    private final SoundPool pool;
    final int press;
    final int show;
    final int hide;

    UiSounds(Context context) {
        this.context = context;
        pool = new SoundPool.Builder().setMaxStreams(3).setAudioAttributes(new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build()).build();
        pool.setOnLoadCompleteListener((source, sample, status) -> {
            if (status == 0) loaded.add(sample);
            else Log.w(TAG, "v71 UI sound failed to load: " + sample + " status=" + status);
        });
        press = load("hzos_ui_press");
        show = load("hzos_ui_show");
        hide = load("hzos_ui_hide");
    }

    private int load(String name) {
        int resource = context.getResources().getIdentifier(name, "raw", context.getPackageName());
        try {
            return resource == 0 ? 0 : pool.load(context, resource, 1);
        } catch (RuntimeException error) {
            Log.w(TAG, "v71 UI sound unavailable: " + name, error);
            return 0;
        }
    }

    void play(int sound) {
        if (!loaded.contains(sound)) return;
        AudioManager audio = context.getSystemService(AudioManager.class);
        if (audio.getStreamVolume(AudioManager.STREAM_SYSTEM) <= 0
                || audio.isStreamMute(AudioManager.STREAM_SYSTEM)) return;
        pool.play(sound, VOLUME, VOLUME, 1, 0, 1f);
    }

    void release() { pool.release(); }
}
