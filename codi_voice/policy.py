"""Deployment controls for Codi Voice. OS isolation is the administrator's job.

Read one root-owned policy at launch. There is no user-selectable override.
--shared only narrows capabilities. Bad configuration stops the application
before personal data, D-Bus dispatch, a sound device or an assistant is opened.
"""

from __future__ import annotations

import os
import stat
import sys
import syslog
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
]

SYSTEM = Path("/etc/codi-voice/policy.json")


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
        if len(raw) != info.st_size or os.fstat(leaf).st_mtime_ns != info.st_mtime_ns:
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


def initialize(shared=False):
    global current
    system = load()
    if getattr(sys, "_codi_release", None) and system.profile == "personal":
        raise Invalid("The managed application requires an administrator policy.")
    current = system.temporary() if shared else system


def allowed(feature):
    return feature in current.allow


def require(feature):
    if not allowed(feature):
        raise PermissionError("This feature is disabled by the Codi Voice policy.")


def require_provider(product):
    if product not in current.providers:
        raise PermissionError("This assistant is disabled by the Codi Voice policy.")


def audit(event, subject=""):
    """Allow only categorical metadata. Never forward paths, prompts, names or errors."""
    if not current.audit:
        return
    if event not in {
        "app_open",
        "app_close",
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
