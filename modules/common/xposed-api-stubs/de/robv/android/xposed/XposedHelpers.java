package de.robv.android.xposed;

import java.lang.reflect.Field;
import java.lang.reflect.Member;
import java.lang.reflect.Method;

/** Compile-time stub of XposedHelpers; signatures follow upstream. */
public final class XposedHelpers {
    private XposedHelpers() {
    }

    public static Class<?> findClass(String className, ClassLoader classLoader) {
        throw new UnsupportedOperationException("stub");
    }

    public static void findAndHookMethod(Class<?> clazz, String methodName,
            Object... parameterTypesAndCallback) {
        throw new UnsupportedOperationException("stub");
    }

    public static Object findField(Class<?> clazz, String fieldName) {
        throw new UnsupportedOperationException("stub");
    }

    public static Object callMethod(Object obj, String methodName, Object... args) {
        throw new UnsupportedOperationException("stub");
    }

    public static Object getObjectField(Field field, Object obj) {
        throw new UnsupportedOperationException("stub");
    }

    public static int getIntField(Member unused, Object obj) {
        throw new UnsupportedOperationException("stub");
    }
}
