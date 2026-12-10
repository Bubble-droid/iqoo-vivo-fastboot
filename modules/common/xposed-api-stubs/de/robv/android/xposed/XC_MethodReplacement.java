package de.robv.android.xposed;

/** Compile-time stub of XC_MethodReplacement; signatures follow upstream. */
public abstract class XC_MethodReplacement extends XC_MethodHook {
    public XC_MethodReplacement() {
    }

    public XC_MethodReplacement(int priority) {
        super(priority);
    }

    protected abstract Object replaceHookedMethod(MethodHookParam param) throws Throwable;

    @Override
    protected void beforeHookedMethod(MethodHookParam param) throws Throwable {
        param.setResult(replaceHookedMethod(param));
    }
}
