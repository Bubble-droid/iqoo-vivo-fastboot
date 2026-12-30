package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.freeformfix.pd2172f;

import java.lang.reflect.Field;
import java.lang.reflect.Method;

import io.github.libxposed.api.XposedInterface;
import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * PD2172F GSI freeform window smoothness fix (libxposed API 101+).
 *
 * <p>The GSI services.jar still contains the old TextureView-based freeform
 * server, which predates upstream LMOFreeform's SurfaceView/BLAST rewrite.
 * Its {@code FreeformWindow.measureScale()} sizes the virtual display from the
 * physical panel:
 *
 * <pre>
 *   host view    = 756 x 960 px
 *   scale        = min(1080/756, 2400/960) = 1.42857
 *   virtual disp = 1080 x 1371 px @ 440 dpi (2.04x the pixels)
 * </pre>
 *
 * The virtual display renders at 1080x1371, then TextureView copies and scales
 * every frame down to 756x960. Under swipes the producer stalls in
 * dequeueBuffer and both the app layer and the system_server host layer jank.
 *
 * <p>The module hooks {@code measureScale()} after the original calculation and
 * makes the virtual display match the host view pixel-for-pixel:
 * {@code freeformWidth/Height = width/height}, {@code scale = 1}, and
 * {@code densityDpi = baseDensity / originalScale}, where {@code baseDensity}
 * is the physical display density from {@code defaultDisplayInfo.densityDpi}
 * (440 dpi). The dp viewport and apparent UI scale stay identical to stock,
 * touch mapping stays correct through {@code scale = 1}, and the 2.04x
 * render/composite/scale work disappears.
 *
 * <p>The density must always be derived from the physical display density and
 * the <em>original</em> scale returned by {@code measureScale()}, never from
 * the config's current density: {@code ScaleTouchListener} calls
 * {@code measureScale()} on every resize, and {@code FreeformConfig} instances
 * can be recreated with an inherited density. Dividing an already-scaled
 * density by the scale again would shrink the UI exponentially on resize.
 *
 * <p>All Android classes are accessed by reflection because the module is
 * compiled offline without android.jar. Only the libxposed API is referenced
 * at compile time.
 */
public class FreeformFix extends XposedModule {
    private static final String TAG = "FreeformFix";

    // android.util.Log priorities, as ints (no android.jar at build time).
    private static final int LOG_INFO = 4;
    private static final int LOG_ERROR = 6;

    private static final String FREEFORM_WINDOW_CLASS =
            "com.libremobileos.freeform.server.ui.FreeformWindow";
    private static final String FREEFORM_CONFIG_CLASS =
            "com.libremobileos.freeform.server.ui.FreeformConfig";

    private static boolean sHooked;

    private static Field sWindowConfigField;
    private static Field sContextField;
    private static Field sScaleField;
    private static Field sFreeformWidthField;
    private static Field sFreeformHeightField;
    private static Field sWidthField;
    private static Field sHeightField;
    private static Field sDensityField;
    private static boolean sLoggedFirst;

    @Override
    public void onSystemServerStarting(XposedModuleInterface.SystemServerStartingParam param) {
        try {
            synchronized (FreeformFix.class) {
                if (sHooked) {
                    return;
                }
                ClassLoader loader = param.getClassLoader();
                Class<?> windowClass = Class.forName(FREEFORM_WINDOW_CLASS, false, loader);
                Class<?> configClass = Class.forName(FREEFORM_CONFIG_CLASS, false, loader);
                Method measureScale = windowClass.getDeclaredMethod("measureScale");
                resolveFields(windowClass, configClass);
                hook(measureScale)
                        .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                        .intercept(chain -> {
                            Object result = chain.proceed();
                            try {
                                applyHostResolution(chain.getThisObject());
                            } catch (Throwable t) {
                                log(LOG_ERROR, TAG, "measureScale hook failed: " + t);
                            }
                            return result;
                        });
                sHooked = true;
                log(LOG_INFO, TAG, "hooked FreeformWindow.measureScale");
            }
        } catch (Throwable t) {
            log(LOG_ERROR, TAG, "hook failed: " + t);
        }
    }

    private static void resolveFields(Class<?> windowClass, Class<?> configClass)
            throws NoSuchFieldException {
        sWindowConfigField = accessible(windowClass.getDeclaredField("freeformConfig"));
        sContextField = accessible(windowClass.getDeclaredField("context"));
        sScaleField = accessible(configClass.getDeclaredField("scale"));
        sFreeformWidthField = accessible(configClass.getDeclaredField("freeformWidth"));
        sFreeformHeightField = accessible(configClass.getDeclaredField("freeformHeight"));
        sWidthField = accessible(configClass.getDeclaredField("width"));
        sHeightField = accessible(configClass.getDeclaredField("height"));
        sDensityField = accessible(configClass.getDeclaredField("densityDpi"));
    }

    private static Field accessible(Field field) {
        field.setAccessible(true);
        return field;
    }

    private void applyHostResolution(Object window) throws IllegalAccessException {
        if (window == null) {
            return;
        }
        Object config = sWindowConfigField.get(window);
        if (config == null) {
            return;
        }
        float originalScale = sScaleField.getFloat(config);
        if (!(originalScale > 0f) || Float.isNaN(originalScale)) {
            return;
        }
        int width = sWidthField.getInt(config);
        int height = sHeightField.getInt(config);
        if (width <= 0 || height <= 0) {
            return;
        }

        int baseDensity = physicalDensity(window);
        if (baseDensity <= 0) {
            return;
        }
        int density = Math.max(1, Math.round(baseDensity / originalScale));
        sFreeformWidthField.setInt(config, width);
        sFreeformHeightField.setInt(config, height);
        sDensityField.setInt(config, density);
        sScaleField.setFloat(config, 1f);

        if (!sLoggedFirst) {
            sLoggedFirst = true;
            log(LOG_INFO, TAG, "freeform " + width + "x" + height + " @" + density + "dpi"
                    + " (base " + baseDensity + ", was " + Math.round(width * originalScale)
                    + "x" + Math.round(height * originalScale) + " scale " + originalScale + ")");
        }
    }

    private int physicalDensity(Object window) throws IllegalAccessException {
        Object context = sContextField.get(window);
        if (context != null) {
            try {
                Object resources = context.getClass().getMethod("getResources").invoke(context);
                Object metrics = resources.getClass().getMethod("getDisplayMetrics").invoke(resources);
                Field densityField = metrics.getClass().getDeclaredField("densityDpi");
                densityField.setAccessible(true);
                return densityField.getInt(metrics);
            } catch (ReflectiveOperationException ignored) {
                // Fall through to config density.
            }
        }
        Object config = sWindowConfigField.get(window);
        return config == null ? 0 : sDensityField.getInt(config);
    }
}
