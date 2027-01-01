"""Deployment controls for Codi Voice. OS isolation is the administrator's job.

Pin the trusted launch policy and stop on a change. There is no user-selectable override.
--shared only narrows capabilities. Bad configuration stops the application
before personal data, D-Bus dispatch, a sound device or an assistant is opened.
"""

from __future__ import annotations

import os
import stat
import sys
import syslog
import threading
import time
from pathlib import Path

from .policy_schema import MAX_POLICY, PROVIDERS, Invalid, Policy, parse, valid_host

__all__ = [
    "MAX_POLICY",
    "Invalid",
    "Policy",
    "parse",
    "valid_host",
    "allowed",
    "require",
    "require_provider",
    "current",
    "initialize",
    "load",
    "audit",
    "observe",
    "fresh",
    "require_current",
]

SYSTEM = Path("/etc/codi-voice/policy.json")
CHANGED = "The administrator policy changed or became unavailable. Close and reopen Codi Voice."
RECHECK = 0.35


def load(file=SYSTEM, *, owner=0):
    """Open a regular file below a trusted directory without following links."""
    directory = leaf = None
    try:
        try:
            directory = os.open(file.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            return Policy()
        parent = os.fstat(directory)
        if parent.st_uid != owner or parent.st_mode & 0o022:
            raise Invalid(
                "The system policy folder must belong to root and disallow group and other writes."
            )
        try:
            leaf = os.open(
                file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory
            )
        except FileNotFoundError as e:
            raise Invalid("The policy directory exists but policy.json is missing.") from e
        info = os.fstat(leaf)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
            raise Invalid("Use a regular root-owned policy without group or other writes.")
        if info.st_size > MAX_POLICY:
            raise Invalid("Policy exceeds the 16 KiB limit.")
        raw = os.read(leaf, MAX_POLICY + 1)
        if (
            len(raw) != info.st_size
            or os.fstat(leaf).st_ctime_ns != info.st_ctime_ns
            or os.fstat(directory).st_ctime_ns != parent.st_ctime_ns
            or not os.path.samestat(parent, file.parent.lstat())
            or not os.path.samestat(info, file.lstat())
        ):
            raise Invalid("The policy changed during startup. Reopen the app.")
        return parse(raw)
    except OSError as exc:
        raise Invalid("Cannot safely read /etc/codi-voice/policy.json.") from exc
    finally:
        if leaf is not None:
            os.close(leaf)
        if directory is not None:
            os.close(directory)


current = Policy()
_watch = None


def initialize(shared=False):
    global current
    system = load()
    if getattr(sys, "_codi_release", None) and system.profile == "personal":
        raise Invalid("The managed application requires an administrator policy.")
    current = system.temporary() if shared else system
    return system


class _Watch:
    """All threads share a single irreversible stop for this process."""

    def __init__(self, expected):
        self.expected = expected
        self.next_check = 0
        self.stale = False
        self.lock = threading.Lock()

    def check(self, force):
        if self.stale:
            return False
        if not force and time.clock_gettime(time.CLOCK_BOOTTIME) < self.next_check:
            return not self.stale
        with self.lock:
            if self.stale:
                return False
            now = time.clock_gettime(time.CLOCK_BOOTTIME)
            if force or now >= self.next_check:
                try:
                    same = load() == self.expected
                except Invalid, OSError:
                    same = False
                if not same:
                    self.stale = True
                    audit("policy_changed")
                self.next_check = now + RECHECK
            return not self.stale


def observe(system):
    """Keep the launch policy through shutdown, including non-daemon workers."""
    global _watch
    if _watch is None:
        _watch = _Watch(system)
    elif system != _watch.expected:
        raise PermissionError(CHANGED)


def fresh(*, force=False):
    watcher = _watch
    return watcher is None or watcher.check(force)


def require_current():
    if not fresh(force=True):
        raise PermissionError(CHANGED)


def allowed(feature):
    return feature in current.allow and fresh()


def require(feature):
    require_current()
    if not allowed(feature):
        raise PermissionError("This feature is disabled by the Codi Voice policy.")


def require_provider(product):
    require_current()
    if product not in current.providers:
        raise PermissionError("This assistant is disabled by the Codi Voice policy.")


def audit(event, subject=""):
    """Allow only categorical metadata. Never forward paths, prompts, names or errors."""
    if not current.audit:
        return
    if event not in {
        "app_open",
        "app_close",
        "policy_changed",
        "capture_start",
        "capture_stop",
        "capture_failed",
        "level_check_start",
        "level_check_stop",
        "connect_local",
        "connect_ssh",
        "prompt",
        "terminal",
        "interrupt",
        "approve_once",
        "decline",
        "cancel_turn",
        "screen_capture",
        "click",
        "paste",
        "undo_paste",
        "export",
        "backup",
        "verify_backup",
        "restore_copy",
        "expire",
        "trash",
        "retention",
        "discard_progress",
    }:
        raise ValueError("Invalid event type.")
    if subject not in (*PROVIDERS, "", "Dictate", "Meeting", "Talk", "Screen", "Chats", "Shared"):
        raise ValueError("Invalid event category.")
    try:
        syslog.syslog(
            syslog.LOG_INFO,
            f"codi-voice profile={current.profile} event={event} category={subject or 'app'}",
        )
    except OSError:
        # This optional event stream is best effort, never an audit trail of record.
        pass
