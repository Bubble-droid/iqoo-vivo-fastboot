#!/system/bin/sh
# PD2172F UDFPS enroll/unlock fix — KernelSU service script
#
# Starts a touch relay daemon after boot. It reads /dev/input/event4 (vivo_ts),
# detects real finger DOWN/UP inside the runtime UDFPS sensor area, and forwards
# them to the vivo fingerprint HAL via sendCommandWithBundle(32534, ...) only
# while the screen is awake and the keyguard, Settings enrollment UI, or a
# fingerprint authentication session is active, or while the screen is off and
# pocket detection is not active. Other touches are ignored silently. This
# restores both enrollment and unlock on the GSI, where no vendor
# FingerprintUI sends cmd 32534.

MODDIR=${0%/*}
DAEMON_JAR="$MODDIR/dex/autoenroll.jar"
FPUI_DEX="$MODDIR/dex/fpui.dex"
PIDFILE="$MODDIR/daemon.pid"
LOG="$MODDIR/daemon.log"
LOG_PREV="$MODDIR/daemon.log.1"
CRASHLOG="$MODDIR/crash.log"
CRASHES="$MODDIR/daemon.crashes"
# Log cap while the daemon runs. One previous file is kept, so the module uses
# at most ~2x this. Override by editing this value.
LOG_MAX_KB="${LOG_MAX_KB:-1024}"

# vivo touch driver gesture nodes. Double-tap gesture mode must never stay on
# when this script exits or the module is stopped; restore normal mode in the
# tested order (lcd_on first, then gesture).
LCD_ON_NODE=/sys/class/vts/vivo_ts/status/lcd_on
GESTURE_NODE=/sys/class/vts/vivo_ts/status/gesture
restore_gesture_normal() {
    [ -e "$LCD_ON_NODE" ] && echo 1 >"$LCD_ON_NODE" 2>/dev/null
    [ -e "$GESTURE_NODE" ] && echo 0 >"$GESTURE_NODE" 2>/dev/null
    return 0
}
trap 'restore_gesture_normal' EXIT
trap 'restore_gesture_normal; exit 0' INT TERM
restore_gesture_normal

# --- module description status -----------------------------------------------
# KernelSU Manager shows module.prop's description. Keep the shipped text and
# put one short status in front of it, so the status stays visible even when
# the text is ellipsized. Strip an older status first: the file survives boots
# and must not grow on every start.
DESC_BASE=$(sed -n 's/^description=//p' "$MODDIR/module.prop" | head -n 1)
DESC_BASE=$(printf '%s\n' "$DESC_BASE" | sed 's/^\[[^]]*\] //')
DESC_LAST=""

set_description() {
    desc="[$1] $DESC_BASE"
    [ "$desc" = "$DESC_LAST" ] && return 0
    awk -v d="$desc" '
        /^description=/ { print "description=" d; next }
        { print }
    ' "$MODDIR/module.prop" >"$MODDIR/module.prop.tmp" &&
        mv -f "$MODDIR/module.prop.tmp" "$MODDIR/module.prop"
    DESC_LAST="$desc"
}

# Missing dex means the module was not fully prepared (see README / build.sh).
if [ ! -f "$DAEMON_JAR" ] || [ ! -f "$FPUI_DEX" ]; then
    echo "pd2172f-udfps: dex missing, not starting" >&2
    set_description "not started: dex missing"
    exit 1
fi

# Wait for the input device and the fingerprint HAL to come up.
for i in $(seq 1 60); do
    [ -e /dev/input/event4 ] && break
    sleep 1
done

# Do not start twice.  Check the command line, not just the PID: the PID file
# survives reboots, so its PID can be reused by an unrelated process, and a
# bare kill -0 check would then wrongly skip the daemon for the whole boot.
daemon_running() {
    pid=$(cat "$PIDFILE" 2>/dev/null) || return 1
    [ -n "$pid" ] || return 1
    [ -r "/proc/$pid/cmdline" ] || return 1
    tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'AutoEnroll'
}

if daemon_running; then
    exit 0
fi
rm -f "$PIDFILE"

# Keep one previous boot's log, then start fresh.
if [ -f "$LOG" ]; then
    mv -f "$LOG" "$LOG_PREV"
fi
echo 0 >"$CRASHES"
set_description "starting"

# Run the daemon under a supervisor. It is meant to run forever (seconds=0),
# so any exit while the phone is up is a crash or a shutdown. Record the exit
# status and the tail of the log to crash.log, then restart: a dead daemon
# means fingerprint silently stops working. The status loop below reports the
# state in the module description.
(
    while :; do
        export CLASSPATH="$DAEMON_JAR:$FPUI_DEX"
        nohup /system/bin/app_process /system/bin AutoEnroll 0 \
            >>"$LOG" 2>&1 &
        pid=$!
        echo "$pid" >"$PIDFILE"
        wait "$pid"
        rc=$?
        {
            echo "---- $(date '+%Y-%m-%d %H:%M:%S') exit=$rc"
            tail -n 20 "$LOG"
        } >>"$CRASHLOG" 2>/dev/null
        # Keep the crash log small; the newest records matter most.
        if [ "$(wc -c <"$CRASHLOG" 2>/dev/null || echo 0)" -gt 4096 ]; then
            tail -c 4096 "$CRASHLOG" >"$CRASHLOG.tmp" &&
                mv -f "$CRASHLOG.tmp" "$CRASHLOG"
        fi
        n=$(cat "$CRASHES" 2>/dev/null || echo 0)
        echo $((n + 1)) >"$CRASHES"
        sleep 5
    done
) &

# Report the daemon state in module.prop. Only write when it changes, so the
# file is not rewritten every poll. "restarted xN" keeps crash history visible
# while the daemon runs again after a failure.
(
    sleep 3
    while :; do
        if daemon_running; then
            crashes=$(cat "$CRASHES" 2>/dev/null || echo 0)
            extra=""
            [ "$crashes" -gt 0 ] && extra=", restarted x$crashes"
            set_description "running, PID $(cat "$PIDFILE")$extra"
        else
            last=$(grep '^---- ' "$CRASHLOG" 2>/dev/null | tail -n 1)
            if [ -n "$last" ]; then
                set_description "stopped, ${last#---- }"
            else
                set_description "stopped"
            fi
        fi
        sleep 15
    done
) &

# Bound the log while the daemon runs: every 5 minutes, when it exceeds
# LOG_MAX_KB, keep a copy as daemon.log.1 and truncate in place. Truncating
# (not renaming) keeps the daemon's open descriptor valid.
(
    while :; do
        sleep 300
        [ -f "$LOG" ] || continue
        size=$(wc -c <"$LOG" 2>/dev/null | tr -d ' ' || echo 0)
        [ "$size" -gt $((LOG_MAX_KB * 1024)) ] || continue
        cp -f "$LOG" "$LOG_PREV" 2>/dev/null
        : >"$LOG"
    done
) &
