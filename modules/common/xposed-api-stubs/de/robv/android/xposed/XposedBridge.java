package de.robv.android.xposed;

import java.lang.reflect.Member;
import java.lang.reflect.Method;

/** Compile-time stub of XposedBridge; signatures follow upstream. */
public final class XposedBridge {
    private XposedBridge() {
    }

    public static void log(String text) {
    }

    public static void log(Throwable t) {
    }

    public static Object invokeOriginalMethod(Member method, Object thisObject,
            Object[] args) throws Throwable {
        throw new UnsupportedOperationException("stub");
    }

    public static Object invokeOriginalMethodNative(Method method, Object thisObject,
            Object[] args) throws Throwable {
        throw new UnsupportedOperationException("stub");
    }
}
