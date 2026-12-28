package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.shadefix.pd2172f;

import java.lang.reflect.Method;

import io.github.libxposed.api.XposedInterface;
import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * PD2172F GSI notification shade / QS and Launcher smoothness fix
 * (libxposed API 101+).
 *
 * <p>SystemUI: crDroid's SystemUI reads {@code Settings.System
 * "statusbar_colored_icons"} through {@code Settings.System.getIntForUser()}
 * from {@code NotificationIconContainer$IconState.initFrom()} and
 * {@code applyToView()}. Both run for every status bar notification icon on
 * every pre-draw of {@code NotificationStackScrollLayout}, so shade and QS
 * expansion issue about 6.7 synchronous SettingsProvider binder calls per
 * frame (roughly 3 ms of off-CPU time per frame on this device). At 120 Hz
 * that alone exceeds the frame budget and causes jank even with window blur
 * disabled.
 *
 * <p>{@code getIntForUser()} is tiny enough that ART inlines it into those
 * callers, so hooking it alone does not intercept the inlined sites. This
 * module hooks the larger {@code Settings.System.getStringForUser()} that
 * {@code getIntForUser()} delegates to, and caches only that single setting
 * for a short TTL. Per-icon-per-frame binder round trips become a memory read
 * while setting changes still take effect within a second.
 *
 * <p>Launcher: {@code com.android.launcher3} reads its "Background blur
 * depth" preference {@code pref_blur_depth} (default 30) and applies a
 * full-screen background blur to the app drawer and recents. On this device
 * even a 10 px blur adds about 10 ms per frame to those animations, which
 * cannot meet the 120 Hz frame budget. The module forces that preference to
 * 0 so Launcher's blur surface stays off; the rest of the system is unaffected.
 */
public class ShadeFix extends XposedModule {
    private static final String TAG = "ShadeFix";

    // android.util.Log priorities, as ints (no android.jar at build time).
    private static final int LOG_INFO = 4;
    private static final int LOG_ERROR = 6;

    private static final String SYSTEMUI_PACKAGE = "com.android.systemui";
    private static final String LAUNCHER_PACKAGE = "com.android.launcher3";
    private static final String SETTINGS_SYSTEM_CLASS = "android.provider.Settings$System";
    private static final String SETTING_KEY = "statusbar_colored_icons";
    private static final String SHARED_PREFS_IMPL_CLASS = "android.app.SharedPreferencesImpl";
    private static final String LAUNCHER_BLUR_KEY = "pref_blur_depth";
    private static final long CACHE_TTL_MS = 1000L;
    private static final long CACHE_TTL_NANOS = CACHE_TTL_MS * 1000000L;

    private static final Object LOCK = new Object();

    private static boolean sSystemUiHooked;
    private static boolean sLauncherHooked;
    private static volatile String sCachedValue;
    private static volatile boolean sHasCachedValue;
    private static volatile long sFetchedAtNanos;

    @Override
    public void onPackageLoaded(XposedModuleInterface.PackageLoadedParam param) {
        install(param.getPackageName(), param.getDefaultClassLoader());
    }

    @Override
    public void onPackageReady(XposedModuleInterface.PackageReadyParam param) {
        install(param.getPackageName(), param.getClassLoader());
    }

    private void install(String packageName, ClassLoader loader) {
        try {
            if (SYSTEMUI_PACKAGE.equals(packageName)) {
                installSystemUi(loader);
            } else if (LAUNCHER_PACKAGE.equals(packageName)) {
                installLauncher(loader);
            }
        } catch (Throwable t) {
            log(LOG_ERROR, TAG, "hook failed for " + packageName + ": " + t);
        }
    }

    private void installSystemUi(ClassLoader loader) throws Exception {
        synchronized (ShadeFix.class) {
            if (sSystemUiHooked) {
                return;
            }
            Class<?> settingsSystem = Class.forName(SETTINGS_SYSTEM_CLASS, false, loader);
            Method getStringForUser = findGetStringForUser(settingsSystem);
            if (getStringForUser == null) {
                log(LOG_ERROR, TAG, "Settings$System.getStringForUser not found");
                return;
            }
            hook(getStringForUser)
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (!SETTING_KEY.equals(chain.getArg(1))) {
                            return chain.proceed();
                        }
                        if (cacheFresh()) {
                            return sCachedValue;
                        }
                        synchronized (LOCK) {
                            if (cacheFresh()) {
                                return sCachedValue;
                            }
                            Object result = chain.proceed();
                            sCachedValue = (String) result;
                            sHasCachedValue = true;
                            sFetchedAtNanos = System.nanoTime();
                            return result;
                        }
                    });
            sSystemUiHooked = true;
            log(LOG_INFO, TAG, "hooked Settings$System.getStringForUser("
                    + SETTING_KEY + ") cache TTL=" + CACHE_TTL_MS + "ms");
        }
    }

    private void installLauncher(ClassLoader loader) throws Exception {
        synchronized (ShadeFix.class) {
            if (sLauncherHooked) {
                return;
            }
            Class<?> prefsImpl = Class.forName(SHARED_PREFS_IMPL_CLASS, false, loader);
            Method getInt = prefsImpl.getDeclaredMethod("getInt", String.class, int.class);
            hook(getInt)
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (LAUNCHER_BLUR_KEY.equals(chain.getArg(0))) {
                            return 0;
                        }
                        return chain.proceed();
                    });
            sLauncherHooked = true;
            log(LOG_INFO, TAG, "forced Launcher " + LAUNCHER_BLUR_KEY + "=0");
        }
    }

    private static Method findGetStringForUser(Class<?> cls) {
        for (Method m : cls.getDeclaredMethods()) {
            if (!m.getName().equals("getStringForUser")) {
                continue;
            }
            Class<?>[] params = m.getParameterTypes();
            if (params.length == 3
                    && params[1] == String.class
                    && params[2] == int.class
                    && m.getReturnType() == String.class) {
                return m;
            }
        }
        return null;
    }

    private static boolean cacheFresh() {
        long fetchedAt = sFetchedAtNanos;
        return sHasCachedValue && fetchedAt != 0L
                && System.nanoTime() - fetchedAt < CACHE_TTL_NANOS;
    }
}
