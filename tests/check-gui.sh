#!/bin/bash
# Exercise real X11 input and GTK on a new display with a disposable home.
set -euo pipefail
umask 077
out=${1:-$(mktemp -d /tmp/codi-screens.XXXXXXXX)}
mkdir -p "$out"
export GUI_TEST
GUI_TEST=$(realpath "$out")
cd "$(dirname "$0")/.."
export CODI_PYTHON=${CODI_PYTHON:-${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice/venv/bin/python}
test -x "$CODI_PYTHON"
tmp=$(mktemp -d /tmp/codi-x11.XXXXXXXX)
cleanup() {
    # A desktop portal can still be unmounting its temporary document view.
    for attempt in {1..20}; do
        if rm -rf --one-file-system -- "$tmp" 2>/dev/null; then return; fi
        sleep 0.1
    done
    rm -rf --one-file-system -- "$tmp"
}
trap cleanup EXIT
export HOME="$tmp/home" XDG_RUNTIME_DIR="$tmp/run" GDK_BACKEND=x11 GIO_USE_VFS=local
mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
unset DBUS_SESSION_BUS_ADDRESS AT_SPI_BUS_ADDRESS NO_AT_BRIDGE XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME WAYLAND_DISPLAY
xvfb-run -a -s '-screen 0 1920x1000x24 -dpi 192 -nolisten tcp -noreset' dbus-run-session -- bash -eu -c '
    export CODI_TEST_DISPLAY="$DISPLAY"
    xfwm4 --compositor=off >"$GUI_TEST/wm.log" 2>&1 &
    wm=$!
    stop_test_manager() {
        # Reap this child before the private bus and display disappear. Otherwise
        # a window manager waiting on those connections can outlive the test.
        kill -TERM "$wm" 2>/dev/null || true
        for attempt in {1..25}; do
            kill -0 "$wm" 2>/dev/null || break
            sleep 0.04
        done
        if jobs -p | grep -qx "$wm"; then
            kill -KILL "$wm" 2>/dev/null || true
        fi
        wait "$wm" 2>/dev/null || true
    }
    trap stop_test_manager EXIT
    for attempt in {1..60}; do
        if xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q "window id # 0x"; then
            break
        fi
        sleep 0.08
    done
    kill -0 "$wm"
    if [[ ${CODI_TEST_PRESENCE:-} == 1 ]]; then export DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS"; fi
    "$CODI_PYTHON" -um tests.desktop_check --output "$GUI_TEST"
'
printf 'Screens written in %s\n' "$GUI_TEST"
