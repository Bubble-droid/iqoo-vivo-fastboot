package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.flashlightfix.pd2172f;

import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import io.github.libxposed.api.XposedInterface;

/**
 * SystemUI hooks: expose 10 brightness levels in the QS flashlight, route
 * on/off/level through the bridge settings, and keep the new repository and
 * legacy controller in sync. Also observes external settings changes coming
 * from the system_server power long press.
 */
final class FlashlightSystemUiHooks {
    private static final String CONTROLLER =
            "com.android.systemui.statusbar.policy.FlashlightControllerImpl";
    private static final String REPOSITORY =
            "com.android.systemui.flashlight.data.repository.FlashlightRepositoryImpl";
    private static final String DIALOG_LISTENER =
            "com.android.systemui.qs.tiles.dialog.FlashlightDialogDelegate$onCreate$2";
    private static final String REPO_CALLBACK =
            "com.android.systemui.flashlight.data.repository."
                    + "FlashlightRepositoryImpl$_state$1$callbackFromSystem$1";
    private static final String MODEL_LEVEL =
            "com.android.systemui.flashlight.shared.model.FlashlightModel$Available$Level";
    private static final String TORCH_CALLBACK =
            "android.hardware.camera2.CameraManager$TorchCallback";
    private static final String CAMERA_CHARACTERISTICS =
            "android.hardware.camera2.CameraCharacteristics";
    private static final String CHARACTERISTICS_KEY =
            "android.hardware.camera2.CameraCharacteristics$Key";

    private static volatile boolean sSystemUiInstalled;
    private static volatile boolean sControllerHooked;
    private static volatile boolean sDialogHooked;
    private static volatile boolean sRepoHooked;
    private static volatile boolean sObserverRegistered;
    private static volatile FlashlightSettingsObserver sSettingsObserver;

    private FlashlightSystemUiHooks() {
    }

    static void install(XposedInterface xposed, ClassLoader cl) {
        if (sSystemUiInstalled) return;
        try {
            installCameraCharacteristics(xposed, cl);
            installCameraManager(xposed, cl);
            installRepository(xposed, cl);
            installController(xposed, cl);
            installDialog(xposed, cl);
            sSystemUiInstalled = true;
            FlashlightCore.log("SystemUI hooks installed");
        } catch (Throwable t) {
            FlashlightCore.log("install: " + t);
        }
    }

    static void ensureSettingsObserver(ClassLoader cl) {
        if (sObserverRegistered) return;
        synchronized (FlashlightCore.sLock) {
            if (sObserverRegistered) return;
            Object ctx = FlashlightCore.currentContext(cl);
            Object cr = FlashlightCore.contentResolver(ctx);
            if (cr == null) return;
            try {
                FlashlightSettingsObserver observer = new FlashlightSettingsObserver(cl);
                Class<?> crClass = Class.forName("android.content.ContentResolver", false, cl);
                Class<?> uriClass = Class.forName("android.net.Uri", false, cl);
                Class<?> observerClass =
                        Class.forName("android.database.ContentObserver", false, cl);
                Method register = crClass.getMethod("registerContentObserver",
                        uriClass, boolean.class, observerClass);
                Class<?> secure = Class.forName(FlashlightCore.SETTINGS_SECURE, false, cl);
                Object enabledUri = secure.getMethod("getUriFor", String.class)
                        .invoke(null, FlashlightCore.SETTING_ENABLED);
                register.invoke(cr, enabledUri, false, observer);
                Class<?> system = Class.forName(FlashlightCore.SETTINGS_SYSTEM, false, cl);
                Object brightnessUri = system.getMethod("getUriFor", String.class)
                        .invoke(null, FlashlightCore.SETTING_BRIGHTNESS);
                register.invoke(cr, brightnessUri, false, observer);
                sSettingsObserver = observer;
                sObserverRegistered = true;
                FlashlightCore.log("settings observer registered");
            } catch (Throwable t) {
                FlashlightCore.log("ensureSettingsObserver: " + t);
            }
        }
    }

    /** Apply changes written by system_server (screen-off power long press). */
    static void onExternalSettingsChanged(ClassLoader cl) {
        Object cr = FlashlightCore.contentResolver(FlashlightCore.currentContext(cl));
        if (cr == null) return;
        int lvl = FlashlightCore.clampLevel(Math.round(
                FlashlightCore.getBrightness(cl, cr) * FlashlightCore.MAX_LEVEL));
        boolean on = FlashlightCore.getEnabled(cl, cr) == 1;
        synchronized (FlashlightCore.sLock) {
            if (FlashlightCore.sStateLoaded
                    && on == FlashlightCore.sEnabled
                    && lvl == FlashlightCore.sLevel) {
                return;
            }
            FlashlightCore.sEnabled = on;
            FlashlightCore.sLevel = lvl;
            FlashlightCore.sStateLoaded = true;
        }
        FlashlightCore.log("external settings on=" + on + " level=" + lvl);
        FlashlightCore.setRepoDefaultLevel(lvl);
        notifyRepo(on, lvl);
        syncLegacyController(cl, on, lvl);
    }

    private static void patchLoadedInfo(ClassLoader cl, Object repo) {
        try {
            Object flow = FlashlightCore.field(repo, "flashlightInfo");
            if (flow == null) return;
            Object info = FlashlightCore.call(flow, "getValue", new Class<?>[0]);
            if (info == null
                    || !info.getClass().getName().endsWith("$LoadedSuccessfully")) {
                FlashlightCore.log("patchLoadedInfo: unexpected " + info);
                return;
            }
            FlashlightCore.setField(info, "defaultLevel",
                    Integer.valueOf(FlashlightCore.DEFAULT_LEVEL));
            FlashlightCore.setField(info, "maxLevel",
                    Integer.valueOf(FlashlightCore.MAX_LEVEL));
            FlashlightCore.setField(info, "hasAdjustableLevels", Boolean.TRUE);
            // Bounce through Initial so the derived state flow restarts with the
            // patched info even when StateFlow deduplicates equal values.
            Class<?> initialCls = Class.forName(
                    "com.android.systemui.flashlight.data.repository."
                            + "FlashlightRepositoryImpl$FlashlightInfo$Supported$Initial",
                    false, cl);
            Object initial = initialCls.getField("INSTANCE").get(null);
            FlashlightCore.call(flow, "setValue", new Class<?>[]{Object.class}, initial);
            FlashlightCore.call(flow, "setValue", new Class<?>[]{Object.class}, info);
            FlashlightCore.log("patched flashlightInfo max=" + FlashlightCore.MAX_LEVEL
                    + " default=" + FlashlightCore.DEFAULT_LEVEL);
        } catch (Throwable t) {
            FlashlightCore.log("patchLoadedInfo: " + t);
        }
    }

    private static Object levelModel(ClassLoader cl, int level, int max, boolean enabled) {
        try {
            Class<?> cls = Class.forName(MODEL_LEVEL, false, cl);
            return cls.getConstructor(int.class, int.class, boolean.class)
                    .newInstance(FlashlightCore.clampLevel(level), max, enabled);
        } catch (Throwable t) {
            FlashlightCore.log("levelModel: " + t);
            return null;
        }
    }

    private static void emitState(Object cb, Object model) {
        if (cb == null || model == null) return;
        Object scope = FlashlightCore.field(cb, "$$this$conflatedCallbackFlow");
        if (scope == null) {
            FlashlightCore.log("emitState: no producer scope");
            return;
        }
        try {
            for (Method m : scope.getClass().getMethods()) {
                if (!m.getName().startsWith("trySend")) continue;
                if (m.getParameterTypes().length != 1) continue;
                try {
                    m.invoke(scope, model);
                } catch (IllegalAccessException e) {
                    m.setAccessible(true);
                    m.invoke(scope, model);
                }
                return;
            }
            FlashlightCore.log("emitState: no trySend on " + scope.getClass().getName());
        } catch (Throwable t) {
            FlashlightCore.log("emitState: " + t);
        }
    }

    private static boolean isRepoCamera(Object cb, String cameraId) {
        try {
            Object repo = FlashlightCore.field(cb, "this$0");
            if (repo == null) return false;
            Object flow = FlashlightCore.field(repo, "flashlightInfo");
            if (flow == null) return false;
            Object info = FlashlightCore.call(flow, "getValue", new Class<?>[0]);
            if (info == null
                    || !info.getClass().getName().endsWith("$LoadedSuccessfully")) {
                return false;
            }
            return cameraId != null
                    && cameraId.equals(FlashlightCore.field(info, "cameraId"));
        } catch (Throwable t) {
            FlashlightCore.log("isRepoCamera: " + t);
            return false;
        }
    }

    private static boolean captureRepoCallback(ClassLoader cl, Object cb) {
        if (cb == null) return false;
        boolean added = false;
        synchronized (FlashlightCore.sLock) {
            if (!FlashlightCore.sRepoCallbacks.contains(cb)) {
                FlashlightCore.sRepoCallbacks.clear();
                FlashlightCore.sRepoCallbacks.add(cb);
                added = true;
            }
        }
        Object repo = FlashlightCore.field(cb, "this$0");
        if (repo != null) FlashlightCore.sRepo = repo;
        FlashlightCore.ensureStateLoaded(cl);
        ensureSettingsObserver(cl);
        if (added) {
            boolean on;
            int lvl;
            synchronized (FlashlightCore.sLock) {
                on = FlashlightCore.sEnabled;
                lvl = FlashlightCore.sLevel;
            }
            FlashlightCore.log("repo callback captured on=" + on + " level=" + lvl);
            // Re-announce the authoritative state after SystemUI restarts.
            dispatchCallback(cb, on, lvl);
        }
        return added;
    }

    private static void dispatchCallback(Object cb, boolean on, int level) {
        try {
            if (on) {
                Method m = cb.getClass().getMethod(
                        "onTorchStrengthLevelChanged", String.class, int.class);
                m.invoke(cb, "0", level);
            } else {
                FlashlightCore.setRepoDefaultLevel(level);
                Method m = cb.getClass().getMethod(
                        "onTorchModeChanged", String.class, boolean.class);
                m.invoke(cb, "0", false);
            }
        } catch (Throwable t) {
            FlashlightCore.log("dispatchCallback: " + t);
        }
    }

    private static void notifyRepo(boolean on, int level) {
        List<Object> callbacks;
        synchronized (FlashlightCore.sLock) {
            if (FlashlightCore.sRepoCallbacks.isEmpty()) return;
            callbacks = new ArrayList<>(FlashlightCore.sRepoCallbacks);
        }
        for (Object cb : callbacks) {
            dispatchCallback(cb, on, level);
        }
    }

    private static void prepare(Object controller) {
        Object camId = FlashlightCore.field(controller, "mCameraId");
        if (camId instanceof AtomicReference && ((AtomicReference<?>) camId).get() == null) {
            ((AtomicReference<Object>) camId).set("0");
        }
        FlashlightCore.setField(controller, "mMaxLevel", FlashlightCore.MAX_LEVEL);
        FlashlightCore.setField(controller, "mDefaultLevel", FlashlightCore.DEFAULT_LEVEL);
        FlashlightCore.setField(controller, "mStrengthControlSupported", true);
        FlashlightCore.setField(controller, "mTorchAvailable", true);
    }

    private static void dispatch(Object controller, boolean on, int level) {
        try {
            Method m = controller.getClass().getDeclaredMethod(
                    "dispatchListeners", int.class, boolean.class);
            m.setAccessible(true);
            m.invoke(controller, 1, on);
        } catch (Throwable t) {
            FlashlightCore.log("dispatchListeners: " + t);
        }
        try {
            Method m = controller.getClass().getDeclaredMethod(
                    "dispatchStrengthChanged", int.class);
            m.setAccessible(true);
            m.invoke(controller, FlashlightCore.clampLevel(level));
        } catch (Throwable t) {
            FlashlightCore.log("dispatchStrengthChanged: " + t);
        }
    }

    private static void syncLegacyController(ClassLoader cl, boolean on, int level) {
        Object controller = FlashlightCore.sController;
        if (controller == null) return;
        try {
            prepare(controller);
            FlashlightCore.setField(controller, "mCurrentLevel", level);
            FlashlightCore.setField(controller, "mFlashlightEnabled", on);
            dispatch(controller, on, level);
        } catch (Throwable t) {
            FlashlightCore.log("syncLegacyController: " + t);
        }
    }

    /** Drive torch state through the bridge and update SystemUI's own UI state. */
    private static void apply(ClassLoader cl, Object controller, boolean on, int level) {
        FlashlightCore.sController = controller;
        Object ctx = FlashlightCore.field(controller, "mContext");
        if (ctx != null) FlashlightCore.sAppContext = ctx;
        try {
            prepare(controller);
            int lvl = FlashlightCore.clampLevel(level);
            if (on) {
                FlashlightCore.setField(controller, "mCurrentLevel", lvl);
            }
            FlashlightCore.setField(controller, "mFlashlightEnabled", on);
            synchronized (FlashlightCore.sLock) {
                FlashlightCore.sLevel = lvl;
                FlashlightCore.sEnabled = on;
                FlashlightCore.sStateLoaded = true;
            }
            ensureSettingsObserver(cl);
            FlashlightCore.writeBridge(cl, ctx, on, lvl);
            dispatch(controller, on, lvl);
            FlashlightCore.setRepoDefaultLevel(lvl);
            notifyRepo(on, lvl);
        } catch (Throwable t) {
            FlashlightCore.log("apply: " + t);
        }
    }

    private static void applyEnabled(ClassLoader cl, boolean on) {
        FlashlightCore.ensureStateLoaded(cl);
        int lvl;
        synchronized (FlashlightCore.sLock) {
            FlashlightCore.sEnabled = on;
            lvl = FlashlightCore.sLevel;
        }
        ensureSettingsObserver(cl);
        FlashlightCore.writeBridge(cl, FlashlightCore.currentContext(cl), on, lvl);
        FlashlightCore.setRepoDefaultLevel(lvl);
        notifyRepo(on, lvl);
        syncLegacyController(cl, on, lvl);
        FlashlightCore.log("applyEnabled on=" + on + " level=" + lvl);
    }

    private static void applyLevel(ClassLoader cl, int level, boolean persist) {
        int lvl = FlashlightCore.clampLevel(level);
        synchronized (FlashlightCore.sLock) {
            FlashlightCore.sLevel = lvl;
            FlashlightCore.sEnabled = true;
            FlashlightCore.sStateLoaded = true;
        }
        ensureSettingsObserver(cl);
        FlashlightCore.writeBridge(cl, FlashlightCore.currentContext(cl), true, lvl);
        FlashlightCore.setRepoDefaultLevel(lvl);
        notifyRepo(true, lvl);
        syncLegacyController(cl, true, lvl);
        FlashlightCore.log("applyLevel level=" + lvl + " persist=" + persist);
    }

    private static void installCameraCharacteristics(XposedInterface xposed, ClassLoader cl) {
        try {
            Class<?> cc = cl.loadClass(CAMERA_CHARACTERISTICS);
            Class<?> key = cl.loadClass(CHARACTERISTICS_KEY);
            Object maxKey = cc.getField("FLASH_INFO_STRENGTH_MAXIMUM_LEVEL").get(null);
            Object defaultKey = cc.getField("FLASH_INFO_STRENGTH_DEFAULT_LEVEL").get(null);
            final AtomicInteger logged = new AtomicInteger();
            xposed.hook(cc.getDeclaredMethod("get", key))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object k = chain.getArg(0);
                        if (logged.incrementAndGet() <= 12) {
                            String caller = "?";
                            for (StackTraceElement e : Thread.currentThread().getStackTrace()) {
                                if (e.getClassName().contains("systemui.flashlight")
                                        || e.getClassName().contains("FlashlightControllerImpl")) {
                                    caller = e.getClassName() + "." + e.getMethodName();
                                    break;
                                }
                            }
                            FlashlightCore.log("CameraCharacteristics.get key=" + k
                                    + " maxMatch=" + (k == maxKey)
                                    + " defMatch=" + (k == defaultKey)
                                    + " caller=" + caller);
                        }
                        if (k == maxKey) return Integer.valueOf(FlashlightCore.MAX_LEVEL);
                        if (k == defaultKey) return Integer.valueOf(FlashlightCore.DEFAULT_LEVEL);
                        return chain.proceed();
                    });
            FlashlightCore.log("CameraCharacteristics flash level hooks installed");
        } catch (Throwable t) {
            FlashlightCore.log("installCameraCharacteristics: " + t);
        }
    }

    private static void installRepository(XposedInterface xposed, ClassLoader cl) {
        if (sRepoHooked) return;
        try {
            Class<?> repo = cl.loadClass(REPOSITORY);
            xposed.hook(repo.getDeclaredMethod("start"))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        FlashlightCore.log("FlashlightRepositoryImpl.start");
                        Object r = chain.proceed();
                        ensureSettingsObserver(cl);
                        FlashlightCore.log("FlashlightRepositoryImpl.start done supports="
                                + FlashlightCore.boolField(chain.getThisObject(),
                                        "_deviceSupportsFlashlight"));
                        return r;
                    });
            xposed.hook(repo.getDeclaredMethod("loadFlashlightInfo",
                    Class.forName("kotlin.coroutines.jvm.internal.ContinuationImpl", false, cl)))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        FlashlightCore.log("loadFlashlightInfo enter");
                        Object r = chain.proceed();
                        patchLoadedInfo(cl, chain.getThisObject());
                        ensureSettingsObserver(cl);
                        FlashlightCore.log("loadFlashlightInfo exit result=" + r);
                        return r;
                    });
            xposed.hook(repo.getDeclaredMethod("setEnabled", boolean.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        FlashlightCore.sRepo = chain.getThisObject();
                        applyEnabled(cl, Boolean.TRUE.equals(chain.getArg(0)));
                        return null;
                    });
            xposed.hook(repo.getDeclaredMethod("setLevel", int.class, boolean.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        FlashlightCore.sRepo = chain.getThisObject();
                        applyLevel(cl, ((Integer) chain.getArg(0)).intValue(),
                                Boolean.TRUE.equals(chain.getArg(1)));
                        return null;
                    });
            Object unit = Class.forName("kotlin.Unit", false, cl).getField("INSTANCE").get(null);
            Class<?> setEnabled1 = cl.loadClass(REPOSITORY + "$setEnabled$1");
            xposed.hook(setEnabled1.getDeclaredMethod("invokeSuspend", Object.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object self = chain.getThisObject();
                        Object r = FlashlightCore.field(self, "this$0");
                        if (r != null) FlashlightCore.sRepo = r;
                        boolean enabled = FlashlightCore.boolField(self, "$enabled");
                        applyEnabled(cl, enabled);
                        return unit;
                    });
            Class<?> setLevel1 = cl.loadClass(REPOSITORY + "$setLevel$1");
            xposed.hook(setLevel1.getDeclaredMethod("invokeSuspend", Object.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object self = chain.getThisObject();
                        Object r = FlashlightCore.field(self, "this$0");
                        if (r != null) FlashlightCore.sRepo = r;
                        int level = FlashlightCore.intField(self, "$level",
                                FlashlightCore.DEFAULT_LEVEL);
                        boolean persist = FlashlightCore.boolField(self, "$persist");
                        applyLevel(cl, level, persist);
                        return unit;
                    });
            installRepoCallback(xposed, cl);
            sRepoHooked = true;
            FlashlightCore.sRepoActive = true;
            FlashlightCore.log("FlashlightRepositoryImpl hooks installed");
        } catch (Throwable t) {
            FlashlightCore.log("installRepository: " + t);
        }
    }

    private static void installRepoCallback(XposedInterface xposed, ClassLoader cl) {
        try {
            Class<?> cbClass = cl.loadClass(REPO_CALLBACK);
            boolean ctorHooked = false;
            for (java.lang.reflect.Constructor<?> ctor : cbClass.getDeclaredConstructors()) {
                if (ctor.getParameterCount() != 2) continue;
                xposed.hook(ctor).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                        .intercept(chain -> {
                            Object r = chain.proceed();
                            Object cb = chain.getThisObject();
                            Object repo = chain.getArg(0);
                            if (repo != null) FlashlightCore.sRepo = repo;
                            synchronized (FlashlightCore.sLock) {
                                FlashlightCore.sRepoCallbacks.clear();
                                FlashlightCore.sRepoCallbacks.add(cb);
                            }
                            FlashlightCore.ensureStateLoaded(cl);
                            ensureSettingsObserver(cl);
                            boolean on;
                            int lvl;
                            synchronized (FlashlightCore.sLock) {
                                on = FlashlightCore.sEnabled;
                                lvl = FlashlightCore.sLevel;
                            }
                            FlashlightCore.setRepoDefaultLevel(lvl);
                            FlashlightCore.log("repo callback created on=" + on
                                    + " level=" + lvl);
                            dispatchCallback(cb, on, lvl);
                            return r;
                        });
                ctorHooked = true;
                break;
            }
            xposed.hook(cbClass.getDeclaredMethod(
                            "onTorchModeChanged", String.class, boolean.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object cb = chain.getThisObject();
                        String cam = (String) chain.getArg(0);
                        boolean rawEnabled = Boolean.TRUE.equals(chain.getArg(1));
                        boolean added = captureRepoCallback(cl, cb);
                        if (!isRepoCamera(cb, cam)) return null;
                        if (added) return null;
                        boolean on;
                        int lvl;
                        synchronized (FlashlightCore.sLock) {
                            on = FlashlightCore.sEnabled;
                            lvl = FlashlightCore.sLevel;
                        }
                        FlashlightCore.log("onTorchModeChanged cam=" + cam
                                + " raw=" + rawEnabled + " -> on=" + on + " level=" + lvl);
                        emitState(cb, levelModel(cl, lvl, FlashlightCore.MAX_LEVEL, on));
                        return null;
                    });
            xposed.hook(cbClass.getDeclaredMethod(
                            "onTorchStrengthLevelChanged", String.class, int.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object cb = chain.getThisObject();
                        String cam = (String) chain.getArg(0);
                        int rawLevel = ((Integer) chain.getArg(1)).intValue();
                        boolean added = captureRepoCallback(cl, cb);
                        if (!isRepoCamera(cb, cam)) return null;
                        if (added) return null;
                        boolean on;
                        int lvl;
                        synchronized (FlashlightCore.sLock) {
                            on = FlashlightCore.sEnabled;
                            lvl = FlashlightCore.sLevel;
                        }
                        FlashlightCore.log("onTorchStrengthLevelChanged cam=" + cam
                                + " raw=" + rawLevel + " -> on=" + on + " level=" + lvl);
                        emitState(cb, levelModel(cl, lvl, FlashlightCore.MAX_LEVEL, on));
                        return null;
                    });
            xposed.hook(cbClass.getDeclaredMethod("onTorchModeUnavailable", String.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object cb = chain.getThisObject();
                        String cam = (String) chain.getArg(0);
                        boolean added = captureRepoCallback(cl, cb);
                        if (!isRepoCamera(cb, cam)) return null;
                        if (added) return null;
                        boolean on;
                        int lvl;
                        synchronized (FlashlightCore.sLock) {
                            on = FlashlightCore.sEnabled;
                            lvl = FlashlightCore.sLevel;
                        }
                        // The real camera service still delivers boot-time
                        // callbacks; keep the authoritative bridge state instead
                        // of marking the tile unavailable.
                        FlashlightCore.log("onTorchModeUnavailable cam=" + cam
                                + " -> on=" + on + " level=" + lvl);
                        emitState(cb, levelModel(cl, lvl, FlashlightCore.MAX_LEVEL, on));
                        return null;
                    });
            FlashlightCore.log("repo callback hooked ctor=" + ctorHooked);
        } catch (Throwable t) {
            FlashlightCore.log("installRepoCallback: " + t);
        }
    }

    private static void installController(XposedInterface xposed, ClassLoader cl) {
        if (sControllerHooked) return;
        try {
            final Class<?> ctrl = cl.loadClass(CONTROLLER);

            // Restore mMaxLevel/mStrengthControlSupported and persisted state
            // after the original level detection lambda finishes.
            Method init = null;
            for (Method m : ctrl.getDeclaredMethods()) {
                if (m.getName().startsWith("$r8$lambda$")
                        && m.getParameterTypes().length == 1
                        && m.getParameterTypes()[0] == ctrl) {
                    init = m;
                    break;
                }
            }
            if (init != null) {
                init.setAccessible(true);
                xposed.hook(init).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                        .intercept(chain -> {
                            Object result = chain.proceed();
                            try {
                                Object controller = chain.getArg(0);
                                FlashlightCore.sController = controller;
                                Object ctx = FlashlightCore.field(controller, "mContext");
                                if (ctx != null) FlashlightCore.sAppContext = ctx;
                                prepare(controller);
                                FlashlightCore.sBridgeActive = true;
                                Object cr = FlashlightCore.contentResolver(ctx);
                                int level = FlashlightCore.clampLevel(Math.round(
                                        FlashlightCore.getBrightness(cl, cr)
                                                * FlashlightCore.MAX_LEVEL));
                                FlashlightCore.setField(controller, "mCurrentLevel", level);
                                boolean on = FlashlightCore.getEnabled(cl, cr) == 1;
                                synchronized (FlashlightCore.sLock) {
                                    FlashlightCore.sLevel = level;
                                    FlashlightCore.sEnabled = on;
                                    FlashlightCore.sStateLoaded = true;
                                }
                                ensureSettingsObserver(cl);
                                FlashlightCore.log("restored level=" + level + " on=" + on);
                                FlashlightCore.setField(controller, "mFlashlightEnabled", on);
                                if (on) {
                                    FlashlightCore.writeBridge(cl, ctx, true, level);
                                }
                            } catch (Throwable t) {
                                FlashlightCore.log("init hook: " + t);
                            }
                            return result;
                        });
                FlashlightCore.log("init lambda hooked");
            } else {
                FlashlightCore.log("init lambda not found");
            }

            xposed.hook(ctrl.getDeclaredMethod("setFlashlight", boolean.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object controller = chain.getThisObject();
                        boolean on = Boolean.TRUE.equals(chain.getArg(0));
                        if (!FlashlightCore.sBridgeActive) return chain.proceed();
                        int level = FlashlightCore.intField(controller, "mCurrentLevel",
                                FlashlightCore.DEFAULT_LEVEL);
                        apply(cl, controller, on, level);
                        return null;
                    });
            FlashlightCore.log("setFlashlight hooked");

            for (Class<?> cb : ctrl.getDeclaredClasses()) {
                if (!"android.hardware.camera2.CameraManager$TorchCallback"
                        .equals(cb.getSuperclass().getName())) continue;
                for (Method m : cb.getDeclaredMethods()) {
                    if (!m.getName().startsWith("onTorch")) continue;
                    m.setAccessible(true);
                    xposed.hook(m).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                            .intercept(chain -> FlashlightCore.sBridgeActive
                                    ? null : chain.proceed());
                }
                FlashlightCore.log("torch callback hooked");
            }
            sControllerHooked = true;
        } catch (Throwable t) {
            FlashlightCore.log("installController: " + t);
        }
    }

    private static void installDialog(XposedInterface xposed, ClassLoader cl) {
        if (sDialogHooked) return;
        try {
            Class<?> listener = cl.loadClass(DIALOG_LISTENER);
            Class<?> sliderClass =
                    cl.loadClass("com.google.android.material.slider.Slider");
            Method m = listener.getDeclaredMethod("onValueChange", sliderClass,
                    float.class, boolean.class);
            xposed.hook(m).setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (Boolean.TRUE.equals(chain.getArg(2))) {
                            try {
                                int level = Math.round((Float) chain.getArg(1));
                                Object outer = FlashlightCore.field(
                                        chain.getThisObject(), "this$0");
                                Object controller = FlashlightCore.field(
                                        outer, "flashlightController");
                                if (controller != null) {
                                    prepare(controller);
                                    level = FlashlightCore.clampLevel(level);
                                    FlashlightCore.sController = controller;
                                    Object ctx = FlashlightCore.field(controller, "mContext");
                                    if (ctx != null) FlashlightCore.sAppContext = ctx;
                                    FlashlightCore.setField(controller, "mCurrentLevel", level);
                                    FlashlightCore.setField(controller,
                                            "mFlashlightEnabled", true);
                                    synchronized (FlashlightCore.sLock) {
                                        FlashlightCore.sLevel = level;
                                        FlashlightCore.sEnabled = true;
                                        FlashlightCore.sStateLoaded = true;
                                    }
                                    ensureSettingsObserver(cl);
                                    FlashlightCore.writeBridge(cl, ctx, true, level);
                                    dispatch(controller, true, level);
                                    FlashlightCore.setRepoDefaultLevel(level);
                                    notifyRepo(true, level);
                                    return null;
                                }
                            } catch (Throwable t) {
                                FlashlightCore.log("dialog onValueChange: " + t);
                            }
                        }
                        return chain.proceed();
                    });
            sDialogHooked = true;
            FlashlightCore.log("dialog onValueChange hooked");
        } catch (Throwable t) {
            FlashlightCore.log("installDialog: " + t);
        }
    }

    private static void installCameraManager(XposedInterface xposed, ClassLoader cl) {
        try {
            Class<?> cm = cl.loadClass(FlashlightCore.CAMERA_MANAGER);
            Class<?> cbClass = cl.loadClass(TORCH_CALLBACK);
            xposed.hook(cm.getDeclaredMethod("registerTorchCallback",
                            java.util.concurrent.Executor.class, cbClass))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object cb = chain.getArg(1);
                        String name = cb.getClass().getName();
                        FlashlightCore.log("registerTorchCallback called name=" + name);
                        if (!name.contains("$_state$1$callbackFromSystem$1")) {
                            return chain.proceed();
                        }
                        synchronized (FlashlightCore.sLock) {
                            if (!FlashlightCore.sRepoCallbacks.contains(cb)) {
                                FlashlightCore.sRepoCallbacks.add(cb);
                            }
                        }
                        Object repo = FlashlightCore.field(cb, "this$0");
                        if (repo != null) FlashlightCore.sRepo = repo;
                        FlashlightCore.ensureStateLoaded(cl);
                        ensureSettingsObserver(cl);
                        boolean on;
                        int lvl;
                        synchronized (FlashlightCore.sLock) {
                            on = FlashlightCore.sEnabled;
                            lvl = FlashlightCore.sLevel;
                        }
                        FlashlightCore.log("registerTorchCallback " + name
                                + " on=" + on + " level=" + lvl);
                        dispatchCallback(cb, on, lvl);
                        return null;
                    });
            xposed.hook(cm.getDeclaredMethod("unregisterTorchCallback", cbClass))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        Object cb = chain.getArg(0);
                        synchronized (FlashlightCore.sLock) {
                            FlashlightCore.sRepoCallbacks.remove(cb);
                        }
                        return null;
                    });
            xposed.hook(cm.getDeclaredMethod("getTorchStrengthLevel", String.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (!FlashlightCore.sBridgeActive && !FlashlightCore.sRepoActive) {
                            return chain.proceed();
                        }
                        FlashlightCore.log("getTorchStrengthLevel called");
                        return Integer.valueOf(FlashlightCore.sLevel);
                    });
            xposed.hook(cm.getDeclaredMethod("turnOnTorchWithStrengthLevel",
                            String.class, int.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (!FlashlightCore.sBridgeActive && !FlashlightCore.sRepoActive) {
                            return chain.proceed();
                        }
                        applyLevel(cl, ((Integer) chain.getArg(1)).intValue(), true);
                        return null;
                    });
            xposed.hook(cm.getDeclaredMethod("setTorchMode", String.class, boolean.class))
                    .setExceptionMode(XposedInterface.ExceptionMode.PROTECTIVE)
                    .intercept(chain -> {
                        if (!FlashlightCore.sBridgeActive && !FlashlightCore.sRepoActive) {
                            return chain.proceed();
                        }
                        applyEnabled(cl, Boolean.TRUE.equals(chain.getArg(1)));
                        return null;
                    });
            FlashlightCore.log("CameraManager torch hooks installed");
        } catch (Throwable t) {
            FlashlightCore.log("installCameraManager: " + t);
        }
    }
}
