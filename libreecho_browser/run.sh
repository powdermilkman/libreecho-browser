#!/usr/bin/with-contenv bash
# Starts the virtual screen, the browser, the VNC server for the live view and
# the API. If any of them stops, the add-on stops, and the Supervisor's
# watchdog (or the person) starts it again.
set -euo pipefail

SCREEN=$(python3 -c 'import json;print(json.load(open("/data/options.json")).get("screen","1280x800"))' 2>/dev/null || echo 1280x800)
WIDTH=${SCREEN%x*}
HEIGHT=${SCREEN#*x}
PROFILE=/data/profile
export DISPLAY=:1

mkdir -p "$PROFILE"
# A browser that was stopped hard leaves its lock behind and won't start again.
rm -f "$PROFILE"/Singleton*

Xvfb :1 -screen 0 "${WIDTH}x${HEIGHT}x24" -nolisten tcp &
for _ in $(seq 50); do [ -e /tmp/.X11-unix/X1 ] && break; sleep 0.1; done
matchbox-window-manager -use_titlebar no &

# Root in a container: Chromium's own sandbox needs privileges the add-on
# doesn't have. The debugging port listens on 127.0.0.1 only.
chromium \
    --no-sandbox \
    --user-data-dir="$PROFILE" \
    --remote-debugging-address=127.0.0.1 \
    --remote-debugging-port=9222 \
    --no-first-run \
    --no-default-browser-check \
    --disable-dev-shm-usage \
    --disable-gpu \
    --password-store=basic \
    --log-level=3 \
    --window-position=0,0 \
    --window-size="${WIDTH},${HEIGHT}" \
    about:blank &

x11vnc -display :1 -rfbport 5900 -localhost -nopw -forever -shared -quiet &

python3 /app/server.py &

wait -n
echo "A part of the browser stopped; stopping the add-on." >&2
exit 1
