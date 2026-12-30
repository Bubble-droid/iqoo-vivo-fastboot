package io.github.bubbledroid.iqoo_vivo_fastboot.xposed.flashlightfix.pd2172f;

import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * PD2172F GSI flashlight brightness fix.
 *
 * The vendor camera HAL reports FLASH_INFO_STRENGTH_MAXIMUM_LEVEL=1 and
 * turnOnTorchWithStrengthLevel() fails with "Camera 0 has no flashlight".
 * The SystemUI hooks expose 10 slider levels and forward on/off/level to the
 * root torch bridge through Settings.System "flashlight_brightness" and
 * Settings.Secure "flashlight_enabled". The system_server hooks route the
 * screen-off power long press through the same settings so QS, the lock
 * screen shortcut and the power gesture stay in sync.
 */
public class FlashlightFix extends XposedModule {
    @Override
    public void onPackageLoaded(PackageLoadedParam param) {
        if (!"com.android.systemui".equals(param.getPackageName())) return;
        ClassLoader cl = param.getDefaultClassLoader();
        FlashlightCore.setXposed(this);
        FlashlightCore.log("onPackageLoaded SystemUI");
        FlashlightSystemUiHooks.install(this, cl);
    }

    @Override
    public void onSystemServerStarting(
            XposedModuleInterface.SystemServerStartingParam param) {
        FlashlightCore.setXposed(this);
        FlashlightCore.log("onSystemServerStarting");
        FlashlightSystemHooks.install(this, param.getClassLoader());
    }
}
