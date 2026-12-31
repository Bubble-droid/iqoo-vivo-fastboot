package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.dozefix.pd2172f;

import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;

import io.github.libxposed.api.XposedInterface;

/**
 * Keeps non-authentication keyguard UI hidden while DozeMachine is in
 * {@code DOZE_PULSING_AUTH_UI}.
 *
 * <p>On crDroid 17, natural screen-off runs a {@code ClockSizeTransition}
 * (small to large clock). That transition writes the clock alpha from an
 * {@code OnPreDrawListener} every frame and sets it to 1 on animation end. If a
 * motion pulse starts before the transition finishes,
 * {@code KeyguardRootViewBinder}'s one-shot {@code nonAuthUIAlpha = 0} update is
 * overwritten and the clock stays visible together with the fingerprint icon
 * for the whole pulse.
 *
 * <p>This helper captures the {@code KeyguardRootView} from
 * {@code KeyguardRootViewBinder.bind()} and registers an
 * {@code OnDrawListener} while the auth-UI pulse is active. {@code onDraw} runs
 * after all pre-draw callbacks and before the view tree is drawn, so forcing
 * the non-auth child views to alpha 0 there wins against the clock transition
 * animation. On leaving the pulse state the listener is removed and the
 * non-auth children are restored to alpha 1.
 */
final class PulseUiHider {
    private static final String TAG = "DozeFix";
    private static final int LOG_INFO = 4;
    private static final int LOG_WARN = 5;

    private static final String SYSTEMUI_PACKAGE = "com.android.systemui";

    private static final Object LOCK = new Object();

    private static Object sRootView;
    private static Object sObserver;
    private static Object sListener;
    private static Method sGetViewTreeObserver;
    private static Method sGetChildCount;
    private static Method sGetChildAt;
    private static Method sGetId;
    private static Method sGetAlpha;
    private static Method sSetAlpha;
    private static Method sAddOnDraw;
    private static Method sRemoveOnDraw;
    private static int sDeviceEntryId;
    private static int sIndicationId;
    private static boolean sActive;
    private static boolean sListenerAttached;
    private static boolean sForced;
    private static boolean sErrorLogged;

    private PulseUiHider() {
    }

    static void install(final DozeFix owner, final ClassLoader loader) {
        try {
            Class<?> cls = Class.forName(
                    "com.android.systemui.keyguard.ui.binder.KeyguardRootViewBinder",
                    false, loader);
            Method bind = null;
            for (Method m : cls.getDeclaredMethods()) {
                Class<?>[] p = m.getParameterTypes();
                if ("bind".equals(m.getName()) && p.length > 0
                        && "android.view.ViewGroup".equals(p[0].getName())) {
                    bind = m;
                    break;
                }
            }
            if (bind == null) {
                owner.log(LOG_WARN, TAG,
                        "KeyguardRootViewBinder.bind not found; pulse UI hide disabled");
                return;
            }
            owner.hook(bind)
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object root = chain.getArg(0);
                        try {
                            onRootViewBound(owner, loader, root);
                        } catch (Throwable t) {
                            logOnce(owner, "capture KeyguardRootView failed: " + describe(t));
                        }
                        return chain.proceed();
                    });
            owner.log(LOG_INFO, TAG, "hooked KeyguardRootViewBinder.bind");
        } catch (Throwable t) {
            owner.log(LOG_WARN, TAG,
                    "KeyguardRootViewBinder bind hook failed: " + describe(t));
        }
    }

    static void setActive(DozeFix owner, boolean active) {
        synchronized (LOCK) {
            if (sActive == active) {
                return;
            }
            sActive = active;
            if (active) {
                startLocked(owner);
            } else {
                stopLocked(owner);
            }
        }
    }

    private static void onRootViewBound(DozeFix owner, ClassLoader loader, Object root) {
        if (root == null) {
            return;
        }
        synchronized (LOCK) {
            if (root == sRootView) {
                return;
            }
            stopLocked(owner);
            sRootView = null;
            sObserver = null;
            sListener = null;
            sGetViewTreeObserver = null;
            sGetChildCount = null;
            sGetChildAt = null;
            sGetId = null;
            sGetAlpha = null;
            sSetAlpha = null;
            sAddOnDraw = null;
            sRemoveOnDraw = null;
            sDeviceEntryId = 0;
            sIndicationId = 0;
            sForced = false;
            sErrorLogged = false;
            try {
                Class<?> viewClass = Class.forName("android.view.View", false, loader);
                sGetChildCount = root.getClass().getMethod("getChildCount");
                sGetChildAt = root.getClass().getMethod("getChildAt", int.class);
                sGetId = viewClass.getMethod("getId");
                sGetAlpha = viewClass.getMethod("getAlpha");
                sSetAlpha = viewClass.getMethod("setAlpha", float.class);
                sGetViewTreeObserver = viewClass.getMethod("getViewTreeObserver");

                Object resources = root.getClass().getMethod("getResources").invoke(root);
                Method getIdentifier = resources.getClass().getMethod(
                        "getIdentifier", String.class, String.class, String.class);
                sDeviceEntryId = ((Integer) getIdentifier.invoke(resources,
                        "device_entry_icon_view", "id", SYSTEMUI_PACKAGE)).intValue();
                sIndicationId = ((Integer) getIdentifier.invoke(resources,
                        "keyguard_indication_area", "id", SYSTEMUI_PACKAGE)).intValue();

                Class<?> observerClass = Class.forName(
                        "android.view.ViewTreeObserver", false, loader);
                Class<?> onDrawClass = Class.forName(
                        "android.view.ViewTreeObserver$OnDrawListener", false, loader);
                sAddOnDraw = observerClass.getMethod("addOnDrawListener", onDrawClass);
                sRemoveOnDraw = observerClass.getMethod("removeOnDrawListener", onDrawClass);
                sListener = newDrawListener(owner, onDrawClass);
                sRootView = root;
                owner.log(LOG_INFO, TAG, "captured KeyguardRootView; authIds="
                        + sDeviceEntryId + "," + sIndicationId);
                if (sActive) {
                    startLocked(owner);
                }
            } catch (Throwable t) {
                sRootView = null;
                sObserver = null;
                sListener = null;
                logOnce(owner, "init KeyguardRootView failed: " + describe(t));
            }
        }
    }

    private static Object newDrawListener(final DozeFix owner, Class<?> onDrawClass) {
        final Object[] self = new Object[1];
        InvocationHandler handler = new InvocationHandler() {
            @Override
            public Object invoke(Object proxy, Method method, Object[] args) {
                if (method.getDeclaringClass() == Object.class) {
                    String name = method.getName();
                    if ("equals".equals(name)) {
                        return args != null && args.length == 1 && self[0] == args[0];
                    }
                    if ("hashCode".equals(name)) {
                        return Integer.valueOf(System.identityHashCode(self[0]));
                    }
                    if ("toString".equals(name)) {
                        return "PulseUiHiderOnDrawListener";
                    }
                    return null;
                }
                if ("onDraw".equals(method.getName())) {
                    synchronized (LOCK) {
                        if (sActive && sRootView != null) {
                            applyNonAuthAlpha(owner, 0f);
                        }
                    }
                    return null;
                }
                return null;
            }
        };
        Object proxy = Proxy.newProxyInstance(
                onDrawClass.getClassLoader(), new Class<?>[]{onDrawClass}, handler);
        self[0] = proxy;
        return proxy;
    }

    private static void startLocked(DozeFix owner) {
        if (sRootView == null || sListener == null || sGetViewTreeObserver == null
                || sAddOnDraw == null) {
            return;
        }
        if (sListenerAttached) {
            return;
        }
        try {
            // KeyguardRootViewBinder.bind runs before the root view is attached. The
            // floating ViewTreeObserver captured then is merged into the attached one
            // later, so resolve the live observer when the pulse actually starts.
            sObserver = sGetViewTreeObserver.invoke(sRootView);
            sAddOnDraw.invoke(sObserver, sListener);
            sListenerAttached = true;
            applyNonAuthAlpha(owner, 0f);
            owner.log(LOG_INFO, TAG, "pulse UI hide active");
        } catch (Throwable t) {
            sListenerAttached = false;
            sObserver = null;
            logOnce(owner, "addOnDrawListener failed: " + describe(t));
        }
    }

    private static void stopLocked(DozeFix owner) {
        if (sListenerAttached) {
            try {
                if (sObserver != null && sListener != null && sRemoveOnDraw != null) {
                    sRemoveOnDraw.invoke(sObserver, sListener);
                }
            } catch (Throwable ignored) {
                // observer gone; nothing to remove
            }
            sObserver = null;
            sListenerAttached = false;
            owner.log(LOG_INFO, TAG, "pulse UI hide stopped");
        }
        if (sForced) {
            applyNonAuthAlpha(owner, 1f);
            sForced = false;
        }
    }

    private static void applyNonAuthAlpha(DozeFix owner, float alpha) {
        if (sRootView == null || sGetChildCount == null || sGetChildAt == null
                || sGetId == null || sGetAlpha == null || sSetAlpha == null) {
            return;
        }
        try {
            int count = ((Integer) sGetChildCount.invoke(sRootView)).intValue();
            Float target = Float.valueOf(alpha);
            for (int i = 0; i < count; i++) {
                Object child = sGetChildAt.invoke(sRootView, Integer.valueOf(i));
                if (child == null) {
                    continue;
                }
                int id = ((Integer) sGetId.invoke(child)).intValue();
                if (id == sDeviceEntryId || id == sIndicationId) {
                    continue;
                }
                float current = ((Float) sGetAlpha.invoke(child)).floatValue();
                if (current != alpha) {
                    sSetAlpha.invoke(child, target);
                    if (alpha == 0f) {
                        sForced = true;
                    }
                }
            }
        } catch (Throwable t) {
            logOnce(owner, "apply non-auth UI alpha failed: " + describe(t));
        }
    }

    private static void logOnce(DozeFix owner, String message) {
        if (sErrorLogged) {
            return;
        }
        sErrorLogged = true;
        owner.log(LOG_WARN, TAG, message);
    }

    private static String describe(Throwable t) {
        Throwable cause = t.getCause();
        return cause == null ? t.toString() : cause.toString();
    }
}
