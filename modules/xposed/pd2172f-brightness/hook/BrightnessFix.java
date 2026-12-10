import java.lang.reflect.Method;
import java.util.Map;
import java.util.WeakHashMap;

import de.robv.android.xposed.IXposedHookLoadPackage;
import de.robv.android.xposed.XC_MethodHook;
import de.robv.android.xposed.XC_MethodReplacement;
import de.robv.android.xposed.XposedBridge;
import de.robv.android.xposed.XposedHelpers;
import de.robv.android.xposed.callbacks.XC_LoadPackage;

/**
 * PD2172F GSI automatic brightness fix.
 *
 * On the GSI the auto-brightness curve ends at 10000 lux (the stock firmware
 * curve). When the user drags the slider while the ambient light is beyond
 * the curve, BrightnessMappingStrategy.insertControlPoint() appends a
 * low-brightness anchor and smoothCurve() clamps everything below 10000 lux
 * to it; the spline then stays mid-range even in strong light until the
 * screen turns off.
 *
 * Instead of inserting control points, this hook turns each user adjustment
 * into one global gain factor per strategy instance:
 *
 *   addUserDataPoint(lux, brightness)  ->  factor = brightness / curve(lux)
 *   getBrightness(lux)                 ->  clamp(curve(lux) * factor)
 *   clearUserDataPoints()              ->  factor = 1.0
 *
 * The curve keeps its shape, so the display can still reach full brightness
 * in strong light and the minimum in the dark, whatever the adjustment was.
 * clearUserDataPoints() resets the factor, which covers toggling auto
 * brightness and screen off/on; strategies are recreated on configuration
 * changes, and a fresh instance starts with factor 1.0.
 *
 * Verified against the Android 15 AOSP sources: BrightnessMappingStrategy is
 * abstract with the three public methods above, and every concrete subclass
 * inherits them unmodified.
 */
public class BrightnessFix implements IXposedHookLoadPackage {
    private static final String TAG = "BrightnessFix";

    // Allow enough range for deliberate darkening/brightening, but bound the
    // damage if the curve lookup returns something tiny or zero.
    private static final float FACTOR_MIN = 0.05f;
    private static final float FACTOR_MAX = 3.0f;

    // Per-instance gain. Strategies are short-lived objects, so a WeakHashMap
    // keeps instances from leaking; a fresh instance maps to factor 1.0.
    private static final Map<Object, float[]> FACTORS = new WeakHashMap<>();

    @Override
    public void handleLoadPackage(XC_LoadPackage.LoadPackageParam lpp) {
        // Vector reports system_server as package "android".
        if (!"android".equals(lpp.packageName)) {
            return;
        }
        hookStrategyClass("com.android.server.display.BrightnessMappingStrategy");
    }

    private static float getFactor(Object strategy) {
        synchronized (FACTORS) {
            float[] v = FACTORS.get(strategy);
            return v == null ? 1.0f : v[0];
        }
    }

    private static void setFactor(Object strategy, float value) {
        synchronized (FACTORS) {
            FACTORS.put(strategy, new float[]{value});
        }
    }

    private static void hookStrategyClass(String className) {
        Class<?> cls = XposedHelpers.findClass(className, null);

        // addUserDataPoint(float lux, float brightness): record the gain
        // instead of inserting a control point that flattens the curve.
        // Replacing the method also skips the short-term model bookkeeping.
        XposedHelpers.findAndHookMethod(cls, "addUserDataPoint",
                float.class, float.class, new XC_MethodReplacement() {
                    @Override
                    protected Object replaceHookedMethod(MethodHookParam param) {
                        float lux = (Float) param.args[0];
                        float brightness = (Float) param.args[1];
                        float curve = -1f;
                        try {
                            Method get = cls.getMethod("getBrightness", float.class);
                            curve = (Float) XposedBridge.invokeOriginalMethod(
                                    get, param.thisObject, new Object[]{lux});
                        } catch (Throwable t) {
                            XposedBridge.log("[" + TAG + "] curve lookup failed: " + t);
                        }
                        float factor = 1.0f;
                        if (curve > 0f && brightness > 0f) {
                            factor = clamp(brightness / curve);
                        }
                        setFactor(param.thisObject, factor);
                        XposedBridge.log("[" + TAG + "] factor=" + factor
                                + " (lux=" + lux + " user=" + brightness
                                + " curve=" + curve + ")");
                        return null;
                    }
                });

        // getBrightness(float lux): apply the recorded gain to the curve.
        XposedHelpers.findAndHookMethod(cls, "getBrightness",
                float.class, new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        float factor = getFactor(param.thisObject);
                        if (factor == 1.0f) {
                            return;
                        }
                        float result = (Float) param.getResult();
                        param.setResult(clamp(result * factor));
                    }
                });

        // clearUserDataPoints(): the caller wants the stock curve back; the
        // original method already resets the internal state, we only reset
        // our gain. Screen off/on and toggling auto brightness both reach
        // this path.
        XposedHelpers.findAndHookMethod(cls, "clearUserDataPoints",
                new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        if (getFactor(param.thisObject) != 1.0f) {
                            setFactor(param.thisObject, 1.0f);
                            XposedBridge.log("[" + TAG + "] factor reset");
                        }
                    }
                });

        XposedBridge.log("[" + TAG + "] hooked " + className);
    }

    private static float clamp(float v) {
        return v < FACTOR_MIN ? FACTOR_MIN : (v > FACTOR_MAX ? FACTOR_MAX : v);
    }
}
