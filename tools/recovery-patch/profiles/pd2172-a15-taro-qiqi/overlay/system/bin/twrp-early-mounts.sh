#!/system/bin/sh

# TWRP stores its settings under /persist/TWRP and reads the kernel clock
# offset from /mnt/vendor/persist/time. Both live on the persist partition, but
# TWRP only mounts it on demand, long after it has read the clock offset and
# before it loads settings. Mount it once here, expose the same tree at both
# paths, and clamp a persisted brightness that exceeds the panel maximum.
#
# The 4095 value is TWRP's compile-time TW_MAX_BRIGHTNESS. Panels with a lower
# max_brightness ignore it and stay dark, so replace it with the real maximum.

persist_dev=/dev/block/bootdevice/by-name/persist
settings_mnt=/persist
time_mnt=/mnt/vendor/persist

# The super partition may or may not carry product and system_ext. Some
# firmware (including the one this port was built on) removes them, and a fstab
# entry for a missing logical partition still shows up on the mount page and
# fails when tapped. Read the metadata before TWRP starts and register each
# partition only when it is really there. The dump goes through lpdumpd because
# the client has no local parser; if it cannot be reached the optional
# partitions are simply left out, which is the safe default.
register_optional_partition() {
    name=$1
    super_dev=/dev/block/bootdevice/by-name/super

    [ -e "${super_dev}" ] || return 0
    [ -x /sbin/lpdump ] || return 0
    if grep -q "^/dev/block/mapper/${name} " /etc/recovery.fstab 2>/dev/null; then
        return 0
    fi
    if /sbin/lpdump "${super_dev}" 2>/dev/null | grep -q "Name: ${name}$"; then
        printf '/dev/block/mapper/%s /%s auto ro wait\n' "${name}" "${name}" >> /etc/recovery.fstab
    fi
}

if [ -x /system/bin/lpdumpd ]; then
    /system/bin/start lpdumpd >/dev/null 2>&1 || true
    attempt=0
    while [ "${attempt}" -lt 20 ]; do
        if /sbin/lpdump /dev/block/bootdevice/by-name/super 2>/dev/null | grep -q "Name: "; then
            break
        fi
        attempt=$((attempt + 1))
        sleep 0.1
    done
    register_optional_partition product
    register_optional_partition system_ext
fi

attempt=0
while [ ! -e "${persist_dev}" ] && [ "${attempt}" -lt 50 ]; do
    attempt=$((attempt + 1))
    sleep 0.1
done

if [ ! -e "${persist_dev}" ]; then
    exit 0
fi

if ! grep -q " ${settings_mnt} " /proc/mounts; then
    mkdir -p "${settings_mnt}"
    mount -t ext4 -o rw,nosuid,nodev,barrier=1 "${persist_dev}" "${settings_mnt}" 2>/dev/null
fi

if grep -q " ${settings_mnt} " /proc/mounts && ! grep -q " ${time_mnt} " /proc/mounts; then
    mkdir -p "${time_mnt}"
    mount --bind "${settings_mnt}" "${time_mnt}" 2>/dev/null
fi

# TWRP's compiled defaults ask for long buzzes (the donor build used 30 for all
# three). The settings file is the only place to lower them without rebuilding
# recovery, so seed a missing file and append the keys when absent. Existing
# values of 30 are migrated once; a marker keeps a later choice of 30 intact.
# The file is a little-endian stream:
#   uint32 version (0x00010010), then uint16 key_len, key (NUL), uint16
#   value_len, value (NUL). xxd converts the new entries back to bytes.
append_setting() {
    awk -v k="$2" -v v="$3" 'BEGIN {
        for (i = 32; i < 127; i++) ord[sprintf("%c", i)] = i
        n = length(k) + 1
        printf "%02x%02x", n % 256, int(n / 256)
        for (i = 1; i <= length(k); i++) printf "%02x", ord[substr(k, i, 1)]
        printf "00"
        n = length(v) + 1
        printf "%02x%02x", n % 256, int(n / 256)
        for (i = 1; i <= length(v); i++) printf "%02x", ord[substr(v, i, 1)]
        printf "00"
    }' | xxd -r -p >> "$1"
}

apply_vibrate_defaults() {
    settings_file=$1
    marker="${settings_mnt}/TWRP/.vibrate_defaults_v1"

    if [ ! -f "${settings_file}" ]; then
        mkdir -p "$(dirname "${settings_file}")"
        printf '10000100' | xxd -r -p > "${settings_file}" || return 0
        for key in tw_button_vibrate tw_keyboard_vibrate tw_action_vibrate; do
            append_setting "${settings_file}" "${key}" 20
        done
        chmod 0664 "${settings_file}"
        return 0
    fi

    # Only touch a file whose version header is the one this TWRP understands;
    # appending to a future/foreign format would make TWRP discard all settings.
    header=$(dd if="${settings_file}" bs=1 count=4 2>/dev/null | xxd -p | tr -d '\n')
    [ "${header}" = "10000100" ] || return 0

    for key in tw_button_vibrate tw_keyboard_vibrate tw_action_vibrate; do
        key_line=$(grep -aob "${key}" "${settings_file}" 2>/dev/null | head -n 1)
        if [ -z "${key_line}" ]; then
            append_setting "${settings_file}" "${key}" 20
            continue
        fi
        [ -e "${marker}" ] && continue
        # Only a two-character value such as 30 or 15 can become 20 without
        # changing the entry length. The value length sits one byte past the
        # key's NUL and is 3 when the string has two characters.
        value_len_offset=$(( ${key_line%%:*} + ${#key} + 1 ))
        value_len=$(dd if="${settings_file}" bs=1 skip="${value_len_offset}" count=2 2>/dev/null | od -An -tu2 | tr -d ' \n')
        if [ "${value_len}" = "3" ]; then
            printf '20' | dd of="${settings_file}" bs=1 seek="$((value_len_offset + 2))" conv=notrunc 2>/dev/null
        fi
    done
    mkdir -p "$(dirname "${marker}")"
    touch "${marker}"
}

settings="${settings_mnt}/TWRP/.twrp_settings"
if [ -f "${settings}" ]; then
    for backlight in /sys/class/backlight/*/max_brightness; do
        [ -r "${backlight}" ] || continue
        max=$(cat "${backlight}" 2>/dev/null)
        case "${max}" in
            ''|*[!0-9]*) continue ;;
        esac
        if [ "${max}" -lt 4095 ] && grep -aq "4095" "${settings}"; then
            sed -i "s/4095/${max}/g" "${settings}"
        fi
        break
    done

    # /system is a GSI ext4 image with the shared_blocks feature and /vendor is
    # erofs, so both can only ever be mounted read-only. TWRP still switches
    # them to read-write when tw_mount_system_ro is 0 and then fails with
    # EINVAL. The settings file stores each value as
    #   uint16 key_len, key (NUL terminated), uint16 value_len, value (NUL
    #   terminated)
    # so the value byte sits right after the key and its length. Overwrite the
    # one byte in place; the length never changes.
    key=tw_mount_system_ro
    key_line=$(grep -aob "${key}" "${settings}" 2>/dev/null | head -n 1)
    if [ -n "${key_line}" ]; then
        key_offset=${key_line%%:*}
        value_offset=$((key_offset + ${#key} + 3))
        current=$(dd if="${settings}" bs=1 skip="${value_offset}" count=1 2>/dev/null)
        if [ "${current}" = "0" ] || [ "${current}" = "2" ]; then
            printf '1' | dd of="${settings}" bs=1 seek="${value_offset}" conv=notrunc 2>/dev/null
        fi
    fi
fi

apply_vibrate_defaults "${settings}"
