#!/system/bin/sh

# Do not block Android init while the PMIC power-supply node is being created.
# Health is useful to the UI but is not part of metadata or FBE decryption.

battery_path=/sys/class/power_supply/battery
attempt=0
max_attempts=100

while [ ! -e "${battery_path}" ] && [ "${attempt}" -lt "${max_attempts}" ]; do
    sleep 0.1
    attempt=$((attempt + 1))
done

# Some PMIC fuel gauges register with type "Unknown" instead of "Battery".
# healthd and TWRP only look for the "Battery" type, so bind a one-line file
# over the sysfs attribute before the health service starts.
if [ ! -e "${battery_path}" ]; then
    for supply in /sys/class/power_supply/*; do
        [ -r "${supply}/type" ] || continue
        if [ "$(cat "${supply}/type" 2>/dev/null)" = "Battery" ]; then
            battery_path="${supply}"
            break
        fi
    done
fi

if [ ! -e "${battery_path}" ]; then
    for supply in /sys/class/power_supply/*; do
        [ -r "${supply}/capacity" ] && [ -r "${supply}/status" ] || continue
        [ "$(cat "${supply}/type" 2>/dev/null)" = "Unknown" ] || continue
        if mount --bind /system/etc/twrp-battery-type "${supply}/type" 2>/dev/null; then
            battery_path="${supply}"
            echo "I:battery_wait: bound Battery type over ${supply##*/}" >> /tmp/recovery.log
            break
        fi
    done
fi

if [ -e "${battery_path}" ]; then
    echo "I:battery_wait: ready after ${attempt} attempts" >> /tmp/recovery.log
else
    echo "E:battery_wait: timed out after ${max_attempts} attempts" >> /tmp/recovery.log
fi

# Start the services even after a timeout so devices without this exact sysfs
# path retain the health implementation's own fallback behavior.
setprop twrp.battery.ready true

# Keep /firmware mounted for the rest of the session. The qca6490 WLAN driver
# reloads amss20.bin from /firmware/image every time userspace powers the chip
# on; unmounting it here made the first Wi-Fi start work and every later
# start/stop cycle fail with an MHI timeout because the firmware was no longer
# reachable.
