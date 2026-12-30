package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.flashlightfix.pd2172f;

import android.database.ContentObserver;

/** Watches the bridge settings for changes made by system_server. */
final class FlashlightSettingsObserver extends ContentObserver {
    private final ClassLoader mClassLoader;

    FlashlightSettingsObserver(ClassLoader cl) {
        super(null);
        mClassLoader = cl;
    }

    @Override
    public void onChange(boolean selfChange) {
        FlashlightSystemUiHooks.onExternalSettingsChanged(mClassLoader);
    }
}
