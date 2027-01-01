#!/bin/bash
# Exercise Gio's actual Trash in a private, disposable home.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --ro-bind /etc /etc --tmpfs /home --dir /home/tester \
  --proc /proc --dev /dev --tmpfs /tmp --ro-bind "$PWD/codi_voice" /app/codi_voice \
  --ro-bind "$PWD/tests" /app/tests --chdir /app --clearenv \
  --setenv HOME /home/tester --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 \
  --setenv GIO_USE_VFS local --setenv CODI_RETENTION_QA yes \
  /usr/bin/python3 -Bs -m tests.retention_check
