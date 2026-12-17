#!/system/bin/sh
# PD2172F display color mode fix — KernelSU service script
#
# Starts a root daemon after boot. It watches Settings.System display_color_mode
# (Natural/Boosted/Saturated) and applies the matching Pixelworks Iris gamut
# mode through /vendor/bin/irisConfig.

MODDIR=${0%/*}
DAEMON_JAR="$MODDIR/dex/displaycolor.jar"
PIDFILE="$MODDIR/daemon.pid"
LOG="$MODDIR/daemon.log"
LOG_PREV="$MODDIR/daemon.log.1"
CRASHLOG="$MODDIR/crash.log"
CRASHES="$MODDIR/daemon.crashes"
LOG_MAX_KB="${LOG_MAX_KB:-256}"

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

if [ ! -f "$DAEMON_JAR" ]; then
    echo "pd2172f-display-color: dex missing, not starting" >&2
    set_description "not started: dex missing"
    exit 1
fi

daemon_running() {
    pid=$(cat "$PIDFILE" 2>/dev/null) || return 1
    [ -n "$pid" ] || return 1
    [ -r "/proc/$pid/cmdline" ] || return 1
    tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'DisplayColor'
}

if daemon_running; then
    exit 0
fi
rm -f "$PIDFILE"

if [ -f "$LOG" ]; then
    mv -f "$LOG" "$LOG_PREV"
fi
echo 0 >"$CRASHES"
set_description "starting"

(
    while :; do
        export CLASSPATH="$DAEMON_JAR"
        nohup /system/bin/app_process /system/bin DisplayColor 0 \
            >>"$LOG" 2>&1 &
        pid=$!
        echo "$pid" >"$PIDFILE"
        wait "$pid"
        rc=$?
        {
            echo "---- $(date '+%Y-%m-%d %H:%M:%S') exit=$rc"
            tail -n 20 "$LOG"
        } >>"$CRASHLOG" 2>/dev/null
        if [ "$(wc -c <"$CRASHLOG" 2>/dev/null || echo 0)" -gt 4096 ]; then
            tail -c 4096 "$CRASHLOG" >"$CRASHLOG.tmp" &&
                mv -f "$CRASHLOG.tmp" "$CRASHLOG"
        fi
        n=$(cat "$CRASHES" 2>/dev/null || echo 0)
        echo $((n + 1)) >"$CRASHES"
        sleep 5
    done
) &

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
