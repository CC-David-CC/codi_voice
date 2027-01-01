#!/bin/bash
# Map only the new Xvfb socket and a synthetic home into an offline sandbox.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
runtime=$(realpath "$1")
venv=$(realpath "$2")
out=$(realpath -m "$3")
mkdir -p "$out"
test -x "$runtime"
test -x "$venv/bin/python"
export terminal_root="$PWD" terminal_runtime="$runtime" terminal_venv="$venv" terminal_out="$out"
xvfb-run -a -s "-screen 0 ${CODI_QA_SCREEN:-1920x1000x24 -dpi 192} -nolisten tcp -noreset" bash -eu -c '
    test "$DISPLAY" != :0
    sock="/tmp/.X11-unix/X${DISPLAY#:}"
    test -S "$sock"
    exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc \
        --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
        --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /tmp --tmpfs /home \
        --ro-bind "$sock" "$sock" --ro-bind "$XAUTHORITY" /tmp/test-cookie \
        --ro-bind "$terminal_runtime" /opt/app-server-under-test --ro-bind "$terminal_venv" /opt/venv \
        --ro-bind "$terminal_root/codi_voice" /app/codi_voice --ro-bind "$terminal_root/tests" /app/tests \
        --ro-bind "$terminal_root/assets" /app/assets --bind "$terminal_out" /opt/results \
        --chdir /app --clearenv --setenv HOME /home/tester --setenv USER tester \
        --setenv XAUTHORITY /tmp/test-cookie --setenv DISPLAY "$DISPLAY" --setenv GDK_BACKEND x11 \
        --setenv PATH /opt/venv/bin:/usr/bin:/bin --setenv CODI_QA 1 --setenv LANG C.UTF-8 \
        --setenv CODI_VTE_QA 1 --setenv GIO_USE_VFS local --setenv XDG_RUNTIME_DIR /tmp/voice-run \
        dbus-run-session -- env G_DEBUG=fatal-criticals /opt/venv/bin/python -um tests.bridge_loopback
'
