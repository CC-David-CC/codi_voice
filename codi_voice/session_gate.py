"""Prevent a personal recording or agent workspace beside Shared on the same login."""

from __future__ import annotations

import atexit
import fcntl
import os
from pathlib import Path

APP_ID = "io.github.ccdavidcc.CodiVoice"
BUSY = "Codi Voice is already in use"
UNAVAILABLE = "Cannot check this login's Codi Voice sessions"


def runtime():
    supplied = os.environ.get("XDG_RUNTIME_DIR")
    parent = Path(supplied) if supplied else Path("/run/user") / str(os.getuid())
    if not supplied and not parent.is_dir():
        # A minimal offline test desktop may have no logind runtime.
        return Path("/tmp") / f".codi-session-{os.getuid()}"
    if not parent.is_absolute() or parent.is_symlink() or parent.stat().st_uid != os.getuid():
        raise PermissionError(UNAVAILABLE)
    return parent / "codi-voice"


def folder_fd(directory):
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_CLOEXEC | os.O_NOFOLLOW | os.O_RDONLY | os.O_DIRECTORY)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise PermissionError(UNAVAILABLE)
    return fd


def acquire(shared):
    """Reserve the mode before either launcher can register a session-bus name.

    Each mode can have many short-lived command-line relays. Serialize just
    the two lock operations, then retain only a shared lock on our mode.
    """
    directory = runtime()
    ours, other = ("shared", "personal") if shared else ("personal", "shared")
    gate = folder_fd(directory)
    try:
        fcntl.flock(gate, fcntl.LOCK_EX)
        probe = folder_fd(directory / other)
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lease = folder_fd(directory / ours)
            try:
                fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                return lease
            except BaseException:
                os.close(lease)
                raise
        finally:
            os.close(probe)
    finally:
        os.close(gate)


def other_session(connection, shared):
    """Also notice an earlier app release on the same session bus."""
    if connection is None:
        return False
    from gi.repository import Gio, GLib

    for suffix in ("", ".Managed"):
        name = APP_ID + suffix + ("" if shared else ".Shared")
        result = connection.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (name,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            1500,
            None,
        )
        if result.unpack()[0]:
            return True
    return False


def guard(shared):
    try:
        fd = acquire(shared)
    except BlockingIOError:
        return BUSY
    except OSError:
        return UNAVAILABLE
    # Audio worker threads finish after the GTK loop has returned. The lease
    # must outlive them, including during close and an unfinished take.
    atexit.register(os.close, fd)
    return ""


def explain(title, shared):
    from gi.repository import Gtk

    if title == BUSY:
        explanation = (
            "Finish your current work and exit Codi Voice before starting Shared. A personal recording could still be running. For another person, use a separate restricted login."
            if shared
            else "Exit the Shared session before opening personal work. This request did not open a library or start a recording."
        )
    else:
        explanation = (
            "Check the permissions of the desktop runtime folder and sign in again. No recording started."
        )
    dialog = Gtk.MessageDialog(
        title=title,
        text=title,
        modal=True,
        message_type=Gtk.MessageType.INFO,
        buttons=Gtk.ButtonsType.CLOSE,
    )
    dialog.format_secondary_text(explanation)
    try:
        dialog.run()
    finally:
        dialog.destroy()
