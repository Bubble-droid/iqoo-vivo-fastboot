package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.flashlightfix.pd2172f;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import io.github.libxposed.api.XposedInterface;

/**
 * Shared reflection, settings and state helpers for the PD2172F flashlight
 * fix. Loaded separately in the SystemUI and system_server processes, so all
 * mutable state is per-process.
 */
final class FlashlightCore {
    static final String TAG = "PD2172F-FlashlightFix";
    private static final int LOG_INFO = 4;
    static final String SETTINGS_SYSTEM = "android.provider.Settings$System";
    static final String SETTINGS_SECURE = "android.provider.Settings$Secure";
    static final String SETTING_BRIGHTNESS = "flashlight_brightness";
    static final String SETTING_ENABLED = "flashlight_enabled";
    static final String CAMERA_MANAGER = "android.hardware.camera2.CameraManager";
    static final int MAX_LEVEL = 10;
    static final int DEFAULT_LEVEL = 5;

    static final Object sLock = new Object();
    static final List<Object> sRepoCallbacks = new ArrayList<>();

    static volatile boolean sBridgeActive;
    static volatile boolean sRepoActive;
    static volatile boolean sStateLoaded;
    static volatile int sLevel = DEFAULT_LEVEL;
    static volatile boolean sEnabled;
    static volatile Object sController;
    static volatile Object sRepo;
    static volatile Object sAppContext;
    private static volatile XposedInterface sXposed;

    private FlashlightCore() {
    }

    static void setXposed(XposedInterface xposed) {
        sXposed = xposed;
    }

    static void log(String msg) {
        XposedInterface xposed = sXposed;
        if (xposed != null) {
            xposed.log(LOG_INFO, TAG, msg);
        } else {
            System.out.println(TAG + " " + msg);
        }
    }

    static Object call(Object target, String method, Class<?>[] types, Object... args)
            throws Exception {
        Method m = target.getClass().getMethod(method, types);
        return m.invoke(target, args);
    }

    static Object field(Object obj, String name) {
        try {
            for (Class<?> c = obj.getClass(); c != null; c = c.getSuperclass()) {
                try {
                    Field f = c.getDeclaredField(name);
                    f.setAccessible(true);
                    return f.get(obj);
                } catch (NoSuchFieldException ignored) {
                }
            }
            log("field " + name + " not found on " + obj.getClass().getName());
        } catch (Throwable t) {
            log("field " + name + ": " + t);
        }
        return null;
    }

    static void setField(Object obj, String name, Object value) {
        try {
            for (Class<?> c = obj.getClass(); c != null; c = c.getSuperclass()) {
                try {
                    Field f = c.getDeclaredField(name);
                    f.setAccessible(true);
                    f.set(obj, value);
                    return;
                } catch (NoSuchFieldException ignored) {
                }
            }
            log("setField " + name + " not found on " + obj.getClass().getName());
        } catch (Throwable t) {
            log("setField " + name + ": " + t);
        }
    }

    static int intField(Object obj, String name, int fallback) {
        Object v = field(obj, name);
        return v instanceof Integer ? (Integer) v : fallback;
    }

    static boolean boolField(Object obj, String name) {
        return Boolean.TRUE.equals(field(obj, name));
    }

    static int clampLevel(int level) {
        return Math.max(1, Math.min(MAX_LEVEL, level));
    }

    static Object currentContext(ClassLoader cl) {
        Object ctx = sAppContext;
        if (ctx != null) return ctx;
        try {
            Class<?> at = Class.forName("android.app.ActivityThread", false, cl);
            Method m = at.getMethod("currentApplication");
            Object app = m.invoke(null);
            if (app != null) {
                sAppContext = app;
                return app;
            }
        } catch (Throwable t) {
            log("currentApplication: " + t);
        }
        return null;
    }

    static Object contentResolver(Object context) {
        if (context == null) return null;
        try {
            return call(context, "getContentResolver", new Class<?>[0]);
        } catch (Throwable t) {
            log("getContentResolver: " + t);
            return null;
        }
    }

    static float getBrightness(ClassLoader cl, Object cr) {
        try {
            Class<?> settings = Class.forName(SETTINGS_SYSTEM, false, cl);
            Method m = settings.getMethod("getFloat",
                    Class.forName("android.content.ContentResolver"), String.class, float.class);
            return (Float) m.invoke(null, cr, SETTING_BRIGHTNESS,
                    (float) DEFAULT_LEVEL / MAX_LEVEL);
        } catch (Throwable t) {
            log("getBrightness: " + t);
            return (float) DEFAULT_LEVEL / MAX_LEVEL;
        }
    }

    static int getEnabled(ClassLoader cl, Object cr) {
        try {
            Class<?> settings = Class.forName(SETTINGS_SECURE, false, cl);
            Method m = settings.getMethod("getInt",
                    Class.forName("android.content.ContentResolver"), String.class, int.class);
            return (Integer) m.invoke(null, cr, SETTING_ENABLED, 0);
        } catch (Throwable t) {
            log("getEnabled: " + t);
            return 0;
        }
    }

    /** Publish bridge command settings as SystemUI's own UID. */
    static void writeBridge(ClassLoader cl, Object context, boolean on, int level) {
        if (context == null) context = currentContext(cl);
        Object cr = contentResolver(context);
        if (cr == null) {
            log("writeBridge: no content resolver");
            return;
        }
        int lvl = clampLevel(level);
        try {
            Class<?> crClass = Class.forName("android.content.ContentResolver", false, cl);
            Class<?> system = Class.forName(SETTINGS_SYSTEM, false, cl);
            system.getMethod("putFloat", crClass, String.class, float.class)
                    .invoke(null, cr, SETTING_BRIGHTNESS, (float) lvl / MAX_LEVEL);
            Class<?> secure = Class.forName(SETTINGS_SECURE, false, cl);
            secure.getMethod("putInt", crClass, String.class, int.class)
                    .invoke(null, cr, SETTING_ENABLED, on ? 1 : 0);
            log("bridge on=" + on + " level=" + lvl);
        } catch (Throwable t) {
            log("writeBridge: " + t);
        }
    }

    /** Toggle only the enabled flag so the persisted brightness is preserved. */
    static void writeEnabledSetting(ClassLoader cl, Object context, boolean on) {
        if (context == null) context = currentContext(cl);
        Object cr = contentResolver(context);
        if (cr == null) {
            log("writeEnabledSetting: no content resolver");
            return;
        }
        try {
            Class<?> crClass = Class.forName("android.content.ContentResolver", false, cl);
            Class<?> secure = Class.forName(SETTINGS_SECURE, false, cl);
            secure.getMethod("putInt", crClass, String.class, int.class)
                    .invoke(null, cr, SETTING_ENABLED, on ? 1 : 0);
            log("settings enabled=" + (on ? 1 : 0));
        } catch (Throwable t) {
            log("writeEnabledSetting: " + t);
        }
    }

    static void ensureStateLoaded(ClassLoader cl) {
        if (sStateLoaded) return;
        synchronized (sLock) {
            if (sStateLoaded) return;
            Object cr = contentResolver(currentContext(cl));
            if (cr == null) {
                log("ensureStateLoaded: no content resolver");
                return;
            }
            int lvl = clampLevel(Math.round(getBrightness(cl, cr) * MAX_LEVEL));
            boolean on = getEnabled(cl, cr) == 1;
            sLevel = lvl;
            sEnabled = on;
            sStateLoaded = true;
            log("loaded state level=" + lvl + " on=" + on);
        }
    }

    static void setRepoDefaultLevel(int level) {
        Object repo = sRepo;
        if (repo == null) return;
        Object map = field(repo, "defaultEnabledLevelForUser");
        if (!(map instanceof Map)) return;
        int userId = 0;
        try {
            Object id = call(repo, "getCurrentUserId", new Class<?>[0]);
            if (id instanceof Integer) userId = (Integer) id;
        } catch (Throwable t) {
            log("getCurrentUserId: " + t);
        }
        try {
            ((Map) map).put(userId, level);
        } catch (Throwable t) {
            log("defaultEnabledLevelForUser: " + t);
        }
    }
}
