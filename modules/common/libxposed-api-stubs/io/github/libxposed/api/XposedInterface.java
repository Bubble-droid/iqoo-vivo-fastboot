package io.github.libxposed.api;

import java.lang.reflect.Constructor;
import java.lang.reflect.Executable;
import java.lang.reflect.Method;

/**
 * Compile-time stub of libxposed's XposedInterface (API 101/102).
 * Only the members the brightness hook uses are declared here; the real class is
 * provided by the framework at runtime and must never be bundled into the APK.
 */
public interface XposedInterface {
    int API_101 = 101;
    int API_102 = 102;
    int LIB_API = API_102;

    int PRIORITY_DEFAULT = 50;
    int PRIORITY_LOWEST = Integer.MIN_VALUE;
    int PRIORITY_HIGHEST = Integer.MAX_VALUE;

    interface Chain {
        Executable getExecutable();

        Object getThisObject();

        java.util.List<Object> getArgs();

        Object getArg(int index);

        Object proceed() throws Throwable;

        Object proceed(Object[] args) throws Throwable;
    }

    interface Hooker {
        Object intercept(Chain chain) throws Throwable;
    }

    interface HookHandle {
        Executable getExecutable();

        void unhook();
    }

    enum ExceptionMode {
        DEFAULT,
        PROTECTIVE,
        PASSTHROUGH
    }

    interface HookBuilder {
        HookBuilder setPriority(int priority);

        HookBuilder setExceptionMode(ExceptionMode mode);

        HookBuilder setId(String id);

        HookHandle intercept(Hooker hooker);
    }

    interface Invoker<T extends Invoker<T, U>, U extends Executable> {
        /** Compile-time stand-in for the real Invoker.Type (a sealed interface upstream). */
        interface Type {
            /** Invokes the original executable, skipping all hooks. */
            Type ORIGIN = new Type() {};
        }

        T setType(Type type);

        Object invoke(Object thisObject, Object... args) throws Throwable;
    }

    int getApiVersion();

    String getFrameworkName();

    String getFrameworkVersion();

    long getFrameworkVersionCode();

    long getFrameworkProperties();

    HookBuilder hook(Executable origin);

    Invoker<?, Method> getInvoker(Method method);

    <T> Invoker<?, Constructor<T>> getInvoker(Constructor<T> constructor);

    void log(int priority, String tag, String msg);

    void log(int priority, String tag, String msg, Throwable tr);
}
