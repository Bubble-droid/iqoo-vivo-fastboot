package io.github.libxposed.api;

/** Compile-time stub of libxposed's XposedModuleInterface. */
public interface XposedModuleInterface {
    interface ModuleLoadedParam {
        boolean isSystemServer();

        String getProcessName();
    }

    interface PackageLoadedParam {
        String getPackageName();

        /** Stand-in for android.content.pm.ApplicationInfo (no android.jar at build time). */
        Object getApplicationInfo();

        boolean isFirstPackage();

        ClassLoader getDefaultClassLoader();
    }

    interface PackageReadyParam extends PackageLoadedParam {
        ClassLoader getClassLoader();

        /** Stand-in for android.content.pm.AppComponentFactory. */
        Object getAppComponentFactory();
    }

    interface SystemServerStartingParam {
        ClassLoader getClassLoader();
    }

    default void onModuleLoaded(ModuleLoadedParam param) {}

    default void onPackageLoaded(PackageLoadedParam param) {}

    default void onPackageReady(PackageReadyParam param) {}

    default void onSystemServerStarting(SystemServerStartingParam param) {}
}
