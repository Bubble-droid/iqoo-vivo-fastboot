package de.robv.android.xposed;

/** Compile-time stub of XCallback; signatures follow upstream. */
public abstract class XCallback {
    @SuppressWarnings("unused")
    private final int priority;

    public XCallback() {
        this(0);
    }

    public XCallback(int priority) {
        this.priority = priority;
    }

    public abstract static class Param {
        public Object result;
        public Throwable throwable;
        public boolean returnEarly;
    }
}
