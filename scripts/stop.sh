#!/bin/sh
# Stop the local Vaani server started by scripts/start.sh.
cd "$(dirname "$0")/.." || exit 1
PIDFILE=".run/server.pid"

[ -f "$PIDFILE" ] || { echo "Not running (no $PIDFILE)."; exit 0; }
PID="$(cat "$PIDFILE")"

# The PID may have been reused by another program since the server exited.
if ! ps -p "$PID" -o command= | grep -q "uvicorn app.main:app"; then
    echo "Not running (removing stale $PIDFILE)."
    rm -f "$PIDFILE"
    exit 0
fi

kill "$PID"
i=0
while kill -0 "$PID" 2>/dev/null; do
    if [ "$i" -ge 10 ]; then
        echo "Server (PID $PID) did not stop after 10 seconds."
        exit 1
    fi
    sleep 1
    i=$((i + 1))
done

rm -f "$PIDFILE"
echo "Vaani stopped."
