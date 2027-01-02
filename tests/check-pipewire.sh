#!/bin/bash
# A dedicated PipeWire session without host devices, a network or a desktop.
set -euo pipefail
umask 077
PCM=${CODI_PCM:-${XDG_DATA_HOME:-"$HOME/.local/share"}/codi-voice/engines/pulse/codi-pcm}
test -x "$PCM"
repo=$(cd "$(dirname "$0")/.." && pwd)
timeout 35 bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc \
  --unshare-user --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --tmpfs /etc --tmpfs /home --tmpfs /run --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind "$repo/codi_voice" /app/codi_voice --ro-bind "$repo/tests/playback_check.py" /app/playback_check.py \
  --proc /proc --dev /dev --tmpfs /tmp --ro-bind "$PCM" /app/codi-pcm --chdir /app --clearenv \
  --setenv HOME /home/tester --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv XDG_RUNTIME_DIR /tmp/session --dir /tmp/session --setenv GIO_USE_VFS local \
  dbus-run-session -- bash -euo pipefail -c '
 mkdir -p -m700 "$HOME"
 chmod 700 "$XDG_RUNTIME_DIR"
 test ! -e /dev/snd
 pipewire >/tmp/server 2>&1 &
 a=$!
 pipewire-pulse >/tmp/pulse 2>&1 &
 b=$!
 wireplumber >/tmp/wp 2>&1 &
 c=$!
 trap "kill $a $b $c 2>/dev/null || true" EXIT
 for i in {1..80};do if pactl info >/dev/null 2>&1; then break; fi; sleep 0.07;done
 pactl info|grep Server
 sink=$(pactl load-module module-null-sink sink_name=qa_output channels=1 rate=16000)
 pactl load-module module-null-sink sink_name=qa_fallback channels=1 rate=16000 >/dev/null
 sleep .6
 pactl list short sources
 ./codi-pcm record qa_output.monitor 16000 1 QA >/tmp/pcm &
 r=$!
 python3 -c "import sys;sys.stdout.buffer.write(bytes([45,9,211,246])*160000)" >/tmp/test
 ./codi-pcm play qa_output 16000 1 QA </tmp/test &
 p=$!
 sleep 1
 pactl list short source-outputs; pactl list short sink-inputs
 python3 -c "import pathlib;assert any(pathlib.Path(\"/tmp/pcm\").read_bytes())"
 kill -0 "$r" "$p"
 pactl unload-module "$sink"
 sleep 1
 pactl list short source-outputs;pactl list short sink-inputs
 if kill -0 "$r" 2>/dev/null || kill -0 "$p" 2>/dev/null;then echo "Device did not stop";exit 2;fi
 test -z "$(pactl list short source-outputs)"
 test -z "$(pactl list short sink-inputs)"
 if ./codi-pcm play qa_output 16000 1 Absent </tmp/test; then exit 3; fi
 echo "Audio reached the selected monitor. PipeWire stopped both streams on unplug."
 # Disable rate conversion only in this private sound server. A resampler
 # would alter the source samples before the byte comparison.
 pw-metadata -n settings 0 clock.force-rate 16000 >/dev/null
 pactl load-module module-null-sink sink_name=qa_output channels=1 rate=16000 >/dev/null
 sleep .6
 python3 -B playback_check.py
'
