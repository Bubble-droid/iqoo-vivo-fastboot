import java.lang.reflect.*;
import java.io.*;
import java.nio.*;
import java.util.*;
import java.util.regex.*;

/**
 * PD2172F UDFPS touch relay.
 *
 * The GSI has no vendor FingerprintUI, so nothing sends HIDL command 32534 to
 * the vivo fingerprint HAL. Without it the HAL's readEvent() never sees a
 * sensor DOWN/UP and every enrollment ends in ERROR_TIMEOUT.
 *
 * This daemon reads the main touchscreen (/dev/input/event4, "vivo_ts") —
 * the dedicated vivo_ts_fp / vivo_fp devices stay silent on this firmware —
 * detects real finger DOWN/UP, and immediately calls the HAL's
 * sendCommandWithBundle(32534, state, 0, "x y") with the real coordinates.
 *
 * Only touches inside the runtime UDFPS sensor circle are forwarded: while the
 * screen is on and either the keyguard is showing, a fingerprint verification
 * session is active, or the Settings fingerprint enrollment UI is in the
 * foreground; or while the screen is off and pocket detection is not active.
 * Everything else is ignored silently.
 *
 * Usage:
 *   CLASSPATH=autoenroll.jar:fpui.dex app_process /system/bin AutoEnroll [seconds]
 *   seconds <= 0 means run forever (used by service.sh).
 *
 * Verified on PD2172F / crDroid 13.1 / A17 GSI:
 *   enrollment count 0 -> 1, and keyguard unlock succeeded.
 */
public class AutoEnroll {
    static Method sendCmd;
    static Object proxy;

    // input_event (64-bit): timeval(16) + type(u16) + code(u16) + value(s32) = 24 bytes
    static final int SZ = 24;

    // Raw touch coordinates -> physical pixels (1440x3200 panel):
    // x max 11058, y max 24575.
    static final float RAW_TO_PX = 7.68f;

    // Runtime sensor geometry comes from the overlay applied by gsi-adapt:
    // config_udfps_sensor_props = [x, y, radius] in physical pixels.
    static final String SENSOR_PROPS_ENV = "UDFPS_SENSOR_PROPS";

    static final String ENROLL_PACKAGE = "com.android.settings";
    static final String ENROLL_CLASS_MARKER = "FingerprintEnroll";

    static final Pattern NUMBER = Pattern.compile("^-?\\d+$");
    static final Pattern SENSOR_ID = Pattern.compile("ID\\((\\d+)\\)");
    static final Pattern MODALITY = Pattern.compile("modality\\s+(\\d+)");
    static final Pattern ELIGIBLE = Pattern.compile("Eligible:\\{([^}]*)\\}");
    static final Pattern FOCUSED_ACTIVITY =
            Pattern.compile("ActivityRecord\\{[^}]*?\\s+u\\d+\\s+(\\S+)");
    static final Pattern OPERATION_STATE = Pattern.compile("State:\\s*(\\d+)");
    static final Pattern POCKET_IN =
            Pattern.compile("\"?isDeviceInPocket\"?\\s*[:=]\\s*(true|false)");

    // vivo touch driver nodes for double-tap-to-wake gesture mode.
    static final String LCD_ON_NODE = "/sys/class/vts/vivo_ts/status/lcd_on";
    static final String GESTURE_NODE = "/sys/class/vts/vivo_ts/status/gesture";
    static final String DPMS_NODE = "/sys/class/drm/card0-DSI-1/dpms";
    static final int KEY_WAKEUP = 143;
    static final long DPMS_POLL_MS = 150;
    // Keep normal mode for a short time after a gesture wake so the poller
    // cannot re-enter gesture mode before the panel state flips to On.
    static final long WAKE_COOLDOWN_MS = 1500;

    /**
     * Manages the vivo touch driver double-tap gesture mode while the panel is
     * fully off. Entering requires lcd_on=0 then gesture=256; leaving restores
     * lcd_on=1 then gesture=0. All writes are idempotent and synchronized with
     * the input thread.
     */
    static final class GestureMode {
        static final Object LOCK = new Object();
        static boolean active;
        static volatile boolean running;
        static Thread poller;
        static long wakeCooldownUntil;
        static String lastError;
        static long lastErrorAt;

        static void start() {
            synchronized (LOCK) {
                if (running) return;
                forceNormalLocked("startup");
                running = true;
            }
            Thread t = new Thread(new Runnable() {
                @Override
                public void run() {
                    pollLoop();
                }
            }, "vivo-gesture-mode");
            t.setDaemon(true);
            synchronized (LOCK) {
                poller = t;
            }
            t.start();
        }

        static void stop() {
            Thread t;
            synchronized (LOCK) {
                running = false;
                t = poller;
                poller = null;
            }
            if (t != null && t != Thread.currentThread()) {
                t.interrupt();
                try {
                    t.join(1000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
            synchronized (LOCK) {
                forceNormalLocked("shutdown");
            }
        }

        static void pollLoop() {
            int offStreak = 0;
            while (running) {
                try {
                    String dpms = readNode(DPMS_NODE);
                    if ("Off".equalsIgnoreCase(dpms)) {
                        offStreak++;
                        // Confirm two consecutive Off readings before writing.
                        if (offStreak >= 2) {
                            enter("dpms Off");
                        }
                    } else {
                        offStreak = 0;
                        exit("dpms " + (dpms == null || dpms.isEmpty() ? "<unreadable>" : dpms));
                    }
                } catch (Throwable t) {
                    offStreak = 0;
                    logError("poll failed: " + t);
                }
                try {
                    Thread.sleep(DPMS_POLL_MS);
                } catch (InterruptedException e) {
                    if (!running) break;
                }
            }
        }

        static void enter(String reason) {
            synchronized (LOCK) {
                if (active || !running) return;
                if (System.currentTimeMillis() < wakeCooldownUntil) return;
                if (!writeNode(LCD_ON_NODE, "0")) {
                    logError("enter aborted (" + reason + "): lcd_on write failed");
                    return;
                }
                if (!writeNode(GESTURE_NODE, "256")) {
                    logError("enter failed (" + reason + "): gesture write failed");
                    writeNode(LCD_ON_NODE, "1");
                    return;
                }
                active = true;
                System.out.println("GESTURE enter (" + reason + "): lcd_on=0 gesture=256");
            }
        }

        static void exit(String reason) {
            synchronized (LOCK) {
                if (!active) return;
                exitLocked(reason);
            }
        }

        static void exitForWake() {
            synchronized (LOCK) {
                wakeCooldownUntil = System.currentTimeMillis() + WAKE_COOLDOWN_MS;
                if (active) {
                    exitLocked("KEY_WAKEUP");
                }
            }
        }

        static boolean exitLocked(String reason) {
            boolean ok1 = writeNode(LCD_ON_NODE, "1");
            boolean ok2 = writeNode(GESTURE_NODE, "0");
            if (ok1 && ok2) {
                active = false;
                System.out.println("GESTURE exit (" + reason + "): lcd_on=1 gesture=0");
                return true;
            }
            logError("exit incomplete (" + reason + "): lcd_on=" + ok1 + " gesture=" + ok2);
            return false;
        }

        static void forceNormalLocked(String reason) {
            boolean ok1 = writeNode(LCD_ON_NODE, "1");
            boolean ok2 = writeNode(GESTURE_NODE, "0");
            active = false;
            if (ok1 && ok2) {
                System.out.println("GESTURE normal (" + reason + "): lcd_on=1 gesture=0");
            } else {
                logError("force normal (" + reason + ") failed: lcd_on=" + ok1
                        + " gesture=" + ok2);
            }
        }

        static String readNode(String path) {
            try (FileInputStream in = new FileInputStream(path)) {
                byte[] b = new byte[64];
                int n = in.read(b);
                if (n <= 0) return null;
                return new String(b, 0, n).trim();
            } catch (Throwable t) {
                return null;
            }
        }

        static boolean writeNode(String path, String value) {
            try (FileOutputStream out = new FileOutputStream(path)) {
                out.write((value + "\n").getBytes());
                out.flush();
                return true;
            } catch (Throwable t) {
                logError("write " + path + "=" + value + " failed: " + t);
                return false;
            }
        }

        static void logError(String message) {
            long now = System.currentTimeMillis();
            if (message.equals(lastError) && now - lastErrorAt < 5000) {
                return;
            }
            lastError = message;
            lastErrorAt = now;
            System.out.println("GESTURE ERR: " + message);
        }
    }

    public static void main(String[] args) {
        int seconds = args.length > 0 ? Integer.parseInt(args[0]) : 0;
        // At boot the fingerprint HAL may not have registered yet. Retry the
        // proxy lookup instead of dying (HwBinder.getService throws
        // NoSuchElementException until the service is up).
        boolean ready = false;
        for (int attempt = 0; attempt < 60 && !ready; attempt++) {
            try {
                // Use the stock FingerprintUI proxy (H1.c) so we do not depend on
                // the exact HIDL parcel layout of this vendor build.
                Class<?> c = Class.forName("H1.c");
                Method inst = null;
                for (Method m : c.getDeclaredMethods())
                    if (m.getParameterTypes().length == 0 && m.getReturnType() == c) { inst = m; break; }
                if (inst == null) throw new NoSuchMethodException("H1.c.a()");
                inst.setAccessible(true);
                proxy = inst.invoke(null);
                for (Method m : c.getMethods())
                    if (m.getName().equals("b") && m.getParameterTypes().length == 4) { sendCmd = m; break; }
                if (sendCmd == null)
                    for (Method m : c.getDeclaredMethods())
                        if (m.getParameterTypes().length == 4) { sendCmd = m; break; }
                if (sendCmd == null) throw new NoSuchMethodException("H1.c.b(IJJString)");
                sendCmd.setAccessible(true);
                System.out.println("proxy=" + proxy + " send=" + sendCmd);
                ready = true;
            } catch (Throwable t) {
                System.out.println("INIT attempt " + attempt + " failed: " + t);
                try { Thread.sleep(2000); } catch (InterruptedException e) { return; }
            }
        }
        if (!ready) {
            System.out.println("INIT FAILED after retries");
            return;
        }

        SensorGeometry geometry = loadSensorGeometryWithRetry();
        if (geometry == null) {
            System.out.println("INIT FAILED: cannot read config_udfps_sensor_props");
            return;
        }
        System.out.println("sensor center=(" + geometry.x + "," + geometry.y
                + ") radius=" + geometry.r + " px");

        final int DOWN = 0, UP = 1;
        int x = 0, y = 0;
        boolean fingerDown = false;
        boolean downDecided = false;   // this touch was already accepted or ignored
        boolean downForwarded = false; // DOWN was sent for the current touch
        int downCount = 0;
        // seconds<=0 => run forever
        long deadline = seconds > 0 ? System.currentTimeMillis() + seconds * 1000L : Long.MAX_VALUE;
        GestureMode.start();
        try (FileInputStream fis = new FileInputStream("/dev/input/event4")) {
            byte[] buf = new byte[SZ];
            System.out.println("LISTENING " + (seconds > 0 ? seconds + "s" : "forever") + "...");
            while (System.currentTimeMillis() < deadline) {
                int n = fis.read(buf, 0, SZ);
                if (n != SZ) break;
                ByteBuffer bb = ByteBuffer.wrap(buf).order(ByteOrder.LITTLE_ENDIAN);
                bb.position(16);
                int type = bb.getShort() & 0xffff;
                int code = bb.getShort() & 0xffff;
                int value = bb.getInt();
                if (type == 0 && code == 0) {
                    // SYN_REPORT: end of a frame. The TRACKING_ID event arrives
                    // BEFORE the X/Y events of the same frame, so sending DOWN
                    // on TRACKING_ID used the PREVIOUS touch's coordinates.
                    // Decide once per touch, using this frame's final coordinates.
                    if (fingerDown && !downDecided && x > 0 && y > 0) {
                        downDecided = true;
                        int px = toPx(x);
                        int py = toPx(y);
                        if (geometry.contains(px, py) && stateAllowsForwarding()) {
                            downForwarded = true;
                            downCount++;
                            System.out.println("DOWN raw=(" + x + "," + y
                                    + ") px=(" + px + "," + py + ") #" + downCount);
                            fire(DOWN, x, y);
                        }
                    }
                    continue;
                }
                if (type == 1) { // EV_KEY
                    if (code == KEY_WAKEUP && value == 1) {
                        GestureMode.exitForWake();
                    }
                    continue;
                }
                if (type != 3) continue; // ABS
                if (code == 0x35) { x = value; }        // ABS_MT_POSITION_X
                else if (code == 0x36) { y = value; }   // ABS_MT_POSITION_Y
                else if (code == 0x39) {                // ABS_MT_TRACKING_ID
                    if (value == -1 && fingerDown) {
                        fingerDown = false;
                        if (downForwarded) {
                            fire(UP, x, y);
                            System.out.println("UP   raw=(" + x + "," + y
                                    + ") px=(" + toPx(x) + "," + toPx(y) + ")");
                            downForwarded = false;
                        }
                    } else if (value != -1 && !fingerDown) {
                        // New touch. x/y are stale here; the real coordinates
                        // arrive later in this frame. Decide at SYN_REPORT.
                        fingerDown = true;
                        downDecided = false;
                        downForwarded = false;
                    }
                }
            }
        } catch (Throwable t) {
            System.out.println("READ ERR: " + t);
            t.printStackTrace();
        } finally {
            GestureMode.stop();
        }
        System.out.println("DONE downs=" + downCount);
    }

    static int toPx(int raw) {
        return Math.round(raw / RAW_TO_PX);
    }

    static final class SensorGeometry {
        final int x;
        final int y;
        final int r;

        SensorGeometry(int x, int y, int r) {
            this.x = x;
            this.y = y;
            this.r = r;
        }

        boolean contains(int px, int py) {
            long dx = (long) px - x;
            long dy = (long) py - y;
            return dx * dx + dy * dy <= (long) r * r;
        }
    }

    static final class DeviceState {
        final boolean screenOn;
        final boolean keyguardLocked;
        final String focusedComponent;
        final boolean fingerprintAuthActive;
        final boolean pocketStateKnown;
        final boolean deviceInPocket;

        DeviceState(boolean screenOn, boolean keyguardLocked,
                    String focusedComponent, boolean fingerprintAuthActive,
                    boolean pocketStateKnown, boolean deviceInPocket) {
            this.screenOn = screenOn;
            this.keyguardLocked = keyguardLocked;
            this.focusedComponent = focusedComponent;
            this.fingerprintAuthActive = fingerprintAuthActive;
            this.pocketStateKnown = pocketStateKnown;
            this.deviceInPocket = deviceInPocket;
        }

        boolean allowsForwarding() {
            if (!screenOn) {
                return pocketStateKnown && !deviceInPocket;
            }
            return keyguardLocked || fingerprintAuthActive
                    || isFingerprintEnrollUi(focusedComponent);
        }
    }

    static SensorGeometry loadSensorGeometryWithRetry() {
        SensorGeometry env = geometryFromEnv(System.getenv(SENSOR_PROPS_ENV));
        if (env != null) {
            return env;
        }
        for (int attempt = 0; attempt < 30; attempt++) {
            SensorGeometry geometry = loadSensorGeometry();
            if (geometry != null) {
                return geometry;
            }
            try { Thread.sleep(2000); } catch (InterruptedException e) { return null; }
        }
        return null;
    }

    static SensorGeometry geometryFromEnv(String value) {
        if (value == null || value.trim().isEmpty()) {
            return null;
        }
        String[] parts = value.split(",");
        if (parts.length != 3) {
            return null;
        }
        try {
            int x = Integer.parseInt(parts[0].trim());
            int y = Integer.parseInt(parts[1].trim());
            int r = Integer.parseInt(parts[2].trim());
            if (x > 0 && y > 0 && r > 0) {
                return new SensorGeometry(x, y, r);
            }
        } catch (NumberFormatException ignored) {
            // fall through
        }
        return null;
    }

    static SensorGeometry loadSensorGeometry() {
        try {
            List<String> lines = runCommand(
                    "/system/bin/sh", "-c",
                    "/system/bin/cmd overlay lookup android android:array/config_udfps_sensor_props 2>/dev/null");
            return parseSensorGeometry(lines);
        } catch (Throwable ignored) {
            // retry in caller
            return null;
        }
    }

    static SensorGeometry parseSensorGeometry(List<String> lines) {
        List<Integer> values = new ArrayList<>();
        for (String line : lines) {
            for (String token : line.trim().split("[\\s,\\[\\]]+")) {
                if (!NUMBER.matcher(token).matches()) {
                    continue;
                }
                try {
                    values.add(Integer.parseInt(token));
                } catch (NumberFormatException ignored) {
                    // ignore out-of-range token
                }
            }
        }
        if (values.size() >= 3) {
            int x = values.get(0);
            int y = values.get(1);
            int r = values.get(2);
            if (x > 0 && y > 0 && r > 0) {
                return new SensorGeometry(x, y, r);
            }
        }
        return null;
    }

    static boolean stateAllowsForwarding() {
        try {
            List<String> lines = runCommand("/system/bin/sh", "-c",
                    "if /system/bin/dumpsys power 2>/dev/null " +
                    "| /system/bin/grep -m1 '^  mWakefulness=' " +
                    "| /system/bin/grep -q 'Awake'; then " +
                    "echo SCREEN=1; " +
                    "/system/bin/dumpsys window 2>/dev/null " +
                    "| /system/bin/awk '/isKeyguardShowing=/{print; k=1} " +
                    "/mFocusedApp=/{print; f=1} k && f {exit}'; " +
                    "/system/bin/dumpsys biometric 2>/dev/null; " +
                    "/system/bin/dumpsys fingerprint 2>/dev/null; " +
                    "else echo SCREEN=0; " +
                    "/system/bin/dumpsys pocket 2>/dev/null; " +
                    "fi");
            DeviceState state = parseState(lines);
            return state != null && state.allowsForwarding();
        } catch (Throwable t) {
            System.out.println("STATE ERR: " + t);
            return false;
        }
    }

    static List<String> runCommand(String... command) throws IOException {
        Process process = new ProcessBuilder(command).start();
        try {
            process.getOutputStream().close();
        } catch (IOException ignored) {
            // child does not read stdin
        }
        List<String> lines = new ArrayList<>();
        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(process.getInputStream(), "UTF-8"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                lines.add(line);
            }
        }
        try {
            process.waitFor();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        return lines;
    }

    static DeviceState parseState(List<String> lines) {
        boolean screenOn = false;
        boolean keyguardLocked = false;
        String focusedComponent = null;
        Set<Integer> fingerprintIds = new HashSet<>();
        String sessionLine = null;
        boolean fingerprintServiceAuthActive = false;
        boolean pocketStateKnown = false;
        boolean deviceInPocket = false;
        for (String raw : lines) {
            String line = raw.trim();
            if (line.equals("SCREEN=1")) {
                screenOn = true;
            } else if (line.equals("SCREEN=0")) {
                screenOn = false;
            } else if (line.contains("isKeyguardShowing=true")) {
                keyguardLocked = true;
            } else if (line.startsWith("mFocusedApp=")) {
                focusedComponent = parseFocusedComponent(line);
            } else if (line.startsWith("CurrentSession:")) {
                sessionLine = line;
            } else if (line.startsWith("Current operation:")) {
                fingerprintServiceAuthActive = isFingerprintAuthOperation(line);
            } else if (line.contains("isDeviceInPocket")) {
                Matcher pocketMatcher = POCKET_IN.matcher(line);
                if (pocketMatcher.find()) {
                    pocketStateKnown = true;
                    deviceInPocket = "true".equals(pocketMatcher.group(1));
                }
            } else if (line.startsWith("ID(")) {
                Matcher idMatcher = SENSOR_ID.matcher(line);
                Matcher modMatcher = MODALITY.matcher(line);
                if (idMatcher.find() && modMatcher.find()
                        && "2".equals(modMatcher.group(1))) {
                    try {
                        fingerprintIds.add(Integer.parseInt(idMatcher.group(1)));
                    } catch (NumberFormatException ignored) {
                        // ignore malformed sensor id
                    }
                }
            }
        }
        boolean fingerprintAuthActive = fingerprintServiceAuthActive
                || isFingerprintSessionActive(sessionLine, fingerprintIds);
        return new DeviceState(screenOn, keyguardLocked, focusedComponent,
                fingerprintAuthActive, pocketStateKnown, deviceInPocket);
    }

    static boolean isFingerprintAuthOperation(String line) {
        if (!line.contains("FingerprintAuthenticationClient")) {
            return false;
        }
        // BiometricSchedulerOperation state 2 == started/running.
        Matcher matcher = OPERATION_STATE.matcher(line);
        return matcher.find() && "2".equals(matcher.group(1));
    }

    static String parseFocusedComponent(String line) {
        Matcher matcher = FOCUSED_ACTIVITY.matcher(line);
        if (matcher.find()) {
            return matcher.group(1);
        }
        matcher = Pattern.compile("([^\\s/]+/[^\\s}]+)").matcher(line);
        return matcher.find() ? matcher.group(1) : null;
    }

    static boolean isFingerprintSessionActive(String sessionLine, Set<Integer> fingerprintIds) {
        if (sessionLine == null) {
            return false;
        }
        String value = sessionLine.substring("CurrentSession:".length()).trim();
        if (value.isEmpty() || value.equals("null")) {
            return false;
        }
        if (value.contains("cancelled: true")
                || value.contains("BiometricRequested: false")) {
            return false;
        }
        Matcher eligible = ELIGIBLE.matcher(value);
        if (!eligible.find() || fingerprintIds.isEmpty()) {
            // Unknown dump format or no fingerprint sensor found: fail closed.
            return false;
        }
        for (String token : eligible.group(1).trim().split("\\s+")) {
            if (token.isEmpty()) {
                continue;
            }
            try {
                if (fingerprintIds.contains(Integer.parseInt(token))) {
                    return true;
                }
            } catch (NumberFormatException ignored) {
                // ignore malformed eligible entry
            }
        }
        return false;
    }

    static boolean isFingerprintEnrollUi(String component) {
        if (component == null) {
            return false;
        }
        int slash = component.indexOf('/');
        if (slash <= 0 || slash == component.length() - 1) {
            return false;
        }
        String pkg = component.substring(0, slash);
        String cls = component.substring(slash + 1);
        if (cls.startsWith(".")) {
            cls = pkg + cls;
        }
        return ENROLL_PACKAGE.equals(pkg) && cls.contains(ENROLL_CLASS_MARKER);
    }

    // Raw touch coords -> physical pixels: raw/7.68 (x max 11058/1440, y max 24575/3200)
    static void fire(int state, int rawX, int rawY) {
        try {
            int px = toPx(rawX);
            int py = toPx(rawY);
            String bundle = px + " " + py;
            Object rc = sendCmd.invoke(proxy, 32534, (long)state, 0L, bundle);
            System.out.println("  sent 32534 extras=" + state + " bundle=\"" + bundle + "\" rc=" + rc);
        } catch (Throwable t) {
            System.out.println("  SEND ERR: " + t);
        }
    }
}
