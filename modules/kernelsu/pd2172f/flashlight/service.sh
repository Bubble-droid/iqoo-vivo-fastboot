#!/system/bin/sh
# PD2172F flashlight brightness bridge — KernelSU service script
#
# Starts a root daemon that watches Settings.System flashlight_brightness and
# Settings.Secure flashlight_enabled, then applies the level to the torch sysfs.

MODDIR=${0%/*}
DAEMON_JAR="$MODDIR/dex/flashlight.jar"
PIDFILE="$MODDIR/daemon.pid"
LOG="$MODDIR/daemon.log"
CRASHLOG="$MODDIR/crash.log"

DESC_BASE=$(sed -n 's/^description=//p' "$MODDIR/module.prop" | head -n 1)
DESC_BASE=$(printf '%s\n' "$DESC_BASE" | sed 's/^\[[^]]*\] //')
DESC_LAST=""

# Keep a single supervisor even if service.sh is invoked more than once.
# KernelSU's busybox flock supports FILE + command; toybox flock only takes fd.
if [ "$1" != "__run" ]; then
    /data/adb/ksu/bin/busybox flock -n "$MODDIR/daemon.lock" \
        /system/bin/sh "$MODDIR/service.sh" __run </dev/null >/dev/null 2>&1 &
    exit 0
fi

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

if [ ! -f "$DAEMON_JAR" ]; then
    echo "pd2172f-flashlight: dex missing, not starting" >&2
    set_description "not started: dex missing"
    exit 1
fi

daemon_running() {
    pid=$(cat "$PIDFILE" 2>/dev/null) || return 1
    [ -n "$pid" ] || return 1
    [ -r "/proc/$pid/cmdline" ] || return 1
    tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'FlashlightBridge'
}

if daemon_running; then
    exit 0
fi
rm -f "$PIDFILE"

(
    while :; do
        export CLASSPATH="$DAEMON_JAR"
        nohup /system/bin/app_process /system/bin FlashlightBridge \
            >>"$LOG" 2>&1 &
        pid=$!
        echo "$pid" >"$PIDFILE"
        wait "$pid"
        rc=$?
        {
            echo "---- $(date '+%Y-%m-%d %H:%M:%S') exit=$rc"
            tail -n 20 "$LOG"
        } >>"$CRASHLOG" 2>/dev/null
        sleep 5
    done
) &

(
    sleep 3
    while :; do
        if daemon_running; then
            set_description "running, PID $(cat "$PIDFILE")"
        else
            set_description "stopped"
        fi
        sleep 15
    done
) &
