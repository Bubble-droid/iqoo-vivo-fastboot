package de.robv.android.xposed.callbacks;

import de.robv.android.xposed.XCallback;

/** Compile-time stub of XC_LoadPackage; signatures follow upstream. */
public abstract class XC_LoadPackage extends XCallback {
    public static class LoadPackageParam extends XCallback.Param {
        public String packageName;
        public String processName;
        public ClassLoader classLoader;
        public Object appInfo;
        public boolean isFirstApplication;
    }
}
