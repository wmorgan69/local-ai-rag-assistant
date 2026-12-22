#!/bin/sh
set -eu

cleanup() {
  status=$?
  trap - TERM INT EXIT
  for pid in "${app_pid:-}" "${vnc_pid:-}" "${novnc_pid:-}" "${xvfb_pid:-}"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  for pid in "${app_pid:-}" "${vnc_pid:-}" "${novnc_pid:-}" "${xvfb_pid:-}"; do
    if [ -n "$pid" ]; then
      wait "$pid" 2>/dev/null || true
    fi
  done
  exit "$status"
}
trap cleanup TERM INT EXIT

mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix
chmod 0700 "$XDG_RUNTIME_DIR"
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &
xvfb_pid=$!
sleep 1
x11vnc -display :99 -nopw -listen 127.0.0.1 -rfbport 5900 -shared -forever &
vnc_pid=$!
websockify --web=/usr/share/novnc/ desktop-display:6080 127.0.0.1:5900 &
novnc_pid=$!
/app/AvaloniaApp &
app_pid=$!

while kill -0 "$app_pid" 2>/dev/null \
   && kill -0 "$vnc_pid" 2>/dev/null \
   && kill -0 "$novnc_pid" 2>/dev/null \
   && kill -0 "$xvfb_pid" 2>/dev/null; do
  sleep 1
done
echo "A required desktop component exited" >&2
exit 1
