#!/bin/bash
# Never install a fixture into the host's /etc. Both the home and /etc are scratch filesystems.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc \
  --unshare-user --uid 0 --gid 0 --ro-bind /usr /usr --symlink usr/bin /bin \
  --symlink usr/lib /lib --symlink usr/lib64 /lib64 --tmpfs /etc --tmpfs /home \
  --proc /proc --dev /dev --tmpfs /tmp --ro-bind "$PWD/codi_voice" /app/codi_voice \
  --ro-bind "$PWD/docs/policies" /fixtures --chdir /app --clearenv \
  --setenv HOME /home/tester --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 \
  bash -euo pipefail -c '
  mkdir -m700 "$HOME"
  app() { python3 -m codi_voice "$@"; }
  deny() {
    result=0
    app "$@" >/tmp/out 2>&1 || result=$?
    if [[ "$result" != 2 ]]; then echo "Expected a refusal for $*";exit 1; fi
    test ! -e "$HOME/.local"
  }
  app --policy | grep -q personal
  mkdir /etc/codi-voice
  deny --policy
  for fixture in /fixtures/*.json; do
    app --check-policy "$fixture" >/tmp/expected
    cp "$fixture" /etc/codi-voice/policy.json
    app --policy >/tmp/effective
    cmp /tmp/expected /tmp/effective
    deny --screen
    case "$fixture" in
      */shared.json) deny --notes; deny --chats; deny --dictate; deny --recordings; deny --probe-assistants; deny --support ;;
      */local.json)
        deny --chats
        deny --probe-assistants
        result=0
        app --support >/tmp/report || result=$?
        test "$result" = 1
        test ! -e "$HOME/.local"
        grep -q "managed" /tmp/report
        ! grep -q "/home" /tmp/report
        ;;
      */history.json) deny --dictate ;;
    esac
    echo "Verified policy $(basename "$fixture")"
  done
  chmod 0664 /etc/codi-voice/policy.json
  deny --policy
  chmod 0644 /etc/codi-voice/policy.json
  printf bad >/etc/codi-voice/policy.json
  deny --policy
  echo "Missing, writable and malformed deployment configurations stopped before opening user data."
'
