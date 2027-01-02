#!/bin/bash
# Use a new sound server with exactly two synthetic devices.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
py=${CODI_PYTHON:-${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice/venv/bin/python}
test -x "$py"
tmp=$(mktemp -d /tmp/codi-audio.XXXXXXXX)
child=
cleanup() {
    if [[ -n $child ]]; then
        kill "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
    rm -rf -- "$tmp"
}
trap cleanup EXIT
export PULSE_SERVER="unix:$tmp/native" PULSE_COOKIE="$tmp/cookie"
export PULSE_RUNTIME_PATH="$tmp/pulse" PULSE_STATE_PATH="$tmp/state"
mkdir -p "$tmp/pulse" "$tmp/state"
unset PULSE_SOURCE PULSE_SINK
cat >"$tmp/config.pa" <<EOF
.fail
load-module module-native-protocol-unix socket=$tmp/native
load-module module-null-sink sink_name=qa_input rate=16000 channels=1
load-module module-null-sink sink_name=qa_output rate=16000 channels=1 sink_properties=device.description=Headphones
load-module module-remap-source source_name=qa_speech master=qa_input.monitor channels=1 source_properties=device.description=Microphone
set-default-sink qa_output
set-default-source qa_input.monitor
EOF
root=${CODI_PULSE_ROOT:-/usr}
if [[ ! -x "$root/bin/pulseaudio" ]]; then
    # PipeWire systems need only the binary and modules for this private server.
    (cd "$tmp" && apt-get download pulseaudio && dpkg-deb -x ./pulseaudio_*.deb server)
    root="$tmp/server/usr"
fi
lib="$root/lib/x86_64-linux-gnu"
module=$(find "$root/lib" -name module-null-sink.so -print -quit)
if [[ -z "$module" ]]; then echo "Cannot find the PulseAudio null sink." >&2; exit 1; fi
modules=$(dirname "$module")
LD_LIBRARY_PATH="$lib:$lib/pulseaudio:$modules" XDG_RUNTIME_DIR="$tmp" \
    "$root/bin/pulseaudio" -n -p "$modules" --log-target=stderr --exit-idle-time=-1 \
    --use-pid-file=no --daemonize=no -F "$tmp/config.pa" >"$tmp/server.log" 2>&1 &
child=$!
for i in {1..60}; do
    if [[ -S "$tmp/native" ]] && pactl info >/dev/null 2>&1; then break; fi
    sleep 0.08
done
if [[ ! -S "$tmp/native" ]]; then tail -10 "$tmp/server.log"; exit 1; fi
test "$(pactl get-default-source)" = qa_input.monitor
test "$(pactl get-default-sink)" = qa_output
if [[ ${1:-} == --soundcheck ]]; then
    export CODI_TEST_SOUNDCHECK=1 CODI_TEST_VOICE_ROOT="${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice"
    bash tests/check-gui.sh "$2"
elif [[ ${1:-} == --presence ]]; then
    export CODI_TEST_PRESENCE=1 CODI_TEST_VOICE_ROOT="${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice"
    bash tests/check-gui.sh "$2"
elif [[ ${1:-} == --numbers ]]; then
    export CODI_TEST_NUMBERS=1 CODI_TEST_VOICE_ROOT="${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice"
    bash tests/check-gui.sh "$2"
elif [[ ${1:-} == --work ]]; then
    export CODI_TEST_WORK=1 CODI_TEST_VOICE_ROOT="${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice"
    bash tests/check-gui.sh "$2"
elif [[ ${1:-} == --quick ]]; then
    export CODI_TEST_QUICK=1 CODI_TEST_VOICE_ROOT="${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice"
    bash tests/check-gui.sh "$2"
elif [[ ${1:-} == --dictation ]]; then
    export CODI_TEST_INPUT=1 CODI_TEST_VOICE_ROOT="${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice"
    bash tests/check-gui.sh "$2"
elif [[ ${1:-} == --devices ]]; then
    "$py" -um tests.device_check
elif [[ ${1:-} == --crash ]]; then
    "$py" -um tests.crash_check
elif [[ ${1:-} == --talk ]]; then
    "$py" -um tests.talk_check
elif [[ ${1:-} == --capture ]]; then
    shift
    "$py" -um tests.capture_check "$@"
else
    "$py" -um tests.offline_check
fi
