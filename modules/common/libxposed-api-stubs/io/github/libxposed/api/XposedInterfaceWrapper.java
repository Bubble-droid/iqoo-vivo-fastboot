package io.github.libxposed.api;

import java.lang.reflect.Constructor;
import java.lang.reflect.Executable;
import java.lang.reflect.Method;

/** Compile-time stub of libxposed's XposedInterfaceWrapper. */
public class XposedInterfaceWrapper implements XposedInterface {
    private XposedInterface mBase;

    public final void attachFramework(XposedInterface base, Runnable detachImpl) {
        mBase = base;
    }

    public final void detach() {}

    @Override
    public final int getApiVersion() {
        return LIB_API;
    }

    @Override
    public final String getFrameworkName() {
        return mBase == null ? "stub" : mBase.getFrameworkName();
    }

    @Override
    public final String getFrameworkVersion() {
        return mBase == null ? "stub" : mBase.getFrameworkVersion();
    }

    @Override
    public final long getFrameworkVersionCode() {
        return 0;
    }

    @Override
    public final long getFrameworkProperties() {
        return 0;
    }

    @Override
    public final HookBuilder hook(Executable origin) {
        return mBase.hook(origin);
    }

    @Override
    public final Invoker<?, Method> getInvoker(Method method) {
        return mBase.getInvoker(method);
    }

    @Override
    public final <T> Invoker<?, Constructor<T>> getInvoker(Constructor<T> constructor) {
        return mBase.getInvoker(constructor);
    }

    @Override
    public final void log(int priority, String tag, String msg) {
        if (mBase != null) mBase.log(priority, tag, msg);
    }

    @Override
    public final void log(int priority, String tag, String msg, Throwable tr) {
        if (mBase != null) mBase.log(priority, tag, msg, tr);
    }
}
