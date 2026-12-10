package dev.pd2172f.batteryfix;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Map;
import java.util.WeakHashMap;

import io.github.libxposed.api.XposedInterface;
import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * PD2172F dual-cell battery info fix (libxposed API 101+).
 *
 * <p>On this device the health HAL reports the "full charge" field at the
 * <b>single-cell</b> scale (charge_full ≈ 1969 mAh) while the design capacity is
 * at the <b>pack</b> scale (charge_full_design ≈ 4150 mAh, though the official
 * design capacity is 4700 mAh). AOSP compares the two directly, so Settings
 * shows "design 4150 mAh / maximum 1969 mAh (47%)". The stock vivo UI avoids
 * this by reading its own fuel-gauge nodes; the GSI's AOSP UI does not.
 *
 * <p>We hook {@code BatteryService.update(HealthInfo)} once. The HealthInfo
 * passed in is stored as {@code mHealthInfo} and feeds every downstream
 * consumer (dumpsys battery, the sticky ACTION_BATTERY_CHANGED extras, the
 * Settings battery-info screen, and batterystats' learned capacity). Before the
 * original runs we:
 * <ul>
 *   <li>double {@code batteryFullChargeUah} to the pack scale (~3938 mAh), the
 *       <b>current maximum</b> capacity after wear;</li>
 *   <li>set {@code batteryFullChargeDesignCapacityUah} from the official
 *       power-profile value (4700 mAh, read dynamically), the <b>factory design</b>
 *       capacity.</li>
 * </ul>
 * Settings then shows both figures together: design 4700 mAh / maximum 3938
 * mAh (84%) — the percentage reflects real wear rather than a misleading 47%.
 *
 * <p>Deliberately left untouched:
 * <ul>
 *   <li>{@code batteryLevel} (95%) — comes from the HAL, independent of capacity.</li>
 *   <li>{@code batteryChargeCounterUah} — keeps "1665 mAh remaining" consistent
 *       with the percentage.</li>
 *   <li>{@code batteryVoltageMillivolts} — the HAL already reports the
 *       single-cell voltage (4291 mV); doubling would show 8.58 V, which is
 *       wrong for the UI.</li>
 * </ul>
 *
 * <p>The hook is idempotent: we remember the last value we wrote per HealthInfo
 * object so repeated HAL updates do not compound the multiplication. Access to
 * the hidden HealthInfo fields uses reflection, which Vector 2.2 permits (the
 * sibling brightness module already writes hidden fields this way).
 */
public class BatteryFix extends XposedModule {
    private static final String TAG = "BatteryFix";

    // android.util.Log priorities, as ints (no android.jar at build time).
    private static final int LOG_INFO = 4;
    private static final int LOG_WARN = 5;
    private static final int LOG_ERROR = 6;

    private static final String BATTERY_SERVICE_CLASS = "com.android.server.BatteryService";
    private static final String HEALTH_INFO_CLASS = "android.hardware.health.HealthInfo";
    private static final String POWER_PROFILE_CLASS = "com.android.internal.os.PowerProfile";
    private static final String FULL_CHARGE_FIELD = "batteryFullChargeUah";
    private static final String DESIGN_CAPACITY_FIELD = "batteryFullChargeDesignCapacityUah";
    private static final String CONTEXT_FIELD = "mContext";

    /** Scaling factor from the single-cell full charge to the pack full charge. */
    private static final int CELLS = 2;

    /**
     * Official factory design capacity in µAh, used only if the power-profile
     * value cannot be read. iQOO 9 Pro (PD2172F) is specified at 4700 mAh.
     */
    private static final int DESIGN_CAPACITY_FALLBACK_UA_H = 4700 * 1000;

    /** System-server classloader, used to resolve HealthInfo / PowerProfile. */
    private volatile ClassLoader serverLoader;

    /** Cached reflected fields, resolved lazily on first callback. */
    private volatile Field fullChargeField;
    private volatile Field designField;

    /** Cached official design capacity in µAh, read from PowerProfile once. */
    private volatile int designCapacityUah = -1;

    /**
     * Last values we wrote, per HealthInfo object. HAL updates reuse the object;
     * if a field still equals what we wrote, the HAL did not refresh it and we
     * skip, avoiding compounding. Weak maps avoid pinning objects.
     */
    private static final Map<Object, Integer> LAST_FULL = new WeakHashMap<>();
    private static final Map<Object, Integer> LAST_DESIGN = new WeakHashMap<>();

    @Override
    public void onSystemServerStarting(XposedModuleInterface.SystemServerStartingParam param) {
        try {
            ClassLoader loader = param.getClassLoader();
            serverLoader = loader;
            Class<?> service = Class.forName(BATTERY_SERVICE_CLASS, false, loader);
            Method update = findUpdate(service);
            if (update == null) {
                log(LOG_ERROR, TAG, "BatteryService.update not found; module inactive");
                return;
            }
            hook(update, chain -> {
                Object healthInfo = chain.getArg(0);
                if (healthInfo != null) {
                    fixHealthInfo(chain.getThisObject(), healthInfo);
                }
                return chain.proceed();
            });
            log(LOG_INFO, TAG, "hooked BatteryService.update");
        } catch (Throwable t) {
            log(LOG_ERROR, TAG, "hook failed: " + t);
        }
    }

    /**
     * Rewrites the two capacity fields on the HealthInfo before the original
     * update() stores it as mHealthInfo:
     * <ul>
     *   <li>full charge ×2 → the pack's current maximum capacity;</li>
     *   <li>design capacity → the official 4700 mAh from PowerProfile.</li>
     * </ul>
     * level, charge counter and voltage are left untouched.
     */
    private void fixHealthInfo(Object batteryService, Object healthInfo) {
        Field full = resolveField(FULL_CHARGE_FIELD, fullChargeField);
        if (full == null) {
            return;
        }
        fullChargeField = full;
        Field design = resolveField(DESIGN_CAPACITY_FIELD, designField);
        if (design != null) {
            designField = design;
        }

        int designUah = designCapacity(batteryService);
        synchronized (LAST_FULL) {
            try {
                // Design capacity: set the official pack value. HAL rarely changes
                // it; skip when it already equals what we wrote.
                if (design != null && designUah > 0) {
                    int current = design.getInt(healthInfo);
                    Integer last = LAST_DESIGN.get(healthInfo);
                    if (current != designUah && (last == null || last != current)) {
                        design.setInt(healthInfo, designUah);
                        LAST_DESIGN.put(healthInfo, designUah);
                    }
                }

                // Full charge: double the single-cell value to the pack scale.
                int value = full.getInt(healthInfo);
                if (value <= 0) {
                    return;
                }
                Integer last = LAST_FULL.get(healthInfo);
                if (last != null && last == value) {
                    return; // HAL did not refresh; already scaled this value
                }
                int scaled = value * CELLS;
                full.setInt(healthInfo, scaled);
                LAST_FULL.put(healthInfo, scaled);
                log(LOG_INFO, TAG, "full " + value + " -> " + scaled
                        + " uAh, design " + designUah + " uAh");
            } catch (Throwable t) {
                log(LOG_WARN, TAG, "scale failed: " + t);
            }
        }
    }

    private Field resolveField(String name, Field cached) {
        if (cached != null) {
            return cached;
        }
        synchronized (this) {
            if (cached != null) {
                return cached;
            }
            try {
                Class<?> cls = Class.forName(HEALTH_INFO_CLASS, false, serverLoader);
                Field f = cls.getDeclaredField(name);
                f.setAccessible(true);
                return f;
            } catch (Throwable t) {
                log(LOG_ERROR, TAG, "cannot resolve " + name + ": " + t);
                return null;
            }
        }
    }

    /**
     * Reads the official design capacity from PowerProfile (RRO-overlaid to
     * 4700 mAh by gsi-adapt). Falls back to the documented 4700 mAh constant if
     * reflection fails. Cached after the first successful read.
     */
    private int designCapacity(Object batteryService) {
        int cached = designCapacityUah;
        if (cached > 0) {
            return cached;
        }
        synchronized (this) {
            cached = designCapacityUah;
            if (cached > 0) {
                return cached;
            }
            int result = DESIGN_CAPACITY_FALLBACK_UA_H;
            try {
                Class<?> ppClass = Class.forName(POWER_PROFILE_CLASS, false, serverLoader);
                Object context = batteryContext(batteryService);
                Object pp = null;
                if (context != null) {
                    for (java.lang.reflect.Constructor<?> ctor : ppClass.getConstructors()) {
                        if (ctor.getParameterTypes().length == 1) {
                            try {
                                pp = ctor.newInstance(context);
                                break;
                            } catch (Throwable ignored) {
                                // try the next constructor
                            }
                        }
                    }
                }
                if (pp == null) {
                    pp = ppClass.getConstructor().newInstance();
                }
                Method getCapacity = ppClass.getMethod("getBatteryCapacity");
                double mah = (Double) getCapacity.invoke(pp);
                if (mah > 1000 && mah < 100000) {
                    result = (int) Math.round(mah * 1000);
                } else {
                    log(LOG_WARN, TAG, "PowerProfile capacity=" + mah
                            + " mAh, using official fallback");
                }
            } catch (Throwable t) {
                log(LOG_WARN, TAG, "PowerProfile capacity unavailable, using fallback: " + t);
            }
            designCapacityUah = result;
            log(LOG_INFO, TAG, "design capacity = " + result + " uAh");
            return result;
        }
    }

    private Object batteryContext(Object batteryService) {
        try {
            Class<?> cls = Class.forName(BATTERY_SERVICE_CLASS, false, serverLoader);
            Field f = cls.getDeclaredField(CONTEXT_FIELD);
            f.setAccessible(true);
            return f.get(batteryService);
        } catch (Throwable t) {
            return null;
        }
    }

    /**
     * Finds the single-arg {@code update(HealthInfo)} method by name. We cannot
     * reference HealthInfo at compile time (it lives in services.jar on-device),
     * so match on method name and arity instead of a typed signature.
     */
    private static Method findUpdate(Class<?> cls) {
        for (Method m : cls.getDeclaredMethods()) {
            if (m.getName().equals("update") && m.getParameterTypes().length == 1) {
                return m;
            }
        }
        return null;
    }

    private void hook(Method method, XposedInterface.Hooker hooker) {
        if (method == null) {
            return;
        }
        hook(method).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE).intercept(hooker);
    }
}
