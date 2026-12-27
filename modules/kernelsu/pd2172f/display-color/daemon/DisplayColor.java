import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.text.SimpleDateFormat;
import java.util.Date;

/**
 * PD2172F display color mode bridge (KernelSU root daemon).
 *
 * Android's Settings > Display > Colors screen writes Settings.System
 * display_color_mode (0=Natural, 1=Boosted, 2=Saturated, 3=Adaptive). On this
 * GSI the vendor display HAL only advertises NATIVE, so ColorDisplayService's
 * SF path never reaches the panel. Pixelworks Iris, however, accepts a gamut
 * mode through irisConfig (IIris::irisConfigureSet(0x204, [mode])):
 *
 *   0 Natural   -> 4  (sRGB / Rec.709 inParm)
 *   1 Boosted   -> 13 (P3 inParm)
 *   2 Saturated -> 28 (BT.2020 inParm)
 *   3 Adaptive  -> 4  (safe fallback to Natural)
 *
 * The daemon watches settings_system.xml's mtime (cheap, no ContentProvider
 * dependency in app_process), re-reads display_color_mode only when the file
 * changes, and re-checks Iris periodically in case the vendor resets it.
 */
public class DisplayColor {
    private static final String SETTING = "display_color_mode";
    private static final String SETTINGS_FILE = "/data/system/users/0/settings_system.xml";
    private static final String IRIS_CONFIG = "/vendor/bin/irisConfig";
    private static final int IRIS_TYPE_COLOR_MODE = 0x204; // 516

    private static final int MODE_NATURAL = 4;
    private static final int MODE_BOOSTED = 13;
    private static final int MODE_SATURATED = 28;

    private static final long POLL_MS = 250;
    private static final long VERIFY_MS = 15000;
    private static final long RETRY_MS = 2000;
    private static final long WAIT_LOG_MS = 15000;

    private static final SimpleDateFormat TS = new SimpleDateFormat("MM-dd HH:mm:ss");

    private static void log(String msg) {
        System.out.println(TS.format(new Date()) + " " + msg);
        System.out.flush();
    }

    private static int mapColorMode(int setting) {
        switch (setting) {
            case 0: return MODE_NATURAL;
            case 1: return MODE_BOOSTED;
            case 2: return MODE_SATURATED;
            case 3: return MODE_NATURAL;
            default: return MODE_NATURAL;
        }
    }

    private static String runIris(String... args) {
        Process p = null;
        try {
            String[] cmd = new String[args.length + 1];
            cmd[0] = IRIS_CONFIG;
            System.arraycopy(args, 0, cmd, 1, args.length);
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.redirectErrorStream(true);
            p = pb.start();
            StringBuilder sb = new StringBuilder();
            try (BufferedReader br = new BufferedReader(
                    new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = br.readLine()) != null) {
                    if (sb.length() > 0) sb.append('\n');
                    sb.append(line);
                }
            }
            int rc = p.waitFor();
            if (rc != 0) {
                log("irisConfig " + args[0] + " exit=" + rc + " out=" + sb);
            }
            return sb.toString();
        } catch (Throwable t) {
            log("irisConfig error: " + t);
            return "";
        } finally {
            if (p != null) {
                try { p.destroy(); } catch (Throwable ignored) {}
            }
        }
    }

    /** Apply a mode; returns true when irisConfig reports result: 0. */
    private static boolean applyMode(int mode) {
        String out = runIris("-configure", Integer.toString(IRIS_TYPE_COLOR_MODE),
                "1", Integer.toString(mode));
        boolean ok = out.contains("result: 0");
        log((ok ? "applied" : "FAILED") + " iris mode=" + mode
                + " out=" + out.replace('\n', ' '));
        return ok;
    }

    /** Read current Iris mode from "get <mode> <gamut>"; -1 if unavailable. */
    private static int readIrisMode() {
        String out = runIris("-get", Integer.toString(IRIS_TYPE_COLOR_MODE), "1", "0");
        for (String line : out.split("\n")) {
            String s = line.trim();
            if (!s.startsWith("get ")) continue;
            String[] parts = s.split("\\s+");
            if (parts.length >= 2) {
                try { return Integer.parseInt(parts[1]); } catch (NumberFormatException ignored) {}
            }
        }
        return -1;
    }

    /**
     * Read display_color_mode from the settings provider.
     *
     * Returns null when the settings service is not reachable yet (for example
     * early at boot, when "cmd settings get" prints
     * "cmd: Can't find service: settings"), and 0 when the setting is unset.
     */
    private static Integer readSetting() {
        Process p = null;
        try {
            ProcessBuilder pb = new ProcessBuilder(
                    "/system/bin/cmd", "settings", "get", "system", SETTING);
            pb.redirectErrorStream(true);
            p = pb.start();
            BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream()));
            String line = br.readLine();
            p.waitFor();
            if (line == null) return null;
            line = line.trim();
            if (line.isEmpty() || line.equals("null")) return 0;
            return Integer.parseInt(line);
        } catch (Throwable t) {
            if (!(t instanceof NumberFormatException)) {
                log("cmd settings error: " + t);
            }
            return null;
        } finally {
            if (p != null) {
                try { p.destroy(); } catch (Throwable ignored) {}
            }
        }
    }

    public static void main(String[] args) {
        long endAt = Long.MAX_VALUE;
        if (args.length > 0) {
            try {
                int seconds = Integer.parseInt(args[0]);
                if (seconds > 0) endAt = System.currentTimeMillis() + seconds * 1000L;
            } catch (NumberFormatException ignored) {}
        }
        log("starting");

        File settingsFile = new File(SETTINGS_FILE);
        long lastMtime = settingsFile.lastModified();

        // At boot the settings service may not be registered yet. Keep retrying
        // instead of assuming mode 0, otherwise a Boosted/Saturated user gets
        // stuck in Natural until the next setting change.
        int setting = -1;
        long lastWaitLog = 0;
        while (System.currentTimeMillis() < endAt) {
            Integer v = readSetting();
            if (v != null) {
                setting = v;
                break;
            }
            long now = System.currentTimeMillis();
            if (now - lastWaitLog >= WAIT_LOG_MS) {
                log("settings service not ready, retrying");
                lastWaitLog = now;
            }
            sleep(RETRY_MS);
        }
        if (setting < 0) {
            log("settings service unavailable, giving up");
            return;
        }
        int desired = mapColorMode(setting);
        log("initial " + SETTING + "=" + setting + " -> iris mode=" + desired);

        boolean irisReady = false;
        long lastVerify = 0;

        while (System.currentTimeMillis() < endAt) {
            if (!irisReady) {
                int cur = readIrisMode();
                if (cur < 0) {
                    sleep(RETRY_MS);
                    continue;
                }
                irisReady = true;
                log("iris ready, current mode=" + cur);
                if (cur != desired) {
                    applyMode(desired);
                }
                lastVerify = System.currentTimeMillis();
            }

            boolean changed = false;
            long mtime = settingsFile.lastModified();
            boolean fileChanged = mtime != lastMtime;
            if (fileChanged) {
                lastMtime = mtime;
            }

            long now = System.currentTimeMillis();
            boolean verifyDue = now - lastVerify >= VERIFY_MS;
            if (fileChanged || verifyDue) {
                Integer newSetting = readSetting();
                if (newSetting != null && newSetting.intValue() != setting) {
                    setting = newSetting.intValue();
                    desired = mapColorMode(setting);
                    log("setting " + SETTING + "=" + setting + " -> iris mode=" + desired);
                    changed = true;
                }
            }

            if (changed || verifyDue) {
                int cur = readIrisMode();
                if (cur != desired) {
                    applyMode(desired);
                } else if (changed) {
                    log("iris already at mode=" + desired);
                }
                lastVerify = now;
            }
            sleep(POLL_MS);
        }
        log("done");
    }

    private static void sleep(long ms) {
        try { Thread.sleep(ms); } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
