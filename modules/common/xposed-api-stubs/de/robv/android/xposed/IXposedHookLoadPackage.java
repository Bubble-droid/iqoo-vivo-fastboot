package de.robv.android.xposed;

import de.robv.android.xposed.callbacks.XC_LoadPackage;

/**
 * Compile-time stub of the legacy Xposed API entry interface.
 *
 * The real interface comes from the framework at runtime; these sources only
 * exist so modules/ can build offline without an Android SDK. They mirror the
 * upstream signatures (XposedBridge / LSPosed) and must be kept in sync.
 */
public interface IXposedHookLoadPackage extends IXposedMod {
    void handleLoadPackage(XC_LoadPackage.LoadPackageParam lpp) throws Throwable;
}
