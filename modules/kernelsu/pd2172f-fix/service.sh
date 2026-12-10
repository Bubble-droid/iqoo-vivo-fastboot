#!/system/bin/sh
# PD2172F UDFPS enroll/unlock fix — KernelSU service script
#
# Starts a touch relay daemon after boot. It reads /dev/input/event4 (vivo_ts),
# detects real finger DOWN/UP, and forwards them to the vivo fingerprint HAL
# via sendCommandWithBundle(32534, ...). This restores both enrollment and
# unlock on the GSI, where no vendor FingerprintUI sends cmd 32534.

MODDIR=${0%/*}
DAEMON_JAR="$MODDIR/dex/autoenroll.jar"
FPUI_DEX="$MODDIR/dex/fpui.dex"
PIDFILE="$MODDIR/daemon.pid"
LOG="$MODDIR/daemon.log"
LOG_PREV="$MODDIR/daemon.log.1"
# Log cap while the daemon runs. One previous file is kept, so the module uses
# at most ~2x this. Override by editing this value.
LOG_MAX_KB="${LOG_MAX_KB:-1024}"

# Missing dex means the module was not fully prepared (see README / build.sh).
if [ ! -f "$DAEMON_JAR" ] || [ ! -f "$FPUI_DEX" ]; then
    echo "pd2172f-fix: dex missing, not starting" >&2
    exit 1
fi

# Wait for the input device and the fingerprint HAL to come up.
for i in $(seq 1 60); do
    [ -e /dev/input/event4 ] && break
    sleep 1
done

# Do not start twice.
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    exit 0
fi

# Keep one previous boot's log, then start fresh. Safe here: the PID check
# above guarantees no daemon is writing.
if [ -f "$LOG" ]; then
    mv -f "$LOG" "$LOG_PREV"
fi

# The daemon appends (O_APPEND) so the watchdog can truncate the file in place
# without leaving a sparse hole.
export CLASSPATH="$DAEMON_JAR:$FPUI_DEX"
nohup /system/bin/app_process /system/bin AutoEnroll 0 \
    >>"$LOG" 2>&1 &
echo $! > "$PIDFILE"

# Bound the log while the daemon runs: every 5 minutes, when it exceeds
# LOG_MAX_KB, keep a copy as daemon.log.1 and truncate in place. Truncating
# (not renaming) keeps the daemon's open descriptor valid.
(
    while :; do
        sleep 300
        [ -f "$LOG" ] || continue
        size=$(wc -c < "$LOG" 2>/dev/null | tr -d ' ' || echo 0)
        [ "$size" -gt $((LOG_MAX_KB * 1024)) ] || continue
        cp -f "$LOG" "$LOG_PREV" 2>/dev/null
        : > "$LOG"
    done
) &
