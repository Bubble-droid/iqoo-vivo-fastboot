package io.github.libxposed.api;

/** Compile-time stub of libxposed's XposedModuleInterface. */
public interface XposedModuleInterface {
    interface ModuleLoadedParam {
        boolean isSystemServer();

        String getProcessName();
    }

    interface SystemServerStartingParam {
        ClassLoader getClassLoader();
    }

    default void onModuleLoaded(ModuleLoadedParam param) {}

    default void onSystemServerStarting(SystemServerStartingParam param) {}
}
