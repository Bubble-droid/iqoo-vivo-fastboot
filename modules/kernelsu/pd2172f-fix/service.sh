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

export CLASSPATH="$DAEMON_JAR:$FPUI_DEX"
nohup /system/bin/app_process /system/bin AutoEnroll 0 \
    >"$MODDIR/daemon.log" 2>&1 &
echo $! > "$PIDFILE"
