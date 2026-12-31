package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.dozefix.pd2172f;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.WeakHashMap;
import java.util.function.Consumer;

import io.github.libxposed.api.XposedInterface;
import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * PD2172F GSI doze / screen-off fingerprint / AOD behavior fix.
 *
 * <p>The device's SystemUI build predates crDroid's AOD inactivity detection:
 * with AOD enabled it stays in DOZE_AOD forever, and with AOD disabled no
 * motion/raise gesture shows the screen-off fingerprint icon at all. This
 * module lives in com.android.systemui and drives the existing DozeMachine:
 *
 * <ul>
 *   <li>listens to the vivo raiseup sensor and the QTI significant-motion
 *       sensor while a doze session is active;
 *   <li>with AOD disabled, requests PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI
 *       through DozeTriggers.requestPulse(13, false, null), so the framework's
 *       proximity check gates pocketed devices and the auth UI auto-dismisses
 *       after the normal pulse duration;
 *   <li>with AOD enabled, lets DOZE_AOD show only after a motion trigger and
 *       requests DOZE_AOD_PAUSED after a short silence timeout; automatic
 *       entries into DOZE_AOD are paused immediately, and automatic unpause by
 *       the proximity sensor going far is blocked until the next motion;
 *   <li>forces the SystemUI doze screen brightness to a fixed level so the
 *       screen-off fingerprint icon and AOD stay clearly visible without being
 *       overly bright.
 * </ul>
 *
 * <p>All Android classes are accessed by reflection because the module is
 * compiled offline without android.jar. Only the libxposed API is referenced
 * at compile time.
 */
public class DozeFix extends XposedModule {
    private static final String TAG = "DozeFix";

    // android.util.Log priorities, as ints (no android.jar at build time).
    private static final int LOG_INFO = 4;
    private static final int LOG_WARN = 5;
    private static final int LOG_ERROR = 6;

    private static final String SYSTEMUI_PACKAGE = "com.android.systemui";

    /** DozeLog.PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI */
    private static final int PULSE_REASON_AUTH_UI = 13;

    /** How long AOD stays visible after the last motion event. */
    private static final long AOD_TIMEOUT_MS = 8000L;

    /** Minimum gap between accepted motion events (sensor debounce). */
    private static final long MOTION_DEBOUNCE_MS = 500L;

    /** Single retry delay when a pulse request is temporarily busy. */
    private static final long AUTH_RETRY_DELAY_MS = 250L;

    /** SensorManager.SENSOR_DELAY_NORMAL */
    private static final int SENSOR_DELAY_NORMAL = 3;

    /** Doze screen brightness used for the screen-off fingerprint icon and AOD. */
    private static final float DOZE_BRIGHTNESS = 0.6f;

    /** Re-arm delay for the one-shot significant motion trigger sensor. */
    private static final long SENSOR_REARM_DELAY_MS = 100L;

    private static boolean sHooked;
    private static AndroidBridge sBridge;
    private static StateSet sStates;
    private static Method sRequestStateMethod;
    private static Method sGetStateMethod;

    private static final Map<Object, Controller> BY_TRIGGERS =
            Collections.synchronizedMap(new WeakHashMap<Object, Controller>());
    private static final Map<Object, Controller> BY_MACHINE =
            Collections.synchronizedMap(new WeakHashMap<Object, Controller>());

    @Override
    public void onPackageReady(XposedModuleInterface.PackageReadyParam param) {
        try {
            String packageName = param.getPackageName();
            if (!SYSTEMUI_PACKAGE.equals(packageName)) {
                return;
            }
            synchronized (DozeFix.class) {
                if (sHooked) {
                    return;
                }
                ClassLoader loader = param.getClassLoader();
                Class<?> triggersClass;
                try {
                    triggersClass = Class.forName(
                            "com.android.systemui.doze.DozeTriggers", false, loader);
                } catch (Throwable t) {
                    log(LOG_WARN, TAG, "DozeTriggers not present, not hooking: " + t);
                    return;
                }
                Class<?> machineClass = Class.forName(
                        "com.android.systemui.doze.DozeMachine", false, loader);
                StateSet states = StateSet.load(loader);
                Method transitionTo = triggersClass.getMethod(
                        "transitionTo", states.stateClass, states.stateClass);
                Method destroy = triggersClass.getMethod("destroy");
                Method requestState = machineClass.getMethod(
                        "requestState", states.stateClass);
                Method getState = machineClass.getMethod("getState");
                AndroidBridge bridge = AndroidBridge.create(this, loader);

                sStates = states;
                sBridge = bridge;
                sRequestStateMethod = requestState;
                sGetStateMethod = getState;

                boolean brightnessHooked = hookDozeBrightness(loader);
                hook(transitionTo, chain -> {
                    Object result = chain.proceed();
                    try {
                        onTransition(chain.getThisObject(), chain.getArg(0), chain.getArg(1));
                    } catch (Throwable t) {
                        log(LOG_ERROR, TAG, "transition hook failed: " + describe(t));
                    }
                    return result;
                });
                hook(destroy, chain -> {
                    Object result = chain.proceed();
                    try {
                        onDestroy(chain.getThisObject());
                    } catch (Throwable t) {
                        log(LOG_ERROR, TAG, "destroy hook failed: " + describe(t));
                    }
                    return result;
                });
                hook(requestState, chain -> {
                    Object machine = chain.getThisObject();
                    Object requested = chain.getArg(0);
                    try {
                        if (requested == sStates.DOZE_AOD) {
                            Controller controller = controllerForMachine(machine);
                            if (controller == null) {
                                log(LOG_WARN, TAG, "requestState(DOZE_AOD) without controller");
                            } else {
                                Object current = controller.state();
                                if (current == null) {
                                    current = controller.readStateField();
                                }
                                log(LOG_INFO, TAG, "requestState(DOZE_AOD) current="
                                        + sStates.name(current) + " allowMotion="
                                        + controller.allowMotionAod);
                                if (!controller.allowMotionAod
                                        && (current == sStates.DOZE_AOD_PAUSED
                                        || current == sStates.DOZE_AOD_PAUSING)) {
                                    log(LOG_INFO, TAG, "blocked automatic DOZE_AOD from "
                                            + sStates.name(current));
                                    return null;
                                }
                            }
                        }
                    } catch (Throwable t) {
                        log(LOG_WARN, TAG, "requestState hook failed: " + describe(t));
                    }
                    return chain.proceed();
                });
                Method machineTransition = null;
                try {
                    machineTransition = machineClass.getDeclaredMethod(
                            "transitionTo", states.stateClass, int.class);
                    try {
                        machineTransition.setAccessible(true);
                    } catch (Throwable ignored) {
                        // public on some builds; invoke will decide
                    }
                } catch (Throwable t) {
                    log(LOG_WARN, TAG, "DozeMachine.transitionTo(State,int) not found: "
                            + describe(t));
                }
                if (machineTransition != null) {
                    hook(machineTransition, chain -> {
                        Object machine = chain.getThisObject();
                        Object requested = chain.getArg(0);
                        try {
                            if (requested == sStates.DOZE_AOD) {
                                Controller controller = controllerForMachine(machine);
                                if (controller != null) {
                                    Object current = controller.readStateField();
                                    if (current == null) {
                                        log(LOG_WARN, TAG,
                                                "DOZE_AOD transition with unknown current state");
                                    } else if (current == sStates.DOZE_AOD_PAUSED
                                            || current == sStates.DOZE_AOD_PAUSING) {
                                        if (!controller.allowMotionAod) {
                                            log(LOG_INFO, TAG,
                                                    "blocked automatic DOZE_AOD transition from "
                                                    + sStates.name(current));
                                            return null;
                                        }
                                        log(LOG_INFO, TAG,
                                                "allowed motion DOZE_AOD transition from "
                                                + sStates.name(current));
                                    }
                                }
                            }
                        } catch (Throwable t) {
                            log(LOG_WARN, TAG, "transitionTo hook failed: " + describe(t));
                        }
                        return chain.proceed();
                    });
                }
                PulseUiHider.install(this, loader);
                sHooked = true;
                log(LOG_INFO, TAG, "hooked DozeTriggers.transitionTo/destroy, "
                        + "DozeMachine.requestState/transitionTo, dozeBrightnessHook="
                        + brightnessHooked);
            }
        } catch (Throwable t) {
            log(LOG_ERROR, TAG, "install failed: " + describe(t));
        }
    }

    private void hook(Method method, XposedInterface.Hooker hooker) {
        if (method == null) {
            return;
        }
        hook(method).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                .intercept(hooker);
    }

    /**
     * Forces {@code DozeScreenBrightness.clampToDimBrightnessForScreenOff()} to
     * return the fixed doze brightness configured by {@link #DOZE_BRIGHTNESS}.
     *
     * <p>DozeScreenBrightness first caps the configured doze brightness at the
     * user's current brightness setting in resetBrightnessToDefault(), then
     * calls this method for the AOD/screen-off dim clamp; the light-sensor path
     * also funnels through it. Overriding the final value bypasses both the
     * user-brightness ceiling and the dim clamp without changing the shared
     * display dim resources used by normal screen dimming. DozeFix still
     * controls when the doze panel is lit and turns it off on timeout.
     */
    private boolean hookDozeBrightness(ClassLoader loader) {
        try {
            Class<?> cls = Class.forName(
                    "com.android.systemui.doze.DozeScreenBrightness", false, loader);
            Method clamp = cls.getMethod(
                    "clampToDimBrightnessForScreenOff", float.class);
            hook(clamp, chain -> Float.valueOf(DOZE_BRIGHTNESS));
            return true;
        } catch (Throwable t) {
            log(LOG_WARN, TAG, "DozeScreenBrightness brightness hook failed: "
                    + describe(t));
            return false;
        }
    }

    private void onTransition(Object triggers, Object oldState, Object newState) {
        if (sStates == null || sBridge == null) {
            return;
        }
        Controller controller;
        synchronized (BY_TRIGGERS) {
            controller = BY_TRIGGERS.get(triggers);
            if (controller == null) {
                controller = new Controller(this, sBridge, sStates, triggers);
                if (!controller.bind()) {
                    return;
                }
                BY_TRIGGERS.put(triggers, controller);
                synchronized (BY_MACHINE) {
                    BY_MACHINE.put(controller.machine, controller);
                }
                log(LOG_INFO, TAG, "bound DozeTriggers instance; stateField="
                        + (controller.stateField != null) + " current="
                        + sStates.name(controller.readStateField()));
            }
        }
        controller.handleTransition(oldState, newState);
    }

    private void onDestroy(Object triggers) {
        Controller controller;
        synchronized (BY_TRIGGERS) {
            controller = BY_TRIGGERS.remove(triggers);
        }
        if (controller != null) {
            synchronized (BY_MACHINE) {
                if (BY_MACHINE.get(controller.machine) == controller) {
                    BY_MACHINE.remove(controller.machine);
                }
            }
            controller.destroy();
            log(LOG_INFO, TAG, "DozeTriggers destroyed; cleanup done");
        }
    }

    private static Controller controllerForMachine(Object machine) {
        synchronized (BY_MACHINE) {
            return BY_MACHINE.get(machine);
        }
    }

    private static String describe(Throwable t) {
        if (t instanceof InvocationTargetException && t.getCause() != null) {
            return t.getCause().toString();
        }
        return t.toString();
    }

    private static Field findField(Class<?> cls, String name) {
        for (Class<?> c = cls; c != null; c = c.getSuperclass()) {
            try {
                Field f = c.getDeclaredField(name);
                try {
                    f.setAccessible(true);
                } catch (Throwable ignored) {
                    // public field or restricted access; get() will decide
                }
                return f;
            } catch (NoSuchFieldException ignored) {
                // continue up the hierarchy
            }
        }
        return null;
    }

    private static Object readField(Object target, String name) {
        if (target == null) {
            return null;
        }
        Field f = findField(target.getClass(), name);
        if (f == null) {
            return null;
        }
        try {
            return f.get(target);
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static Object readField(Field f, Object target) {
        if (f == null || target == null) {
            return null;
        }
        try {
            return f.get(target);
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static Method findMethod(Class<?> cls, String name, int paramCount) {
        for (Method m : cls.getDeclaredMethods()) {
            if (m.getName().equals(name) && m.getParameterTypes().length == paramCount) {
                try {
                    m.setAccessible(true);
                } catch (Throwable ignored) {
                    // public method; invoke will decide
                }
                return m;
            }
        }
        return null;
    }

    private static Method findRequestPulseMethod(Class<?> cls) {
        for (Method m : cls.getDeclaredMethods()) {
            if (!m.getName().equals("requestPulse")) {
                continue;
            }
            Class<?>[] p = m.getParameterTypes();
            if (p.length == 3 && p[0] == int.class && p[1] == boolean.class) {
                try {
                    m.setAccessible(true);
                } catch (Throwable ignored) {
                    // invoke will report if inaccessible
                }
                return m;
            }
        }
        return null;
    }

    private static Method findProximityMethod(Class<?> cls) {
        for (Method m : cls.getDeclaredMethods()) {
            if (!m.getName().equals("proximityCheckThenCall")) {
                continue;
            }
            Class<?>[] p = m.getParameterTypes();
            if (p.length == 3
                    && "java.util.function.Consumer".equals(p[0].getName())
                    && p[1] == boolean.class
                    && p[2] == int.class) {
                try {
                    m.setAccessible(true);
                } catch (Throwable ignored) {
                    // invoke will report if inaccessible
                }
                return m;
            }
        }
        return null;
    }

    private static Method findAlwaysOnEnabledMethod(Object config) {
        if (config == null) {
            return null;
        }
        try {
            return config.getClass().getMethod("alwaysOnEnabled", int.class);
        } catch (Throwable ignored) {
            return null;
        }
    }

    /** Cached DozeMachine.State enum constants for this SystemUI build. */
    private static final class StateSet {
        final Class<?> stateClass;
        final Object UNINITIALIZED;
        final Object INITIALIZED;
        final Object DOZE;
        final Object DOZE_REQUEST_PULSE;
        final Object DOZE_AOD;
        final Object DOZE_AOD_PAUSED;
        final Object DOZE_AOD_PAUSING;
        final Object DOZE_AOD_DOCKED;
        final Object DOZE_AOD_MINMODE;
        final Object DOZE_PULSING;
        final Object DOZE_PULSING_BRIGHT;
        final Object DOZE_PULSING_WITHOUT_UI;
        final Object DOZE_PULSING_AUTH_UI;
        final Object DOZE_PULSE_DONE;
        final Object DOZE_SUSPEND_TRIGGERS;
        final Object FINISH;

        private StateSet(Class<?> stateClass, Map<String, Object> byName) {
            this.stateClass = stateClass;
            UNINITIALIZED = byName.get("UNINITIALIZED");
            INITIALIZED = byName.get("INITIALIZED");
            DOZE = byName.get("DOZE");
            DOZE_REQUEST_PULSE = byName.get("DOZE_REQUEST_PULSE");
            DOZE_AOD = byName.get("DOZE_AOD");
            DOZE_AOD_PAUSED = byName.get("DOZE_AOD_PAUSED");
            DOZE_AOD_PAUSING = byName.get("DOZE_AOD_PAUSING");
            DOZE_AOD_DOCKED = byName.get("DOZE_AOD_DOCKED");
            DOZE_AOD_MINMODE = byName.get("DOZE_AOD_MINMODE");
            DOZE_PULSING = byName.get("DOZE_PULSING");
            DOZE_PULSING_BRIGHT = byName.get("DOZE_PULSING_BRIGHT");
            DOZE_PULSING_WITHOUT_UI = byName.get("DOZE_PULSING_WITHOUT_UI");
            DOZE_PULSING_AUTH_UI = byName.get("DOZE_PULSING_AUTH_UI");
            DOZE_PULSE_DONE = byName.get("DOZE_PULSE_DONE");
            DOZE_SUSPEND_TRIGGERS = byName.get("DOZE_SUSPEND_TRIGGERS");
            FINISH = byName.get("FINISH");
        }

        static StateSet load(ClassLoader loader) throws Throwable {
            Class<?> stateClass = Class.forName(
                    "com.android.systemui.doze.DozeMachine$State", false, loader);
            Object[] constants = stateClass.getEnumConstants();
            if (constants == null) {
                throw new IllegalStateException("DozeMachine.State is not an enum");
            }
            Map<String, Object> byName = new java.util.HashMap<>();
            for (Object constant : constants) {
                if (constant instanceof Enum) {
                    byName.put(((Enum<?>) constant).name(), constant);
                }
            }
            StateSet states = new StateSet(stateClass, byName);
            if (states.DOZE == null || states.DOZE_AOD == null
                    || states.DOZE_AOD_PAUSED == null
                    || states.DOZE_AOD_PAUSING == null
                    || states.DOZE_PULSING == null
                    || states.DOZE_PULSING_AUTH_UI == null
                    || states.INITIALIZED == null
                    || states.UNINITIALIZED == null
                    || states.FINISH == null) {
                throw new IllegalStateException("DozeMachine.State constants missing");
            }
            return states;
        }

        String name(Object state) {
            if (state == null) {
                return "null";
            }
            if (state instanceof Enum) {
                return ((Enum<?>) state).name();
            }
            return String.valueOf(state);
        }

        boolean isPulsing(Object state) {
            return state == DOZE_PULSING
                    || state == DOZE_PULSING_BRIGHT
                    || state == DOZE_PULSING_WITHOUT_UI
                    || state == DOZE_PULSING_AUTH_UI
                    || state == DOZE_REQUEST_PULSE
                    || state == DOZE_PULSE_DONE;
        }

        boolean stopsTriggers(Object state) {
            return state == FINISH
                    || state == UNINITIALIZED
                    || state == DOZE_SUSPEND_TRIGGERS;
        }
    }

    /** Reflection wrapper for the main-thread Handler and framework lookups. */
    private static final class AndroidBridge {
        final DozeFix owner;
        final ClassLoader loader;
        final Object mainLooper;
        final Object handler;
        final Method postMethod;
        final Method postDelayedMethod;
        final Method removeCallbacksMethod;
        final Method myLooperMethod;

        private AndroidBridge(DozeFix owner, ClassLoader loader, Object mainLooper,
                Object handler, Method postMethod, Method postDelayedMethod,
                Method removeCallbacksMethod, Method myLooperMethod) {
            this.owner = owner;
            this.loader = loader;
            this.mainLooper = mainLooper;
            this.handler = handler;
            this.postMethod = postMethod;
            this.postDelayedMethod = postDelayedMethod;
            this.removeCallbacksMethod = removeCallbacksMethod;
            this.myLooperMethod = myLooperMethod;
        }

        static AndroidBridge create(DozeFix owner, ClassLoader loader) throws Throwable {
            Class<?> looperClass = Class.forName("android.os.Looper", false, loader);
            Object mainLooper = looperClass.getMethod("getMainLooper").invoke(null);
            Method myLooper = looperClass.getMethod("myLooper");
            Class<?> handlerClass = Class.forName("android.os.Handler", false, loader);
            Constructor<?> ctor = handlerClass.getConstructor(looperClass);
            Object handler = ctor.newInstance(mainLooper);
            Method post = handlerClass.getMethod("post", Runnable.class);
            Method postDelayed = handlerClass.getMethod(
                    "postDelayed", Runnable.class, long.class);
            Method removeCallbacks = handlerClass.getMethod("removeCallbacks", Runnable.class);
            return new AndroidBridge(owner, loader, mainLooper, handler,
                    post, postDelayed, removeCallbacks, myLooper);
        }

        boolean isMainThread() {
            try {
                return myLooperMethod.invoke(null) == mainLooper;
            } catch (Throwable ignored) {
                return false;
            }
        }

        void runOnMain(Runnable runnable) {
            if (isMainThread()) {
                runnable.run();
                return;
            }
            try {
                postMethod.invoke(handler, runnable);
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "post to main failed: " + describe(t));
            }
        }

        void postDelayed(Runnable runnable, long delayMs) {
            try {
                postDelayedMethod.invoke(handler, runnable, Long.valueOf(delayMs));
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "postDelayed failed: " + describe(t));
            }
        }

        void removeCallbacks(Runnable runnable) {
            try {
                removeCallbacksMethod.invoke(handler, runnable);
            } catch (Throwable ignored) {
                // handler gone; nothing to cancel
            }
        }
    }

    /** Per-DozeTriggers state and actions. All callbacks run on the main thread. */
    private static final class Controller {
        final DozeFix owner;
        final AndroidBridge bridge;
        final StateSet states;
        final Object triggers;

        Object machine;
        Object context;
        Object config;
        Object dozeHost;
        Object userTracker;

        Method requestPulseMethod;
        Method proximityMethod;
        Method alwaysOnEnabledMethod;
        Field stateField;
        Field allowPulseField;
        Field pulsePendingField;

        Object powerManager;

        boolean destroyed;
        boolean active;
        boolean sensorsRegistered;
        SensorSession sensorSession;

        boolean allowMotionAod;
        Runnable aodTimeoutRunnable;
        Runnable authRetryRunnable;

        boolean hasLastMotion;
        long lastMotionMs;

        boolean bindFailedLogged;
        boolean alwaysOnErrorLogged;
        boolean interactiveErrorLogged;

        Controller(DozeFix owner, AndroidBridge bridge, StateSet states, Object triggers) {
            this.owner = owner;
            this.bridge = bridge;
            this.states = states;
            this.triggers = triggers;
        }

        boolean bind() {
            try {
                machine = readField(triggers, "mMachine");
                context = readField(triggers, "mContext");
                if (machine == null || context == null) {
                    if (!bindFailedLogged) {
                        bindFailedLogged = true;
                        owner.log(LOG_WARN, TAG, "cannot bind DozeTriggers fields (mMachine="
                                + machine + ", mContext=" + context + ")");
                    }
                    return false;
                }
                config = readField(triggers, "mConfig");
                dozeHost = readField(triggers, "mDozeHost");
                userTracker = readField(machine, "mUserTracker");
                if (userTracker == null) {
                    userTracker = readField(triggers, "mUserTracker");
                }
                requestPulseMethod = findRequestPulseMethod(triggers.getClass());
                proximityMethod = findProximityMethod(triggers.getClass());
                alwaysOnEnabledMethod = findAlwaysOnEnabledMethod(config);
                stateField = findField(machine.getClass(), "mState");
                allowPulseField = findField(triggers.getClass(), "mAllowPulseTriggers");
                pulsePendingField = dozeHost == null ? null
                        : findField(dozeHost.getClass(), "mPulsePending");
                if (requestPulseMethod == null) {
                    owner.log(LOG_WARN, TAG, "DozeTriggers.requestPulse not found");
                }
                if (proximityMethod == null) {
                    owner.log(LOG_WARN, TAG, "DozeTriggers.proximityCheckThenCall not found");
                }
                if (stateField == null) {
                    owner.log(LOG_WARN, TAG, "DozeMachine.mState field not found");
                }
                return true;
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "bind failed: " + describe(t));
                return false;
            }
        }

        Object readStateField() {
            return readField(stateField, machine);
        }

        /** Returns the current state, or null while DozeMachine is transitioning. */
        Object state() {
            try {
                if (sGetStateMethod != null) {
                    return sGetStateMethod.invoke(machine);
                }
            } catch (Throwable t) {
                owner.log(LOG_WARN, TAG, "getState failed: " + describe(t));
            }
            return readStateField();
        }

        void handleTransition(Object oldState, Object newState) {
            if (destroyed || newState == null) {
                return;
            }
            PulseUiHider.setActive(owner, newState == states.DOZE_PULSING_AUTH_UI);
            if (states.stopsTriggers(newState)) {
                active = false;
                cancelAodTimer();
                cancelAuthRetry();
                allowMotionAod = false;
                setSensorsWanted(false);
            } else {
                active = true;
                setSensorsWanted(true);
            }

            if (newState != states.DOZE_AOD) {
                setAodProxListening(false);
            }

            if (newState == states.INITIALIZED) {
                cancelAodTimer();
                cancelAuthRetry();
                allowMotionAod = false;
                owner.log(LOG_INFO, TAG, "state INITIALIZED");
            } else if (newState == states.DOZE_AOD) {
                boolean fromMotion = allowMotionAod;
                allowMotionAod = false;
                cancelAuthRetry();
                if (fromMotion) {
                    owner.log(LOG_INFO, TAG, "AOD shown by motion; timeout="
                            + AOD_TIMEOUT_MS + "ms");
                    scheduleAodTimer(AOD_TIMEOUT_MS);
                    setAodProxListening(true);
                } else {
                    owner.log(LOG_INFO, TAG, "AOD entered without motion; pausing");
                    cancelAodTimer();
                    requestState(states.DOZE_AOD_PAUSED);
                }
            } else if (newState == states.DOZE_AOD_PAUSED
                    || newState == states.DOZE_AOD_PAUSING) {
                cancelAodTimer();
                cancelAuthRetry();
                allowMotionAod = false;
                owner.log(LOG_INFO, TAG, "state " + states.name(newState));
            } else if (newState == states.DOZE) {
                cancelAodTimer();
                cancelAuthRetry();
                allowMotionAod = false;
                owner.log(LOG_INFO, TAG, "state DOZE");
            } else {
                if (!states.isPulsing(newState)) {
                    cancelAodTimer();
                    cancelAuthRetry();
                    allowMotionAod = false;
                } else {
                    cancelAodTimer();
                    cancelAuthRetry();
                    allowMotionAod = false;
                }
                owner.log(LOG_INFO, TAG, "state " + states.name(newState));
            }
        }

        void setAodProxListening(boolean listen) {
            if (sensorSession != null) {
                sensorSession.setAodProxListening(listen);
            }
        }

        /**
         * Called by the module's own proximity listener while AOD is visible.
         * A near reading pauses AOD; a far reading never re-shows AOD on its own.
         */
        void onAodProximity(boolean near) {
            if (destroyed || !active) {
                return;
            }
            Object state = state();
            if (state != states.DOZE_AOD) {
                return;
            }
            if (near) {
                owner.log(LOG_INFO, TAG, "AOD prox near -> DOZE_AOD_PAUSING");
                requestState(states.DOZE_AOD_PAUSING);
            }
        }

        void setSensorsWanted(boolean wanted) {
            if (destroyed) {
                wanted = false;
            }
            if (wanted) {
                if (!sensorsRegistered) {
                    if (sensorSession == null) {
                        sensorSession = new SensorSession(owner, bridge, states, context, this);
                    }
                    sensorsRegistered = sensorSession.register();
                }
            } else if (sensorsRegistered) {
                sensorsRegistered = false;
                if (sensorSession != null) {
                    sensorSession.unregister();
                }
            }
        }

        void onMotion(String source, boolean rest) {
            if (destroyed || !active) {
                return;
            }
            if (rest) {
                Object current = state();
                if (current == states.DOZE_AOD) {
                    owner.log(LOG_INFO, TAG, "motion stop(" + source
                            + ") in DOZE_AOD -> extend timeout");
                    scheduleAodTimer(AOD_TIMEOUT_MS);
                }
                return;
            }
            long now = System.nanoTime() / 1000000L;
            if (hasLastMotion && now - lastMotionMs < MOTION_DEBOUNCE_MS) {
                return;
            }
            hasLastMotion = true;
            lastMotionMs = now;

            Object state = state();
            if (state == null) {
                owner.log(LOG_INFO, TAG, "motion(" + source + ") ignored during transition");
                return;
            }
            String stateName = states.name(state);
            if (state == states.DOZE_AOD_PAUSED || state == states.DOZE_AOD_PAUSING) {
                owner.log(LOG_INFO, TAG, "motion(" + source + ") in " + stateName
                        + " -> proximity check before AOD");
                checkProximityThenShowAod();
            } else if (state == states.DOZE_AOD) {
                owner.log(LOG_INFO, TAG, "motion(" + source
                        + ") in DOZE_AOD -> extend timeout");
                scheduleAodTimer(AOD_TIMEOUT_MS);
            } else if (state == states.DOZE) {
                boolean alwaysOn = isAlwaysOnEnabled();
                owner.log(LOG_INFO, TAG, "motion(" + source + ") in DOZE alwaysOn="
                        + alwaysOn);
                if (alwaysOn) {
                    checkProximityThenShowAod();
                } else {
                    requestAuthPulse(false);
                }
            } else if (states.isPulsing(state)) {
                owner.log(LOG_INFO, TAG, "motion(" + source + ") ignored in " + stateName);
            } else {
                owner.log(LOG_INFO, TAG, "motion(" + source + ") ignored in " + stateName);
            }
        }

        void checkProximityThenShowAod() {
            if (proximityMethod == null) {
                owner.log(LOG_WARN, TAG, "proximityCheckThenCall unavailable");
                return;
            }
            try {
                Consumer<Boolean> callback = new Consumer<Boolean>() {
                    @Override
                    public void accept(final Boolean near) {
                        bridge.runOnMain(new Runnable() {
                            @Override
                            public void run() {
                                onProximityResult(near);
                            }
                        });
                    }
                };
                proximityMethod.invoke(triggers, callback, Boolean.FALSE,
                        Integer.valueOf(PULSE_REASON_AUTH_UI));
                owner.log(LOG_INFO, TAG, "proximity check requested before AOD");
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "proximityCheckThenCall failed: " + describe(t));
            }
        }

        void onProximityResult(Boolean near) {
            if (destroyed || !active) {
                return;
            }
            Object state = state();
            if (state == null) {
                owner.log(LOG_INFO, TAG, "prox result ignored during transition");
                return;
            }
            if (state != states.DOZE_AOD_PAUSED && state != states.DOZE_AOD_PAUSING
                    && state != states.DOZE) {
                owner.log(LOG_INFO, TAG, "prox result ignored in state "
                        + states.name(state));
                return;
            }
            if (state == states.DOZE && !isAlwaysOnEnabled()) {
                owner.log(LOG_INFO, TAG, "prox result ignored: AOD disabled");
                return;
            }
            if (near == null) {
                owner.log(LOG_INFO, TAG, "prox result unknown -> drop");
                return;
            }
            if (near.booleanValue()) {
                owner.log(LOG_INFO, TAG, "prox near -> drop");
                return;
            }
            if (isInteractive()) {
                owner.log(LOG_INFO, TAG, "screen interactive -> drop");
                return;
            }
            owner.log(LOG_INFO, TAG, "prox clear; request DOZE_AOD from "
                    + states.name(state));
            allowMotionAod = true;
            try {
                requestState(states.DOZE_AOD);
            } finally {
                if (allowMotionAod) {
                    allowMotionAod = false;
                    owner.log(LOG_INFO, TAG, "DOZE_AOD request did not transition");
                }
            }
            Object after = state();
            if (after == states.DOZE) {
                owner.log(LOG_INFO, TAG, "AOD request ended in DOZE; fallback to auth pulse");
                requestAuthPulse(false);
            }
        }

        void requestAuthPulse(boolean retry) {
            if (destroyed || !active) {
                return;
            }
            Object state = state();
            if (state == null) {
                if (!retry) {
                    scheduleAuthRetry();
                }
                return;
            }
            if (state != states.DOZE) {
                owner.log(LOG_INFO, TAG, "requestPulse skipped in " + states.name(state));
                return;
            }
            if (requestPulseMethod == null) {
                owner.log(LOG_WARN, TAG, "requestPulse unavailable");
                return;
            }
            boolean busy = false;
            if (allowPulseField != null) {
                Object allow = readField(allowPulseField, triggers);
                if (allow instanceof Boolean && !((Boolean) allow).booleanValue()) {
                    busy = true;
                }
            }
            if (!busy && pulsePendingField != null && dozeHost != null) {
                Object pending = readField(pulsePendingField, dozeHost);
                if (Boolean.TRUE.equals(pending)) {
                    busy = true;
                }
            }
            if (busy) {
                if (!retry) {
                    owner.log(LOG_INFO, TAG, "pulse busy; retry once in "
                            + AUTH_RETRY_DELAY_MS + "ms");
                    scheduleAuthRetry();
                } else {
                    owner.log(LOG_INFO, TAG, "pulse busy; giving up");
                }
                return;
            }
            try {
                requestPulseMethod.invoke(triggers,
                        Integer.valueOf(PULSE_REASON_AUTH_UI), Boolean.FALSE, null);
                owner.log(LOG_INFO, TAG, "requestPulse(" + PULSE_REASON_AUTH_UI
                        + ", false, null)");
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "requestPulse failed: " + describe(t));
            }
        }

        void scheduleAuthRetry() {
            cancelAuthRetry();
            final Controller self = this;
            Runnable runnable = new Runnable() {
                @Override
                public void run() {
                    if (authRetryRunnable != this) {
                        return;
                    }
                    authRetryRunnable = null;
                    requestAuthPulse(true);
                }
            };
            authRetryRunnable = runnable;
            bridge.postDelayed(runnable, AUTH_RETRY_DELAY_MS);
        }

        void cancelAuthRetry() {
            if (authRetryRunnable != null) {
                bridge.removeCallbacks(authRetryRunnable);
                authRetryRunnable = null;
            }
        }

        void scheduleAodTimer(long delayMs) {
            cancelAodTimer();
            final Controller self = this;
            Runnable runnable = new Runnable() {
                @Override
                public void run() {
                    if (aodTimeoutRunnable != this) {
                        return;
                    }
                    aodTimeoutRunnable = null;
                    onAodTimeout();
                }
            };
            aodTimeoutRunnable = runnable;
            bridge.postDelayed(runnable, delayMs);
        }

        void cancelAodTimer() {
            if (aodTimeoutRunnable != null) {
                bridge.removeCallbacks(aodTimeoutRunnable);
                aodTimeoutRunnable = null;
            }
        }

        void onAodTimeout() {
            if (destroyed || !active) {
                return;
            }
            Object state = state();
            if (state != states.DOZE_AOD) {
                owner.log(LOG_INFO, TAG, "AOD timeout ignored in " + states.name(state));
                return;
            }
            owner.log(LOG_INFO, TAG, "AOD timeout -> DOZE_AOD_PAUSED");
            requestState(states.DOZE_AOD_PAUSED);
        }

        void requestState(Object target) {
            if (destroyed) {
                return;
            }
            try {
                sRequestStateMethod.invoke(machine, target);
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "requestState(" + states.name(target)
                        + ") failed: " + describe(t));
            }
        }

        boolean isAlwaysOnEnabled() {
            if (config != null && alwaysOnEnabledMethod != null) {
                try {
                    Object result = alwaysOnEnabledMethod.invoke(config,
                            Integer.valueOf(getUserId()));
                    if (result instanceof Boolean) {
                        return ((Boolean) result).booleanValue();
                    }
                } catch (Throwable t) {
                    if (!alwaysOnErrorLogged) {
                        alwaysOnErrorLogged = true;
                        owner.log(LOG_WARN, TAG, "alwaysOnEnabled reflection failed, "
                                + "falling back to secure setting: " + describe(t));
                    }
                }
            }
            try {
                Method getContentResolver = context.getClass().getMethod(
                        "getContentResolver");
                Object resolver = getContentResolver.invoke(context);
                Class<?> secureClass = Class.forName(
                        "android.provider.Settings$Secure", false, bridge.loader);
                Class<?> resolverClass = Class.forName(
                        "android.content.ContentResolver", false, bridge.loader);
                Method getInt = secureClass.getMethod(
                        "getInt", resolverClass, String.class, int.class);
                Object value = getInt.invoke(null, resolver, "doze_always_on",
                        Integer.valueOf(0));
                if (value instanceof Integer) {
                    return ((Integer) value).intValue() == 1;
                }
            } catch (Throwable t) {
                if (!alwaysOnErrorLogged) {
                    alwaysOnErrorLogged = true;
                    owner.log(LOG_WARN, TAG, "secure doze_always_on read failed: "
                            + describe(t));
                }
            }
            return false;
        }

        int getUserId() {
            if (userTracker != null) {
                try {
                    Method m = userTracker.getClass().getMethod("getUserId");
                    Object value = m.invoke(userTracker);
                    if (value instanceof Integer) {
                        return ((Integer) value).intValue();
                    }
                } catch (Throwable ignored) {
                    // fall back to user 0
                }
            }
            return 0;
        }

        boolean isInteractive() {
            try {
                if (powerManager == null) {
                    Method getSystemService = context.getClass().getMethod(
                            "getSystemService", String.class);
                    powerManager = getSystemService.invoke(context, "power");
                }
                if (powerManager != null) {
                    Method m = powerManager.getClass().getMethod("isInteractive");
                    Object value = m.invoke(powerManager);
                    if (value instanceof Boolean) {
                        return ((Boolean) value).booleanValue();
                    }
                }
            } catch (Throwable t) {
                if (!interactiveErrorLogged) {
                    interactiveErrorLogged = true;
                    owner.log(LOG_WARN, TAG, "isInteractive reflection failed: "
                            + describe(t));
                }
            }
            return false;
        }

        void destroy() {
            destroyed = true;
            active = false;
            PulseUiHider.setActive(owner, false);
            cancelAodTimer();
            cancelAuthRetry();
            allowMotionAod = false;
            sensorsRegistered = false;
            if (sensorSession != null) {
                sensorSession.unregister();
                sensorSession = null;
            }
        }
    }

    /**
     * Concrete TriggerEventListener for the one-shot significant-motion
     * sensor. TriggerEventListener is an abstract class (not an interface), so
     * java.lang.reflect.Proxy cannot implement it; this class is compiled
     * against the minimal android.hardware stubs in stubs/ and resolves to the
     * real framework classes at runtime. Android 17 (API 37) delivers
     * android.hardware.TriggerEvent here rather than SensorEvent.
     */
    private static final class TriggerBridge extends android.hardware.TriggerEventListener {
        private final Runnable callback;

        TriggerBridge(Runnable callback) {
            this.callback = callback;
        }

        @Override
        public void onTrigger(android.hardware.TriggerEvent event) {
            callback.run();
        }
    }

    /**
     * Own SensorManager listeners for raiseup (continuous) and sns_smd
     * (one-shot trigger). They are independent of AmbientDisplayConfiguration
     * so motion works even when the framework's DozeSensors register nothing.
     */
    private static final class SensorSession {
        final DozeFix owner;
        final AndroidBridge bridge;
        final StateSet states;
        final Object context;
        final Controller controller;

        Object sensorManager;
        Object raiseSensor;
        Object vivoMotionSensor;
        Object amdSensor;
        Object tiltSensor;
        Object motionSensor;
        Object proxSensor;
        Object raiseListener;
        Object vivoMotionListener;
        Object amdMotionListener;
        Object tiltListener;
        Object motionListener;
        Object triggerListener;
        Object proxListener;
        boolean[] vivoInitial;
        boolean[] amdInitial;
        boolean proxRegistered;
        float proxMaxRange = 5.0f;
        boolean motionUsingTrigger;
        boolean motionUsingListener;
        boolean triggerArmed;
        boolean registered;
        boolean initFailedLogged;

        Method registerListener;
        Method unregisterListener;
        Method requestTrigger;
        Method cancelTrigger;
        Runnable rearmRunnable;

        SensorSession(DozeFix owner, AndroidBridge bridge, StateSet states,
                Object context, Controller controller) {
            this.owner = owner;
            this.bridge = bridge;
            this.states = states;
            this.context = context;
            this.controller = controller;
        }

        boolean register() {
            if (registered) {
                return true;
            }
            try {
                if (sensorManager == null && !init()) {
                    return false;
                }
                // On-change sensors report their current state right after
                // registerListener; that snapshot is not user motion.
                if (vivoInitial != null) {
                    synchronized (vivoInitial) {
                        vivoInitial[0] = true;
                    }
                }
                if (amdInitial != null) {
                    synchronized (amdInitial) {
                        amdInitial[0] = true;
                    }
                }
                boolean any = false;
                boolean raiseOk = registerContinuous("raiseup", raiseSensor, raiseListener);
                boolean vivoOk = registerContinuous("vivomotion", vivoMotionSensor,
                        vivoMotionListener);
                boolean amdOk = registerContinuous("amd", amdSensor, amdMotionListener);
                boolean tiltOk = registerContinuous("sns_tilt", tiltSensor, tiltListener);
                if (raiseOk || vivoOk || amdOk || tiltOk) {
                    any = true;
                }
                boolean motionOk = false;
                if (motionSensor != null) {
                    if (requestTrigger != null && triggerListener != null) {
                        try {
                            Object result = requestTrigger.invoke(sensorManager,
                                    triggerListener, motionSensor);
                            motionOk = result instanceof Boolean
                                    && ((Boolean) result).booleanValue();
                            if (motionOk) {
                                motionUsingTrigger = true;
                                triggerArmed = true;
                            } else {
                                owner.log(LOG_WARN, TAG,
                                        "sns_smd requestTriggerSensor returned false");
                            }
                        } catch (Throwable t) {
                            owner.log(LOG_WARN, TAG, "sns_smd requestTriggerSensor failed: "
                                    + describe(t));
                        }
                    }
                    if (!motionOk && motionListener != null) {
                        try {
                            Object result = registerListener.invoke(sensorManager,
                                    motionListener, motionSensor,
                                    Integer.valueOf(SENSOR_DELAY_NORMAL), bridge.handler);
                            motionOk = !(result instanceof Boolean)
                                    || ((Boolean) result).booleanValue();
                            if (motionOk) {
                                motionUsingListener = true;
                            }
                        } catch (Throwable t) {
                            owner.log(LOG_WARN, TAG, "sns_smd registerListener failed: "
                                    + describe(t));
                        }
                    }
                    if (motionOk) {
                        any = true;
                    } else {
                        owner.log(LOG_WARN, TAG, "sns_smd registration failed");
                    }
                }
                registered = any;
                if (any) {
                    owner.log(LOG_INFO, TAG, "motion sensors registered: raiseup="
                            + raiseOk + " vivomotion=" + vivoOk + " amd=" + amdOk
                            + " sns_tilt=" + tiltOk + " sns_smd=" + motionOk);
                } else {
                    owner.log(LOG_WARN, TAG, "no motion sensor could be registered");
                }
                return registered;
            } catch (Throwable t) {
                owner.log(LOG_ERROR, TAG, "sensor register failed: " + describe(t));
                return false;
            }
        }

        void setAodProxListening(boolean listen) {
            if (sensorManager == null || proxSensor == null || proxListener == null
                    || registerListener == null || unregisterListener == null) {
                return;
            }
            if (listen == proxRegistered) {
                return;
            }
            try {
                if (listen) {
                    Object result = registerListener.invoke(sensorManager, proxListener,
                            proxSensor, Integer.valueOf(SENSOR_DELAY_NORMAL), bridge.handler);
                    proxRegistered = !(result instanceof Boolean)
                            || ((Boolean) result).booleanValue();
                    if (!proxRegistered) {
                        owner.log(LOG_WARN, TAG, "prox registerListener returned false");
                    }
                } else {
                    unregisterListener.invoke(sensorManager, proxListener);
                    proxRegistered = false;
                }
            } catch (Throwable t) {
                proxRegistered = false;
                owner.log(LOG_WARN, TAG, "prox listen " + listen + " failed: "
                        + describe(t));
            }
        }

        private Object newProxListener(Class<?> listenerClass) {
            final Object[] self = new Object[1];
            InvocationHandler handler = new InvocationHandler() {
                @Override
                public Object invoke(Object proxy, Method method, Object[] args) {
                    if (method.getDeclaringClass() == Object.class) {
                        return handleObjectMethod("proximity", self[0], method, args);
                    }
                    if ("onSensorChanged".equals(method.getName())) {
                        final boolean near = isNearProximity(args);
                        bridge.runOnMain(new Runnable() {
                            @Override
                            public void run() {
                                if (registered || controller.active) {
                                    controller.onAodProximity(near);
                                }
                            }
                        });
                        return null;
                    }
                    return null;
                }
            };
            Object proxy = Proxy.newProxyInstance(
                    listenerClass.getClassLoader(), new Class<?>[]{listenerClass}, handler);
            self[0] = proxy;
            return proxy;
        }

        private boolean isNearProximity(Object[] args) {
            if (args == null || args.length == 0 || args[0] == null) {
                return false;
            }
            try {
                Field valuesField = findField(args[0].getClass(), "values");
                Object valuesObj = valuesField == null ? null : valuesField.get(args[0]);
                if (valuesObj instanceof float[]) {
                    float[] values = (float[]) valuesObj;
                    if (values.length > 0) {
                        float threshold = proxMaxRange > 0f ? proxMaxRange * 0.5f : 1.0f;
                        return values[0] < threshold;
                    }
                }
            } catch (Throwable ignored) {
                // treat unknown payload as far
            }
            return false;
        }

        private boolean registerContinuous(String label, Object sensor, Object listener) {
            if (sensor == null || listener == null) {
                return false;
            }
            try {
                Object result = registerListener.invoke(sensorManager, listener, sensor,
                        Integer.valueOf(SENSOR_DELAY_NORMAL), bridge.handler);
                boolean ok = !(result instanceof Boolean)
                        || ((Boolean) result).booleanValue();
                if (!ok) {
                    owner.log(LOG_WARN, TAG, label + " registerListener returned false");
                }
                return ok;
            } catch (Throwable t) {
                owner.log(LOG_WARN, TAG, label + " register failed: " + describe(t));
                return false;
            }
        }

        boolean init() {
            try {
                Class<?> sensorClass = Class.forName(
                        "android.hardware.Sensor", false, bridge.loader);
                Class<?> listenerClass = Class.forName(
                        "android.hardware.SensorEventListener", false, bridge.loader);
                Class<?> triggerClass = Class.forName(
                        "android.hardware.TriggerEventListener", false, bridge.loader);
                Class<?> handlerClass = Class.forName(
                        "android.os.Handler", false, bridge.loader);

                Method getSystemService = context.getClass().getMethod(
                        "getSystemService", String.class);
                sensorManager = getSystemService.invoke(context, "sensor");
                if (sensorManager == null) {
                    logInitFailure("sensor service unavailable");
                    return false;
                }

                Method getSensorList = sensorManager.getClass().getMethod(
                        "getSensorList", int.class);
                Object listObj = getSensorList.invoke(sensorManager,
                        Integer.valueOf(-1));
                if (!(listObj instanceof List)) {
                    logInitFailure("sensor list unavailable");
                    return false;
                }
                List<?> sensors = (List<?>) listObj;
                Method getStringType = null;
                try {
                    getStringType = sensorClass.getMethod("getStringType");
                } catch (Throwable ignored) {
                    // fall back to name/type matching
                }
                Method getType = sensorClass.getMethod("getType");
                Method getName = sensorClass.getMethod("getName");
                for (Object sensor : sensors) {
                    if (sensor == null) {
                        continue;
                    }
                    String stringType = null;
                    if (getStringType != null) {
                        try {
                            Object v = getStringType.invoke(sensor);
                            if (v instanceof String) {
                                stringType = (String) v;
                            }
                        } catch (Throwable ignored) {
                            // keep matching by name/type
                        }
                    }
                    String name = null;
                    try {
                        Object v = getName.invoke(sensor);
                        if (v instanceof String) {
                            name = (String) v;
                        }
                    } catch (Throwable ignored) {
                        // ignore
                    }
                    int type = -1;
                    try {
                        Object v = getType.invoke(sensor);
                        if (v instanceof Integer) {
                            type = ((Integer) v).intValue();
                        }
                    } catch (Throwable ignored) {
                        // ignore
                    }
                    String lowerName = name == null ? ""
                            : name.toLowerCase(Locale.US);
                    if (raiseSensor == null && (type == 66538
                            || "android.sensor.raiseup_detect".equals(stringType)
                            || lowerName.contains("raiseup"))) {
                        raiseSensor = sensor;
                    }
                    if (vivoMotionSensor == null && (type == 66540
                            || "android.sensor.vivomotion_detect".equals(stringType)
                            || lowerName.equals("vivomotion"))) {
                        vivoMotionSensor = sensor;
                    }
                    if (amdSensor == null && (type == 33171006
                            || "android.sensor.amd".equals(stringType)
                            || lowerName.equals("amd"))) {
                        amdSensor = sensor;
                    }
                    if (tiltSensor == null && (type == 22
                            || "android.sensor.tilt_detector".equals(stringType)
                            || lowerName.equals("sns_tilt"))) {
                        tiltSensor = sensor;
                    }
                    if (motionSensor == null && (type == 17
                            || "android.sensor.significant_motion".equals(stringType)
                            || lowerName.equals("sns_smd"))) {
                        motionSensor = sensor;
                    }
                    if (proxSensor == null && (type == 8
                            || "android.sensor.proximity".equals(stringType)
                            || lowerName.contains("prox"))) {
                        proxSensor = sensor;
                    }
                }
                if (raiseSensor == null && vivoMotionSensor == null
                        && amdSensor == null && tiltSensor == null && motionSensor == null) {
                    logInitFailure("no motion sensors found");
                    return false;
                }
                if (proxSensor != null) {
                    try {
                        Method getMaxRange = sensorClass.getMethod("getMaximumRange");
                        Object range = getMaxRange.invoke(proxSensor);
                        if (range instanceof Float && ((Float) range) > 0f) {
                            proxMaxRange = ((Float) range).floatValue();
                        }
                    } catch (Throwable ignored) {
                        // keep default threshold
                    }
                    proxListener = newProxListener(listenerClass);
                }

                registerListener = sensorManager.getClass().getMethod(
                        "registerListener", listenerClass, sensorClass, int.class,
                        handlerClass);
                unregisterListener = sensorManager.getClass().getMethod(
                        "unregisterListener", listenerClass);
                if (raiseSensor != null) {
                    raiseListener = newEventListener(
                            "raiseup", listenerClass, "raiseup", null);
                }
                if (vivoMotionSensor != null) {
                    vivoInitial = new boolean[1];
                    vivoMotionListener = newEventListener(
                            "vivomotion", listenerClass, "vivomotion", vivoInitial);
                }
                if (amdSensor != null) {
                    amdInitial = new boolean[1];
                    amdMotionListener = newEventListener(
                            "amd", listenerClass, "amd", amdInitial);
                }
                if (tiltSensor != null) {
                    tiltListener = newEventListener(
                            "sns_tilt", listenerClass, "sns_tilt", null);
                }
                if (motionSensor != null) {
                    try {
                        requestTrigger = sensorManager.getClass().getMethod(
                                "requestTriggerSensor", triggerClass, sensorClass);
                        cancelTrigger = sensorManager.getClass().getMethod(
                                "cancelTriggerSensor", triggerClass, sensorClass);
                        triggerListener = new TriggerBridge(new Runnable() {
                            @Override
                            public void run() {
                                bridge.runOnMain(new Runnable() {
                                    @Override
                                    public void run() {
                                        triggerArmed = false;
                                        if (registered || controller.active) {
                                            controller.onMotion("sns_smd", false);
                                        }
                                        scheduleRearm();
                                    }
                                });
                            }
                        });
                    } catch (Throwable t) {
                        owner.log(LOG_WARN, TAG, "trigger sensor API unavailable, "
                                + "will use SensorEventListener: " + describe(t));
                        requestTrigger = null;
                        cancelTrigger = null;
                        triggerListener = null;
                    }
                    motionListener = newEventListener(
                            "sns_smd", listenerClass, "sns_smd", null);
                }
                return true;
            } catch (Throwable t) {
                logInitFailure("init failed: " + describe(t));
                return false;
            }
        }

        private void logInitFailure(String message) {
            if (!initFailedLogged) {
                initFailedLogged = true;
                owner.log(LOG_WARN, TAG, message);
            }
        }

        /**
         * amd and vivomotion are on-change motion sensors: values[0] >= 2 means
         * motion is active, values[0] ~= 1 means motion stopped. Only the active
         * edge may bring up AOD; the stop edge just extends an already visible
         * AOD timeout.
         */
        private static boolean isRestEvent(String source, Object[] args) {
            if (!"amd".equals(source) && !"vivomotion".equals(source)) {
                return false;
            }
            if (args == null || args.length == 0 || args[0] == null) {
                return false;
            }
            try {
                Field valuesField = findField(args[0].getClass(), "values");
                Object valuesObj = valuesField == null ? null : valuesField.get(args[0]);
                if (valuesObj instanceof float[]) {
                    float[] values = (float[]) valuesObj;
                    if (values.length > 0 && values[0] < 1.5f) {
                        return true;
                    }
                }
            } catch (Throwable ignored) {
                // treat unknown payload as motion
            }
            return false;
        }

        private static String describeSensorEvent(String source, Object[] args) {
            if (args == null || args.length == 0 || args[0] == null) {
                return source;
            }
            try {
                Field valuesField = findField(args[0].getClass(), "values");
                Object valuesObj = valuesField == null ? null : valuesField.get(args[0]);
                if (valuesObj instanceof float[]) {
                    float[] values = (float[]) valuesObj;
                    StringBuilder sb = new StringBuilder(source).append(" [");
                    int count = Math.min(values.length, 4);
                    for (int i = 0; i < count; i++) {
                        if (i > 0) {
                            sb.append(',');
                        }
                        sb.append(values[i]);
                    }
                    if (values.length > count) {
                        sb.append(",..");
                    }
                    sb.append(']');
                    return sb.toString();
                }
            } catch (Throwable ignored) {
                // fall back to the source label only
            }
            return source;
        }

        private Object newEventListener(final String label, Class<?> listenerClass,
                final String source, final boolean[] ignoreInitial) {
            final Object[] self = new Object[1];
            InvocationHandler handler = new InvocationHandler() {
                @Override
                public Object invoke(Object proxy, Method method, Object[] args) {
                    if (method.getDeclaringClass() == Object.class) {
                        return handleObjectMethod(label, self[0], method, args);
                    }
                    if ("onSensorChanged".equals(method.getName())) {
                        final String detail = describeSensorEvent(source, args);
                        if (ignoreInitial != null) {
                            synchronized (ignoreInitial) {
                                if (ignoreInitial[0]) {
                                    ignoreInitial[0] = false;
                                    owner.log(LOG_INFO, TAG, "ignored initial "
                                            + detail);
                                    return null;
                                }
                            }
                        }
                        final boolean rest = isRestEvent(source, args);
                        bridge.runOnMain(new Runnable() {
                            @Override
                            public void run() {
                                if (registered || controller.active) {
                                    controller.onMotion(detail, rest);
                                }
                            }
                        });
                        return null;
                    }
                    if ("onAccuracyChanged".equals(method.getName())) {
                        return null;
                    }
                    return null;
                }
            };
            Object proxy = Proxy.newProxyInstance(
                    listenerClass.getClassLoader(), new Class<?>[]{listenerClass}, handler);
            self[0] = proxy;
            return proxy;
        }

        private static Object handleObjectMethod(String label, Object self,
                Method method, Object[] args) {
            String name = method.getName();
            if ("equals".equals(name)) {
                return args != null && args.length == 1 && self == args[0];
            }
            if ("hashCode".equals(name)) {
                return Integer.valueOf(System.identityHashCode(self));
            }
            if ("toString".equals(name)) {
                return label + "Listener";
            }
            return null;
        }

        void scheduleRearm() {
            if (!registered || !motionUsingTrigger || requestTrigger == null
                    || triggerListener == null || motionSensor == null) {
                return;
            }
            if (rearmRunnable != null) {
                bridge.removeCallbacks(rearmRunnable);
            }
            Runnable runnable = new Runnable() {
                @Override
                public void run() {
                    if (rearmRunnable != this) {
                        return;
                    }
                    rearmRunnable = null;
                    if (!registered || triggerArmed) {
                        return;
                    }
                    try {
                        Object result = requestTrigger.invoke(sensorManager,
                                triggerListener, motionSensor);
                        triggerArmed = result instanceof Boolean
                                && ((Boolean) result).booleanValue();
                        if (!triggerArmed) {
                            owner.log(LOG_WARN, TAG, "sns_smd re-arm returned false");
                        }
                    } catch (Throwable t) {
                        owner.log(LOG_WARN, TAG, "sns_smd re-arm failed: "
                                + describe(t));
                    }
                }
            };
            rearmRunnable = runnable;
            bridge.postDelayed(runnable, SENSOR_REARM_DELAY_MS);
        }

        void unregister() {
            if (rearmRunnable != null) {
                bridge.removeCallbacks(rearmRunnable);
                rearmRunnable = null;
            }
            try {
                if (sensorManager != null) {
                    unregisterListenerSafe("raiseup", raiseListener);
                    unregisterListenerSafe("vivomotion", vivoMotionListener);
                    unregisterListenerSafe("amd", amdMotionListener);
                    unregisterListenerSafe("sns_tilt", tiltListener);
                    if (proxRegistered) {
                        unregisterListenerSafe("proximity", proxListener);
                    }
                    if (motionUsingTrigger && triggerArmed && cancelTrigger != null
                            && triggerListener != null && motionSensor != null) {
                        try {
                            cancelTrigger.invoke(sensorManager, triggerListener,
                                    motionSensor);
                        } catch (Throwable t) {
                            owner.log(LOG_WARN, TAG, "sns_smd cancel failed: "
                                    + describe(t));
                        }
                    }
                    if (motionUsingListener && motionListener != null
                            && unregisterListener != null) {
                        try {
                            unregisterListener.invoke(sensorManager, motionListener);
                        } catch (Throwable t) {
                            owner.log(LOG_WARN, TAG, "sns_smd unregister failed: "
                                    + describe(t));
                        }
                    }
                }
            } finally {
                triggerArmed = false;
                motionUsingTrigger = false;
                motionUsingListener = false;
                proxRegistered = false;
                registered = false;
            }
        }

        private void unregisterListenerSafe(String label, Object listener) {
            if (listener == null || unregisterListener == null) {
                return;
            }
            try {
                unregisterListener.invoke(sensorManager, listener);
            } catch (Throwable t) {
                owner.log(LOG_WARN, TAG, label + " unregister failed: " + describe(t));
            }
        }
    }
}
