package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.flashlightfix.pd2172f;

import java.lang.reflect.Method;

import io.github.libxposed.api.XposedInterface;

/**
 * system_server side hooks for the screen-off power long press.
 *
 * PhoneWindowManager.toggleTorch() drives the torch through its own
 * CameraManager, bypassing SystemUI. Sync mTorchEnabled from the shared
 * settings before the original method computes the next state, and handle
 * the resulting CameraManager.setTorchMode() call by updating the same
 * settings instead of touching the vendor camera HAL.
 */
final class FlashlightSystemHooks {
    private static final String PHONE_WINDOW_MANAGER =
            "com.android.server.policy.PhoneWindowManager";

    private static volatile boolean sHooked;
    private static volatile boolean sActive;
    private static volatile Object sSystemContext;

    private FlashlightSystemHooks() {
    }

    static void install(XposedInterface xposed, ClassLoader cl) {
        if (sHooked) return;
        try {
            Class<?> pwm = Class.forName(PHONE_WINDOW_MANAGER, false, cl);
            Class<?> cm = Class.forName(FlashlightCore.CAMERA_MANAGER, false, cl);
            xposed.hook(pwm.getDeclaredMethod("toggleTorch"))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object policy = chain.getThisObject();
                        Object ctx = FlashlightCore.field(policy, "mContext");
                        if (ctx != null) sSystemContext = ctx;
                        Object cr = FlashlightCore.contentResolver(ctx);
                        if (cr != null) {
                            boolean on = FlashlightCore.getEnabled(cl, cr) == 1;
                            FlashlightCore.setField(policy, "mTorchEnabled", on);
                            FlashlightCore.log("toggleTorch pre-sync enabled=" + on
                                    + " timeout="
                                    + FlashlightCore.intField(policy, "mTorchTimeout", 0));
                        }
                        Object result = chain.proceed();
                        FlashlightCore.log("toggleTorch done mTorchEnabled="
                                + FlashlightCore.boolField(policy, "mTorchEnabled"));
                        return result;
                    });
            xposed.hook(cm.getDeclaredMethod("setTorchMode", String.class, boolean.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (!sActive || !calledFromPhoneWindowManager()) {
                            return chain.proceed();
                        }
                        String camId = (String) chain.getArg(0);
                        boolean enabled = Boolean.TRUE.equals(chain.getArg(1));
                        Object ctx = resolveContext(cl);
                        FlashlightCore.writeEnabledSetting(cl, ctx, enabled);
                        FlashlightCore.log("setTorchMode cam=" + camId
                                + " on=" + enabled + " -> settings");
                        return null;
                    });
            sActive = true;
            sHooked = true;
            FlashlightCore.log("system_server hooks installed");
        } catch (Throwable t) {
            FlashlightCore.log("installSystemHooks: " + t);
        }
    }

    private static boolean calledFromPhoneWindowManager() {
        for (StackTraceElement e : Thread.currentThread().getStackTrace()) {
            if (PHONE_WINDOW_MANAGER.equals(e.getClassName())) return true;
        }
        return false;
    }

    private static Object resolveContext(ClassLoader cl) {
        Object ctx = sSystemContext;
        if (ctx != null) return ctx;
        try {
            Class<?> at = Class.forName("android.app.ActivityThread", false, cl);
            Object thread = at.getMethod("currentActivityThread").invoke(null);
            if (thread != null) {
                Method m = at.getDeclaredMethod("getSystemContext");
                m.setAccessible(true);
                Object systemContext = m.invoke(thread);
                if (systemContext != null) {
                    sSystemContext = systemContext;
                    return systemContext;
                }
            }
        } catch (Throwable t) {
            FlashlightCore.log("system context: " + t);
        }
        return null;
    }
}
