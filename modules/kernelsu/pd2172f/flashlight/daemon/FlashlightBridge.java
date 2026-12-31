import java.io.BufferedReader;
import java.io.FileReader;
import java.io.FileWriter;
import java.io.InputStreamReader;
import java.text.SimpleDateFormat;
import java.util.Date;

/**
 * PD2172F flashlight brightness bridge (KernelSU root daemon).
 *
 * SystemUI writes Settings.System "flashlight_brightness" (normalized float
 * level / 10) and Settings.Secure "flashlight_enabled" (0/1) when the QS
 * flashlight is toggled or its brightness slider moves. This daemon reads
 * those settings via SettingsProvider and applies the level to the PM8350C
 * torch sysfs.
 */
public class FlashlightBridge {
    private static final String SETTING_BRIGHTNESS = "flashlight_brightness";
    private static final String SETTING_SECURE = "flashlight_enabled";
    private static final String LED_ROOT = "/sys/class/leds/led:";
    private static final String TORCH_0 = LED_ROOT + "torch_0/brightness";
    // leds-qti-flash only strobes configured LEDs when the switch node goes
    // 0 -> 1; writing torch brightness alone configures current but does not
    // turn the LED on.
    private static final String SWITCH_0 = LED_ROOT + "switch_0/brightness";
    // Writing brightness 0 makes the LED core drop the active trigger binding.
    // The vendor camera flash driver resolves leds through torch0_trigger and
    // switch0_trigger, so clearing these nodes must restore their triggers.
    private static final String[] OFF_NODES = {"torch_0", "switch_0"};
    private static final int MAX_LEVEL = 10;
    private static final int TORCH_MAX = 500;
    private static final long POLL_MS = 200;
    private static final SimpleDateFormat TS = new SimpleDateFormat("MM-dd HH:mm:ss");

    private static void log(String msg) {
        System.out.println(TS.format(new Date()) + " " + msg);
        System.out.flush();
    }

    private static String run(String... cmd) {
        Process p = null;
        try {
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
            p.waitFor();
            return sb.toString().trim();
        } catch (Throwable t) {
            return null;
        } finally {
            if (p != null) {
                try { p.destroy(); } catch (Throwable ignored) {}
            }
        }
    }

    private static Integer readInt(String namespace, String key) {
        String out = run("/system/bin/cmd", "settings", "get", namespace, key);
        if (out == null || out.isEmpty() || out.equals("null")) return null;
        try {
            return Integer.parseInt(out);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Float readFloat(String namespace, String key) {
        String out = run("/system/bin/cmd", "settings", "get", namespace, key);
        if (out == null || out.isEmpty() || out.equals("null")) return null;
        try {
            return Float.parseFloat(out);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static boolean write(String path, String value) {
        try (FileWriter w = new FileWriter(path, false)) {
            w.write(value);
            return true;
        } catch (Throwable t) {
            log("write " + path + "=" + value + " failed: " + t);
            return false;
        }
    }

    private static String activeTrigger(String node) {
        try (BufferedReader r = new BufferedReader(
                new FileReader(LED_ROOT + node + "/trigger"))) {
            String line = r.readLine();
            if (line == null) return null;
            int start = line.indexOf('[');
            int end = line.indexOf(']', start + 1);
            if (start < 0 || end < 0) return null;
            String trigger = line.substring(start + 1, end).trim();
            if (trigger.isEmpty() || trigger.equals("none")) return null;
            return trigger;
        } catch (Throwable t) {
            log("read trigger " + node + " failed: " + t);
            return null;
        }
    }

    private static boolean clearNode(String node) {
        String trigger = activeTrigger(node);
        boolean ok = write(LED_ROOT + node + "/brightness", "0");
        if (trigger == null) return ok;
        if (!write(LED_ROOT + node + "/trigger", trigger)) ok = false;
        String restored = activeTrigger(node);
        if (!trigger.equals(restored)) {
            log("restore trigger " + node + "=" + trigger + " failed (now "
                    + restored + ")");
            ok = false;
        }
        return ok;
    }

    private static int clampLevel(float ratio) {
        int level = Math.round(ratio * MAX_LEVEL);
        if (level < 1) level = 1;
        if (level > MAX_LEVEL) level = MAX_LEVEL;
        return level;
    }

    public static void main(String[] args) {
        log("starting");
        int lastLevel = -1;
        boolean lastOn = false;

        while (true) {
            try {
                Integer enabled = readInt("secure", SETTING_SECURE);
                if (enabled != null) {
                    boolean on = enabled == 1;
                    Float bright = readFloat("system", SETTING_BRIGHTNESS);
                    int level = clampLevel(bright == null ? 0.5f : bright);
                    if (on != lastOn || (on && level != lastLevel)) {
                        boolean applied = true;
                        if (on) {
                            int target = Math.round((float) level * TORCH_MAX / MAX_LEVEL);
                            boolean torchOk = write(TORCH_0, Integer.toString(target));
                            boolean switchOk = write(SWITCH_0, "1");
                            if (torchOk && switchOk) {
                                log("on level=" + level + "/" + MAX_LEVEL + " -> " + target);
                            } else {
                                applied = false;
                            }
                        } else {
                            for (String node : OFF_NODES) {
                                if (!clearNode(node)) applied = false;
                            }
                            if (applied) log("off");
                        }
                        // Only update cached state after every write succeeds;
                        // failed writes are retried on the next poll.
                        if (applied) {
                            lastOn = on;
                            lastLevel = on ? level : -1;
                        }
                    }
                }
            } catch (Throwable t) {
                log("loop: " + t);
            }
            try {
                Thread.sleep(POLL_MS);
            } catch (InterruptedException ignored) {
            }
        }
    }
}
