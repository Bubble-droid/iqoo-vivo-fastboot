package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.brightnessfix.pd2172f;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Map;
import java.util.WeakHashMap;

import io.github.libxposed.api.XposedInterface;
import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * PD2172F GSI automatic brightness fix (libxposed API 101+).
 *
 * <p>Two independent defects make auto-brightness feel broken on this device.
 *
 * <p>1. <b>The curve does not span the panel's usable range.</b> Its first
 * control point is 0.1036 and its last is 1.0, so auto-brightness can never go
 * below 0.1036 - the slider shows that as roughly 55%. In a dark room the screen
 * therefore stops dimming at about half. Note that brightness 0.0 is <i>not</i>
 * screen-off here: DisplayDeviceConfig maps brightness 0.0 to backlight 0.0118,
 * i.e. 2 nits with the panel still lit, so 0.0 is the correct floor.
 *
 * <p>The curve also holds the same value from 180 to 1000 lux (five equal
 * control points), so mid-range ambient light produces no change at all - the
 * "it just hovers in the middle" symptom. Rescaling cannot fix that: equal
 * inputs stay equal under any linear map, so the plateau itself has to be
 * spread out.
 *
 * <p>2. <b>Dragging the slider in auto mode flattens the whole curve.</b>
 * AutomaticBrightnessController hands the drag to
 * BrightnessMappingStrategy.addUserDataPoint(), which appends a control point
 * and then runs smoothCurve(). The inserted point caps every brighter entry, so
 * after dragging down in mid-light the screen stays dim even in direct sun.
 * This is the reported "it will not brighten again".
 *
 * <p>The fix:
 *
 * <ul>
 *   <li>the curve is normalised onto [0, 1] and its interior plateaus are
 *       spread out, so the mapping covers "lowest lit level" through "panel
 *       maximum" smoothly;
 *   <li>a slider drag no longer inserts a control point. It records the
 *       requested brightness and holds the output at that value regardless of
 *       ambient light, so the curve itself is never modified and automatic
 *       control resumes cleanly at the next session boundary.
 * </ul>
 *
 * <p>The held brightness is dropped when the light sensor is switched on or
 * off, which covers screen-off/on, toggling auto-brightness, and (through the
 * same controller being recreated) reboot.
 *
 * <p>Hooks go on the concrete strategies (SimpleMappingStrategy and
 * PhysicalMappingStrategy). Those methods are abstract on the
 * BrightnessMappingStrategy base class, so hooking the base class installs
 * nothing at all - that was why an earlier version had no effect.
 *
 * <p>The original curve value is obtained by interpolating the strategy's own
 * mLux/mBrightness arrays, so nothing is hardcoded per device. This also avoids
 * XposedInterface.Invoker, whose Type.ORIGIN is a sealed record upstream and
 * cannot be reproduced by a compile-time stub.
 *
 * <p>Extra dim (Reduce Bright Colors) is handled separately: the vendor
 * color-transform path drops the framework matrix, so the final backlight is
 * scaled by the framework's RBC factor instead, including below the panel's
 * normal minimum but clamped at half of it to avoid a black screen.
 */
public class BrightnessFix extends XposedModule {
    private static final String TAG = "BrightnessFix";

    // android.util.Log priorities, as ints (no android.jar at build time).
    private static final int LOG_INFO = 4;
    private static final int LOG_WARN = 5;
    private static final int LOG_ERROR = 6;

    private static final String BASE_CLASS =
            "com.android.server.display.BrightnessMappingStrategy";
    private static final String CONTROLLER_CLASS =
            "com.android.server.display.AutomaticBrightnessController";
    private static final String DISPLAY_POWER_CONTROLLER =
            "com.android.server.display.DisplayPowerController";
    private static final String COLOR_DISPLAY_INTERNAL =
            "com.android.server.display.color.ColorDisplayService$ColorDisplayServiceInternal";
    private static final String DISPLAY_DEVICE_CONFIG =
            "com.android.server.display.DisplayDeviceConfig";
    private static final String LOCAL_DISPLAY_DEVICE =
            "com.android.server.display.LocalDisplayAdapter$LocalDisplayDevice";
    private static final String LOCAL_DISPLAY_DEVICE_RUNNABLE =
            LOCAL_DISPLAY_DEVICE + "$1";
    private static final int DISPLAY_STATE_ON = 2;
    /**
     * Non-zero brightness used while Extra dim is active and the logical
     * brightness is 0. Without it the scaled target stays 0 at every strength,
     * so a strength change never reaches the backlight mapping. It is scaled
     * back to the logical value before the backlight mapping, so the extra
     * offset is negligible.
     */
    private static final float RBC_ZERO_BRIGHTNESS = 1e-4f;
    /**
     * Lowest backlight as a fraction of the panel's normal minimum. Below this
     * the panel looks completely black, so Extra dim stops here instead of
     * turning the screen off visually.
     */
    private static final float RBC_MIN_BACKLIGHT_RATIO = 0.5f;

    /** Last logical brightness passed to animateScreenBrightness, per controller. */
    private static final Map<Object, Target> TARGETS = new WeakHashMap<>();

    /** Current Extra dim factor for the default display; 1 when inactive. */
    private static volatile float sRbcFactor = 1f;

    /** Factor applied while LocalDisplayDevice maps brightness to backlight. */
    private static final ThreadLocal<Float> BACKLIGHT_FACTOR = new ThreadLocal<>();

    private static final class Target {
        float target;
        float sdrTarget;
        float rate;
    }
    private static final String[] STRATEGY_CLASSES = {
            BASE_CLASS + "$SimpleMappingStrategy",
            BASE_CLASS + "$PhysicalMappingStrategy",
    };

    /** Per-strategy state; strategies are short-lived, so a weak map is enough. */
    private static final Map<Object, State> STATES = new WeakHashMap<>();

    /**
     * Last light-sensor-enabled value seen per controller. A change means the
     * display turned off or auto-brightness was switched, which is when the
     * user's adjustment must be forgotten.
     */
    private static final Map<Object, Boolean> SENSOR = new WeakHashMap<>();

    private static final class State {
        /** Ambient light where the user last dragged; NaN when untouched. */
        float userLux = Float.NaN;
        /** Requested brightness held while adjusted, on the normalised scale. */
        float userBrightness;
        /** The strategy's own curve, copied once and de-plateaued. */
        float[] lux;
        float[] brightness;

        boolean adjusted() {
            return !Float.isNaN(userLux);
        }
    }

    private Field mCdsiField;
    private Field mPowerStateField;
    private Method mAnimateScreenBrightness;
    private Method mGetScreenState;
    private Method mIsRbcActivated;
    private Method mRbcAdjustedNits;
    private Field mLocalDeviceField;
    private Field mLocalStateField;
    private Field mBacklightMinimumField;

    @Override
    public void onSystemServerStarting(XposedModuleInterface.SystemServerStartingParam param) {
        ClassLoader loader = param.getClassLoader();
        int hooked = 0;
        try {
            for (String name : STRATEGY_CLASSES) {
                Class<?> cls;
                try {
                    cls = Class.forName(name, false, loader);
                } catch (Throwable ignored) {
                    continue; // strategy not present on this build
                }
                hooked += hookStrategy(cls);
            }
            hooked += hookController(loader);
            hooked += hookExtraDim(loader);
            log(LOG_INFO, TAG, "hooked " + hooked + " methods");
        } catch (Throwable t) {
            log(LOG_ERROR, TAG, "hook failed: " + t);
        }
    }

    /**
     * Hooks the one call that reliably marks a user-visible session boundary.
     *
     * <p>An earlier version relied on clearUserDataPoints() to drop the
     * adjustment, assuming AOSP calls it on screen-off and on toggling
     * auto-brightness. On this build it does not: the only caller is
     * resetShortTermModel(), which in turn is reached from switchMode() - and
     * that path is guarded by isInIdleMode() and a strategy map lookup that
     * never fires for a plain screen-off. Measured behaviour confirmed it: the
     * adjustment survived both a screen-off/on cycle and an auto-brightness
     * toggle.
     *
     * <p>setLightSensorEnabled(boolean) is called with a changed value on
     * exactly those events (it early-returns when the value is unchanged), so a
     * transition is used as the reset trigger.
     */
    private int hookController(ClassLoader loader) {
        try {
            Class<?> cls = Class.forName(CONTROLLER_CLASS, false, loader);
            Method setLightSensorEnabled = cls.getMethod("setLightSensorEnabled", boolean.class);
            hook(setLightSensorEnabled, chain -> {
                Object self = chain.getThisObject();
                boolean enabled = (Boolean) chain.getArg(0);
                Object result = chain.proceed();
                Boolean previous;
                synchronized (SENSOR) {
                    previous = SENSOR.put(self, enabled);
                }
                if (previous != null && previous != enabled) {
                    resetAdjustments(enabled ? "sensor on" : "sensor off");
                }
                return result;
            });
            return 1;
        } catch (Throwable t) {
            log(LOG_WARN, TAG, "controller hook failed: " + t);
            return 0;
        }
    }

    /**
     * Makes Extra dim (Reduce Bright Colors) work when the vendor color
     * transform path drops the framework's color matrix.
     *
     * <p>The framework still computes the right strength, but this device's
     * SDM/QDCM STC path has no panel mode entry and never applies
     * {@code colorTransformMatrix}. Scale the final backlight target instead:
     * the logical brightness, Settings value and brightness events stay
     * untouched, so auto-brightness and the slider still see the real value.
     *
     * <p>Only {@code STATE_ON} is scaled; doze/AOD keeps its own brightness
     * (DozeFix). The target is remembered so a toggle or strength change can
     * re-trigger the ramp even though the logical brightness is unchanged.
     */
    private int hookExtraDim(ClassLoader loader) {
        try {
            Class<?> cls = Class.forName(DISPLAY_POWER_CONTROLLER, false, loader);
            mCdsiField = findDeclaredField(cls, "mCdsi");
            mPowerStateField = findDeclaredField(cls, "mPowerState");
            mAnimateScreenBrightness = findDeclaredMethod(cls, "animateScreenBrightness",
                    float.class, float.class, float.class, boolean.class);
            Method handleRbcChanged = findDeclaredMethod(cls, "handleRbcChanged");
            if (mCdsiField == null || mPowerStateField == null
                    || mAnimateScreenBrightness == null || handleRbcChanged == null) {
                log(LOG_WARN, TAG, "extra dim hooks missing on this build");
                return 0;
            }

            Class<?> cdsi = Class.forName(COLOR_DISPLAY_INTERNAL, false, loader);
            mIsRbcActivated = cdsi.getMethod("isReduceBrightColorsActivated");
            mRbcAdjustedNits = cdsi.getMethod(
                    "getReduceBrightColorsAdjustedBrightnessNits", float.class);
            Class<?> powerState = Class.forName(
                    "com.android.server.display.DisplayPowerState", false, loader);
            mGetScreenState = powerState.getMethod("getScreenState");

            int count = 2;
            hook(handleRbcChanged, chain -> {
                Object self = chain.getThisObject();
                Object result = chain.proceed();
                try {
                    reapplyAfterRbcChange(self);
                } catch (Throwable t) {
                    log(LOG_WARN, TAG, "extra dim reapply failed: " + t);
                }
                return result;
            });
            hook(mAnimateScreenBrightness, chain -> {
                Object self = chain.getThisObject();
                Object[] args = chain.getArgs().toArray();
                float target = (Float) args[0];
                float sdrTarget = (Float) args[1];
                float rate = (Float) args[2];
                boolean on = isScreenOn(self);
                if (on) {
                    rememberTarget(self, target, sdrTarget, rate);
                }
                float factor = on ? rbcFactor(self) : 1f;
                sRbcFactor = factor;
                if (factor < 1f) {
                    args[0] = scaledTarget(target, factor);
                    args[1] = scaledTarget(sdrTarget, factor);
                }
                return chain.proceed(args);
            });
            count += hookBacklightScale(loader);
            return count;
        } catch (Throwable t) {
            log(LOG_WARN, TAG, "extra dim hook failed: " + t);
            return 0;
        }
    }

    /**
     * Scales the HAL backlight below the panel's normal minimum while Extra dim
     * is active. The framework maps brightness 0 to the panel's minimum
     * backlight (about 2 nits here), so scaling brightness alone cannot go any
     * lower. Dividing the scaled brightness back out in
     * getBacklightFromBrightness() and multiplying the resulting backlight by
     * the factor lowers the floor proportionally.
     */
    private int hookBacklightScale(ClassLoader loader) {
        try {
            Class<?> configCls = Class.forName(DISPLAY_DEVICE_CONFIG, false, loader);
            Method getBacklight = configCls.getMethod("getBacklightFromBrightness", float.class);
            mBacklightMinimumField = findDeclaredField(configCls, "mBacklightMinimum");
            hook(getBacklight, chain -> {
                Float factor = BACKLIGHT_FACTOR.get();
                if (factor == null || factor >= 1f) {
                    return chain.proceed();
                }
                float scaled = (Float) chain.getArg(0);
                Object original = chain.proceed(new Object[]{scaled / factor});
                if (!(original instanceof Float)) {
                    return original;
                }
                float result = (Float) original * factor;
                float min = readBacklightMinimum(chain.getThisObject());
                if (min > 0f) {
                    result = Math.max(result, min * RBC_MIN_BACKLIGHT_RATIO);
                }
                return result;
            });

            Class<?> runnableCls = Class.forName(LOCAL_DISPLAY_DEVICE_RUNNABLE, false, loader);
            mLocalDeviceField = findDeclaredField(runnableCls, "this$1");
            Method setDisplayBrightness = findDeclaredMethod(runnableCls, "setDisplayBrightness",
                    float.class, float.class);
            Class<?> localDeviceCls = Class.forName(LOCAL_DISPLAY_DEVICE, false, loader);
            mLocalStateField = findDeclaredField(localDeviceCls, "mState");
            if (mLocalDeviceField == null || mLocalStateField == null
                    || setDisplayBrightness == null) {
                log(LOG_WARN, TAG, "backlight scale hooks missing on this build");
                return 1;
            }
            hook(setDisplayBrightness, chain -> {
                float factor = sRbcFactor;
                if (factor >= 1f) {
                    return chain.proceed();
                }
                Object device = mLocalDeviceField.get(chain.getThisObject());
                int state = (Integer) mLocalStateField.get(device);
                if (state != DISPLAY_STATE_ON) {
                    return chain.proceed();
                }
                BACKLIGHT_FACTOR.set(factor);
                try {
                    return chain.proceed();
                } finally {
                    BACKLIGHT_FACTOR.remove();
                }
            });
            return 2;
        } catch (Throwable t) {
            log(LOG_WARN, TAG, "backlight scale hook failed: " + t);
            return 0;
        }
    }

    private float readBacklightMinimum(Object config) {
        try {
            if (mBacklightMinimumField == null) {
                return 0f;
            }
            float value = mBacklightMinimumField.getFloat(config);
            return Float.isNaN(value) || value <= 0f ? 0f : value;
        } catch (Throwable t) {
            return 0f;
        }
    }

    private static float scaledTarget(float brightness, float factor) {
        if (brightness <= 0f) {
            return RBC_ZERO_BRIGHTNESS * factor;
        }
        return brightness * factor;
    }

    private void reapplyAfterRbcChange(Object controller) throws Throwable {
        if (!isScreenOn(controller)) {
            return;
        }
        Target target;
        synchronized (TARGETS) {
            target = TARGETS.get(controller);
        }
        if (target == null) {
            return;
        }
        mAnimateScreenBrightness.invoke(controller, target.target, target.sdrTarget,
                target.rate, false);
    }

    private void rememberTarget(Object controller, float target, float sdrTarget, float rate) {
        synchronized (TARGETS) {
            Target entry = TARGETS.get(controller);
            if (entry == null) {
                entry = new Target();
                TARGETS.put(controller, entry);
            }
            entry.target = target;
            entry.sdrTarget = sdrTarget;
            entry.rate = rate;
        }
    }

    private boolean isScreenOn(Object controller) {
        try {
            Object powerState = mPowerStateField.get(controller);
            if (powerState == null) {
                return false;
            }
            return (Integer) mGetScreenState.invoke(powerState) == DISPLAY_STATE_ON;
        } catch (Throwable t) {
            return false;
        }
    }

    private float rbcFactor(Object controller) {
        try {
            Object cdsi = mCdsiField.get(controller);
            if (cdsi == null || !(Boolean) mIsRbcActivated.invoke(cdsi)) {
                return 1f;
            }
            float factor = (Float) mRbcAdjustedNits.invoke(cdsi, 1f);
            if (Float.isNaN(factor) || factor <= 0f || factor >= 1f) {
                return 1f;
            }
            return factor;
        } catch (Throwable t) {
            return 1f;
        }
    }

    /** Drops every user adjustment back to the untouched curve. */
    private void resetAdjustments(String reason) {
        int changed = 0;
        synchronized (STATES) {
            for (State st : STATES.values()) {
                if (st.adjusted()) {
                    st.userLux = Float.NaN;
                    changed++;
                }
            }
        }
        if (changed > 0) {
            log(LOG_INFO, TAG, "adjustment cleared on " + changed + " strategy(s): " + reason);
        }
    }

    /** Installs the three hooks on one concrete strategy class. */
    private int hookStrategy(Class<?> cls) {
        int count = 0;
        String simple = cls.getSimpleName();
        try {
            // The three-arg overload is what AutomaticBrightnessController calls.
            Method getBrightness = findMethod(cls, "getBrightness",
                    float.class, String.class, int.class);
            if (getBrightness == null) {
                log(LOG_WARN, TAG, "no getBrightness on " + simple);
                return 0;
            }
            hook(getBrightness, chain -> {
                Object raw = chain.proceed();
                if (!(raw instanceof Float)) {
                    return raw;
                }
                State st = state(chain.getThisObject(), cls);
                float lux = (Float) chain.getArg(0);
                return remap((Float) raw, lux, st);
            });
            count++;

            Method addUserDataPoint = findMethod(cls, "addUserDataPoint",
                    float.class, float.class);
            if (addUserDataPoint != null) {
                hook(addUserDataPoint, chain -> {
                    Object self = chain.getThisObject();
                    float lux = (Float) chain.getArg(0);
                    float wanted = (Float) chain.getArg(1);
                    if (Float.isNaN(lux) || Float.isNaN(wanted)) {
                        return null;
                    }
                    State st = state(self, cls);
                    st.userLux = lux;
                    st.userBrightness = clamp(wanted, 0f, 1f);
                    log(LOG_INFO, TAG, "user point lux=" + lux
                            + " brightness=" + st.userBrightness);
                    // Never proceed: inserting a control point is what flattens
                    // the curve and traps the display mid-range.
                    return null;
                });
                count++;
            }

            Method clear = findMethod(cls, "clearUserDataPoints");
            if (clear != null) {
                hook(clear, chain -> {
                    Object result = chain.proceed();
                    State st = state(chain.getThisObject(), cls);
                    if (st.adjusted()) {
                        st.userLux = Float.NaN;
                        log(LOG_INFO, TAG, "adjustment cleared: clearUserDataPoints");
                    }
                    return result;
                });
                count++;
            }
            log(LOG_INFO, TAG, "hooked " + count + " on " + simple);
        } catch (Throwable t) {
            log(LOG_ERROR, TAG, "hook " + simple + " failed: " + t);
        }
        return count;
    }

    /**
     * Maps a raw curve value onto [0, 1], or holds the user's requested
     * brightness after a manual slider adjustment.
     *
     * <p>While an adjustment is held, the result is the exact requested value
     * regardless of ambient light. It is cleared only at the session boundaries
     * hooked above, so the display never drifts with lighting until then.
     *
     * <p>The normalised curve value is taken from curveAt() rather than from the
     * raw argument, because curveAt() is the de-plateaued curve. Using the raw
     * value here would make the baseline disagree with the de-plateaued value in
     * the 180-1000 lux plateau. The raw argument is only a fallback for when the
     * curve arrays could not be read.
     */
    private static float remap(float raw, float lux, State st) {
        if (st.adjusted()) {
            return st.userBrightness;
        }
        float curve = Float.isNaN(lux) ? Float.NaN : curveAt(lux, st);
        if (Float.isNaN(curve)) {
            return normalize(raw, st);
        }
        return normalize(curve, st);
    }

    /** Rescales a raw curve value from the curve's own range onto [0, 1]. */
    private static float normalize(float raw, State st) {
        float lo = Float.NaN;
        float hi = Float.NaN;
        if (st.brightness != null && st.brightness.length > 0) {
            lo = st.brightness[0];
            hi = st.brightness[0];
            for (float v : st.brightness) {
                if (v < lo) lo = v;
                if (v > hi) hi = v;
            }
        }
        if (Float.isNaN(lo) || Float.isNaN(hi) || !(hi > lo)) {
            return raw; // range unknown: pass the curve through untouched
        }
        return clamp((raw - lo) / (hi - lo), 0f, 1f);
    }

    /**
     * Linear interpolation over the strategy's own curve. This is the value the
     * unhooked getBrightness would return for the same lux.
     */
    private static float curveAt(float lux, State st) {
        float[] xs = st.lux;
        float[] ys = st.brightness;
        if (xs == null || ys == null || xs.length == 0 || xs.length != ys.length) {
            return Float.NaN;
        }
        if (lux <= xs[0]) {
            return ys[0];
        }
        int last = xs.length - 1;
        if (lux >= xs[last]) {
            return ys[last];
        }
        for (int i = 1; i <= last; i++) {
            if (lux <= xs[i]) {
                float span = xs[i] - xs[i - 1];
                if (span <= 0f) {
                    return ys[i];
                }
                float f = (lux - xs[i - 1]) / span;
                return ys[i - 1] + f * (ys[i] - ys[i - 1]);
            }
        }
        return ys[last];
    }

    private State state(Object strategy, Class<?> cls) {
        synchronized (STATES) {
            State st = STATES.get(strategy);
            if (st == null) {
                st = new State();
                readCurve(strategy, cls, st);
                STATES.put(strategy, st);
            }
            return st;
        }
    }

    /**
     * Copies mLux/mBrightness out of the strategy so curveAt() can use them,
     * then removes flat runs from the copy.
     */
    private static void readCurve(Object strategy, Class<?> cls, State st) {
        float[] lux = readFloats(cls, strategy, "mLux");
        float[] bright = readFloats(cls, strategy, "mBrightness");
        if (lux == null || bright == null || lux.length != bright.length
                || lux.length < 2) {
            return; // Fields missing on this build: normalize() passes through.
        }
        st.lux = lux.clone();
        st.brightness = bright.clone();
        dePlateau(st.lux, st.brightness);
    }

    private static float[] readFloats(Class<?> cls, Object target, String name) {
        try {
            Field f = cls.getField(name);
            Object value = f.get(target);
            return value instanceof float[] ? (float[]) value : null;
        } catch (Throwable t) {
            return null;
        }
    }

    /**
     * Removes flat runs from a lux/brightness curve by interpolating across them
     * in log-lux space.
     *
     * <p>The stock curve on this device holds the same value from 180 to 1000 lux
     * (five equal control points), so mid-range ambient light produces no change
     * at all - the "it just hovers in the middle" symptom. Rescaling cannot fix
     * that, because equal inputs stay equal under any linear map; the plateau
     * itself has to be spread out.
     *
     * <p>Only strictly interior runs whose next value is higher are touched, so a
     * plateau at either end of the curve is left alone.
     */
    private static void dePlateau(float[] lux, float[] b) {
        final int n = b.length;
        int i = 1;
        while (i < n) {
            int j = i;
            while (j + 1 < n && Math.abs(b[j + 1] - b[i]) < 1e-6f) {
                j++;
            }
            if (j > i && j + 1 < n && b[j + 1] > b[i] + 1e-6f) {
                float y0 = b[i - 1];
                float y1 = b[j + 1];
                double x0 = Math.log10(1.0 + Math.max(0f, lux[i - 1]));
                double x1 = Math.log10(1.0 + Math.max(0f, lux[j + 1]));
                if (x1 > x0 && y1 > y0) {
                    for (int k = i; k <= j; k++) {
                        double x = Math.log10(1.0 + Math.max(0f, lux[k]));
                        double t = (x - x0) / (x1 - x0);
                        b[k] = (float) (y0 + (y1 - y0) * t);
                    }
                }
            }
            i = j + 1;
        }
    }

    private static Method findMethod(Class<?> cls, String name, Class<?>... params) {
        try {
            return cls.getMethod(name, params);
        } catch (Throwable t) {
            return null;
        }
    }

    private static Field findDeclaredField(Class<?> cls, String name) {
        try {
            Field field = cls.getDeclaredField(name);
            field.setAccessible(true);
            return field;
        } catch (Throwable t) {
            return null;
        }
    }

    private static Method findDeclaredMethod(Class<?> cls, String name, Class<?>... params) {
        try {
            Method method = cls.getDeclaredMethod(name, params);
            method.setAccessible(true);
            return method;
        } catch (Throwable t) {
            return null;
        }
    }

    private void hook(Method method, XposedInterface.Hooker hooker) {
        if (method == null) {
            return;
        }
        hook(method).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE).intercept(hooker);
    }

    private static float clamp(float v, float lo, float hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }
}
