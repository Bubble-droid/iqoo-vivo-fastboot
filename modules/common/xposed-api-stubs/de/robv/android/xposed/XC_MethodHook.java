package de.robv.android.xposed;

/** Compile-time stub of XC_MethodHook; signatures follow upstream Xposed. */
public abstract class XC_MethodHook extends XCallback {
    public XC_MethodHook() {
    }

    public XC_MethodHook(int priority) {
        super(priority);
    }

    protected void beforeHookedMethod(MethodHookParam param) throws Throwable {
    }

    protected void afterHookedMethod(MethodHookParam param) throws Throwable {
    }

    public static class MethodHookParam extends XCallback.Param {
        public MethodHookParam() {
        }

        public Object thisObject;
        public Object[] args;

        public Object getResult() {
            return this.result;
        }

        public void setResult(Object result) {
            this.result = result;
            returnEarly = true;
        }

        public Throwable getThrowable() {
            return this.throwable;
        }

        public void setThrowable(Throwable throwable) {
            this.throwable = throwable;
            returnEarly = true;
        }

        public Object getResultOrThrowable() throws Throwable {
            if (throwable != null) {
                throw throwable;
            }
            return result;
        }
    }

    public static final class Unhook {
        private final Object handle;

        Unhook(Object handle) {
            this.handle = handle;
        }

        public Object getHandle() {
            return handle;
        }
    }
}
