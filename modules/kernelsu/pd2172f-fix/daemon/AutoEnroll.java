import java.lang.reflect.*;
import java.io.*;
import java.nio.*;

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

    public static void main(String[] args) {
        int seconds = args.length > 0 ? Integer.parseInt(args[0]) : 0;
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
        } catch (Throwable t) {
            System.out.println("INIT ERR: " + t);
            t.printStackTrace();
            return;
        }

        final int DOWN = 0, UP = 1;
        int x = 0, y = 0;
        boolean fingerDown = false;
        int downCount = 0;
        // seconds<=0 => run forever
        long deadline = seconds > 0 ? System.currentTimeMillis() + seconds * 1000L : Long.MAX_VALUE;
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
                if (type != 3) continue; // ABS
                if (code == 0x35) { x = value; }        // ABS_MT_POSITION_X
                else if (code == 0x36) { y = value; }   // ABS_MT_POSITION_Y
                else if (code == 0x39) {                // ABS_MT_TRACKING_ID
                    if (value == -1 && fingerDown) {
                        fingerDown = false;
                        fire(UP, x, y);
                        System.out.println("UP   raw=(" + x + "," + y + ")");
                    } else if (value != -1 && !fingerDown && x > 0 && y > 0) {
                        // x>0 && y>0 filters the first-frame (0,0) spurious event.
                        fingerDown = true;
                        downCount++;
                        System.out.println("DOWN raw=(" + x + "," + y + ") #" + downCount);
                        fire(DOWN, x, y);
                    }
                }
            }
        } catch (Throwable t) {
            System.out.println("READ ERR: " + t);
            t.printStackTrace();
        }
        System.out.println("DONE downs=" + downCount);
    }

    // Raw touch coords -> physical pixels: raw/7.68 (x max 11058/1440, y max 24575/3200)
    static void fire(int state, int rawX, int rawY) {
        try {
            int px = Math.round(rawX / 7.68f);
            int py = Math.round(rawY / 7.68f);
            String bundle = px + " " + py;
            Object rc = sendCmd.invoke(proxy, 32534, (long)state, 0L, bundle);
            System.out.println("  sent 32534 extras=" + state + " bundle=\"" + bundle + "\" rc=" + rc);
        } catch (Throwable t) {
            System.out.println("  SEND ERR: " + t);
        }
    }
}
