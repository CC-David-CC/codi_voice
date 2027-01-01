#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
runtime=$(realpath "$1")
python_env=$(realpath "$2")
test -x "$runtime"
test -x "$python_env/bin/python"
exec bwrap --die-with-parent --new-session --unshare-net --unshare-pid --unshare-ipc \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /tmp --tmpfs /home \
  --ro-bind "$runtime" /opt/app-server-under-test --ro-bind "$python_env" /opt/venv \
  --ro-bind "$PWD/codi_voice" /app/codi_voice --ro-bind "$PWD/tests" /app/tests \
  --chdir /app --clearenv --setenv HOME /home/tester --setenv USER tester \
  --setenv PATH /opt/venv/bin:/usr/bin:/bin --setenv CODI_QA 1 --setenv LANG C.UTF-8 \
  --setenv CODI_REVIEW_QA "${CODI_REVIEW_QA:-}" --setenv XDG_RUNTIME_DIR /tmp/voice-run /opt/venv/bin/python -um tests.bridge_loopback
