#!/bin/sh
# Start the local Vaani server in the background.  Usage: scripts/start.sh   (PORT=8001 to change)
cd "$(dirname "$0")/.." || exit 1
PORT="${PORT:-8000}"
PIDFILE=".run/server.pid"
LOG=".run/server.log"

[ -x .venv/bin/uvicorn ] || { echo "No .venv found. See 'Run locally' in README.md."; exit 1; }
[ -f .env ] || { echo "No .env found. Copy .env.example to .env and fill it in."; exit 1; }

if [ -f "$PIDFILE" ] && ps -p "$(cat "$PIDFILE")" -o command= | grep -q "uvicorn app.main:app"; then
    echo "Already running (PID $(cat "$PIDFILE")). Run scripts/stop.sh first."
    exit 1
fi
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $PORT is already in use by another process."
    exit 1
fi

mkdir -p .run
nohup .venv/bin/uvicorn app.main:app --reload --port "$PORT" >"$LOG" 2>&1 &
PID=$!
echo "$PID" >"$PIDFILE"

i=0
while [ "$i" -lt 30 ]; do
    if curl -fs -o /dev/null --max-time 2 "http://localhost:$PORT/"; then
        echo "Vaani is running at http://localhost:$PORT (PID $PID). Log: $LOG"
        exit 0
    fi
    kill -0 "$PID" 2>/dev/null || break
    sleep 1
    i=$((i + 1))
done

echo "Server did not start. Last log lines:"
tail -20 "$LOG"
kill "$PID" 2>/dev/null
rm -f "$PIDFILE"
exit 1
