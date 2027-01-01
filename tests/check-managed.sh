#!/bin/bash
# A private root inside a new namespace. No host policy, keyring or /opt is used.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
release=${1:-}
test "$EUID" -ne 0
tmp=$(mktemp -d "${CODI_TEST_DISK:-/tmp}/codi-release.XXXXXXXX")
trap 'rm -rf --one-file-system -- "$tmp"' EXIT
extra=()
if [[ -n "$release" ]]; then
    test -s "$release/manifest.json"
    extra+=(--ro-bind "$(realpath "$release")" /unsigned)
    if [[ ${CODI_TEST_GUI:-} = 1 ]]; then
        extra+=(--ro-bind "$(command -v Xvfb)" /qa/Xvfb)
    fi
fi
bwrap --die-with-parent --new-session --unshare-user --uid 0 --gid 0 \
    --unshare-net --unshare-pid --unshare-ipc --unshare-uts \
    --tmpfs /usr --ro-bind /usr/bin /usr/bin --ro-bind /usr/lib /usr/lib --ro-bind /usr/lib64 /usr/lib64 \
    --ro-bind /usr/share /usr/share --ro-bind /usr/libexec /usr/libexec \
    --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /usr/local --tmpfs /etc --ro-bind /usr/lib/os-release /etc/os-release \
    --ro-bind /etc/ld.so.cache /etc/ld.so.cache --ro-bind /etc/fonts /etc/fonts \
    --tmpfs /home --dir /home/tester --tmpfs /tmp --proc /proc --dev /dev \
    --bind "$tmp" /opt --ro-bind "$PWD/tools/codi_admin.py" /qa/codi_admin.py \
    --ro-bind "$PWD/codi_voice/policy_schema.py" /qa/policy_schema.py \
    --ro-bind "$PWD/tests/admin_fixture.py" /qa/admin_fixture.py \
    --ro-bind "$PWD/tests/release_smoke.py" /qa/release_smoke.py \
    --ro-bind "$PWD/docs/policies" /fixtures "${extra[@]}" \
    --clearenv --chdir /qa --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv LANG C.UTF-8 \
    --setenv GNUPGHOME /tmp/key --setenv HOME /home/tester --setenv CODI_MANAGED_TEST yes \
    /usr/bin/python3 -I -B /qa/admin_fixture.py
