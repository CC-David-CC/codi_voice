"""Retention starts at capture. An existing recording without a policy never expires."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import struct
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import paths

RETENTION = {0: "Until I delete it", 1: "1 day", 7: "7 days", 30: "30 days", 90: "90 days", 365: "1 year"}
FILES = {
    "Microphone.wav",
    "Computer.wav",
    "Recording.wav",
    "bookmarks.json",
    "recording.json",
    ".capturing",
}


def safe(folder):
    return (
        folder.parent == paths.RECORDINGS
        and not folder.is_symlink()
        and folder.is_dir()
        and folder.stat().st_uid == os.getuid()
    )


def metadata(folder):
    file = folder / "recording.json"
    if safe(folder) and file.is_file() and not file.is_symlink():
        try:
            data = json.loads(file.read_text())
            if isinstance(data, dict) and data.get("format") == 1:
                return data
        except OSError, ValueError:
            pass
    return {}


def write(folder, info):
    paths.write_private(folder / "recording.json", json.dumps(info) + "\n")


def initialize(folder, mode, days=0):
    if not safe(folder) or days not in RETENTION:
        raise ValueError("Invalid recording folder or retention policy.")
    info = {
        "format": 1,
        "id": uuid.uuid4().hex,
        "mode": mode,
        "created": time.time(),
        "days": days,
        "status": "starting",
    }
    write(folder, info)
    paths.sync_directory(folder.parent)
    return info


@contextmanager
def capturing(folder, sources=()):
    """Only a capture we started and marked can be automatically repaired."""
    folder = Path(folder)
    info = metadata(folder)
    if not info:
        yield {}
        return
    marker = folder / ".capturing"
    with marker.open("xb") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        info.update(sources=[s for s in sources if s in ("Microphone", "Computer")], stopped={})
        write(folder, info)
        status = "interrupted"
        try:
            yield info
            status = "complete"
        except OSError:
            # A failed header write or final flush may leave audio beyond
            # the checkpoint. Keep the marker for the next recovery pass.
            status = None
            raise
        finally:
            if status is not None:
                info.update(status=status, finished=time.time())
                write(folder, info)
                marker.unlink(missing_ok=True)
                paths.sync_directory(folder)


def repair_wav(file):
    """Recover complete PCM frames beyond the last successful header checkpoint."""
    if not file.is_file() or file.is_symlink():
        return False
    fd = os.open(file, os.O_RDWR | os.O_NOFOLLOW)
    try:
        meta = os.fstat(fd)
        if meta.st_nlink != 1 or not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid():
            return False
        raw = os.pread(fd, 44, 0)
        size = (meta.st_size - 44) & ~1
        expected = struct.pack("<4s4sIHHIIHH4s", b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data")
        if not 0 < size <= 32000 * 14405 or raw[:4] != b"RIFF" or raw[8:40] != expected:
            return False
        os.pwrite(fd, struct.pack("<I", size + 36), 4)
        os.pwrite(fd, struct.pack("<I", size), 40)
        if size + 44 != meta.st_size:
            os.ftruncate(fd, size + 44)
        os.fsync(fd)
        return True
    finally:
        os.close(fd)


def recover(folder):
    marker = folder / ".capturing"
    info = metadata(folder)
    if not info or not marker.is_file() or marker.is_symlink():
        return False
    with marker.open("rb") as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        results = [repair_wav(folder / f) for f in ("Microphone.wav", "Computer.wav")]
        info.update(status="recovered" if any(results) else "interrupted", finished=time.time())
        write(folder, info)
        marker.unlink(missing_ok=True)
        paths.sync_directory(folder)
        return any(results)


def expired(info, now):
    days = info.get("days")
    end = info.get("finished")
    return bool(
        type(days) is int
        and days in RETENTION
        and days > 0
        and isinstance(end, (float, int))
        and end > 0
        and now >= end + days * 86400
    )


def trash(folder):
    from gi.repository import Gio

    if (
        not safe(folder)
        or (folder / ".capturing").exists()
        or any(f.name not in FILES or f.is_symlink() or not f.is_file() for f in folder.iterdir())
    ):
        raise ValueError("This folder is in use or contains other files. Open it to review.")
    if not Gio.File.new_for_path(str(folder)).trash(None):
        raise OSError("Trash is unavailable for this location.")


def maintain(protected=()):
    """Run at app start. Leave all other files and foreign directories untouched."""
    from gi.repository import GLib

    recovered = []
    now = time.time()
    for folder in paths.RECORDINGS.iterdir():
        try:
            if recover(folder):
                recovered.append(folder)
            elif folder.name not in protected and expired(metadata(folder), now):
                trash(folder)
        except OSError, ValueError, GLib.Error:
            continue
    return recovered
