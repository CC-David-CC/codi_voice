"""Retention starts at capture. An existing recording without a policy never expires."""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import struct
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import config, paths, policy

RETENTION = {0: "Until I delete it", 1: "1 day", 7: "7 days", 30: "30 days", 90: "90 days", 365: "1 year"}
FILES = {
    "Microphone.wav",
    "Computer.wav",
    "Recording.wav",
    "bookmarks.json",
    "bookmark-labels.json",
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


def read_metadata(file, limit=16384):
    return config.parse(config.read(file, limit))


def metadata(folder):
    try:
        if safe(folder):
            data = read_metadata(folder / "recording.json")
            if isinstance(data, dict) and type(data.get("format")) is int and data["format"] == 1:
                return data
    except OSError, ValueError, RecursionError:
        pass
    return {}


def valid_mark(mark, sources):
    def valid_time(at):
        return type(at) in (int, float) and 0 <= at <= 14405

    if isinstance(mark, dict):
        return bool(mark) and all(key in sources and valid_time(at) for key, at in mark.items())
    return valid_time(mark)


def cues(folder, source=None):
    """Older bookmarks use one time. Preserve numbering even if a device was lost."""
    result = []
    try:
        if safe(folder):
            data = read_metadata(folder / "bookmarks.json", 1024 * 1024)
            if isinstance(data, list):
                for index, mark in enumerate(data, 1):
                    if not valid_mark(mark, ("Computer", "Microphone", "Recording")):
                        continue
                    if isinstance(mark, dict):
                        mark = max(mark.values()) if source is None else mark.get(source)
                    if mark is not None:
                        result.append((index, mark))
    except OSError, ValueError, RecursionError:
        pass
    return result


def bookmarks(folder, source=None):
    return [at for _, at in cues(folder, source)]


def write(folder, info):
    paths.write_private(folder / "recording.json", json.dumps(info) + "\n")


def initialize(folder, mode, days=0):
    if not safe(folder) or type(days) is not int or days not in RETENTION:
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


def fingerprint(path):
    try:
        stat = Path(path).stat(follow_symlinks=False)
        return [stat.st_ino, stat.st_size, stat.st_mtime_ns]
    except OSError:
        return None


def originals(folder):
    """Identify a finished file even when no transcript exists yet."""
    result = {}
    for source in ("Microphone", "Computer", "Recording"):
        value = fingerprint(folder / (source + ".wav"))
        if value:
            result[source] = value
    return result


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
                info.update(status=status, finished=time.time(), originals=originals(folder))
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
        info.update(
            status="recovered" if any(results) else "interrupted",
            finished=time.time(),
            originals=originals(folder),
        )
        write(folder, info)
        marker.unlink(missing_ok=True)
        paths.sync_directory(folder)
        return any(results)


def due_at(info):
    days = info.get("days")
    end = info.get("finished")
    if (
        type(days) is int
        and days in RETENTION
        and days > 0
        and type(end) in (float, int)
        and 0 < end < 253370000000
    ):
        return end + days * 86400
    return None


def expired(info, now):
    due = due_at(info)
    return due is not None and now >= due


def known(folder, info):
    created = info.get("created")
    finished = info.get("finished")
    return bool(
        isinstance(info.get("id"), str)
        and re.fullmatch("[a-f0-9]{32}", info["id"])
        and info.get("mode") in ("Dictate", "Meeting", "Screen", "Talk", "Chats")
        and re.fullmatch(
            r"\d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d - " + info["mode"] + r"(?: \([1-9]\d{0,3}\))?",
            folder.name,
            re.ASCII,
        )
        and type(created) in (float, int)
        and type(finished) in (float, int)
        and 0 < created <= finished < 253370000000
        and type(info.get("days")) is int
        and info["days"] in RETENTION
        and info.get("status") in ("complete", "imported", "interrupted", "recovered")
    )


def checked_files(folder):
    if not safe(folder):
        raise ValueError("Cannot open this recording.")
    files = {}
    for f in folder.iterdir():
        st = f.lstat()
        if (
            f.name not in FILES
            or f.name == ".capturing"
            or not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_nlink != 1
        ):
            raise ValueError("This folder is in use or contains other files. Open it to review.")
        files[f.name] = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    info = metadata(folder)
    if "originals" in info and info["originals"] != originals(folder):
        raise ValueError("The original audio changed. Open the folder to review it.")
    if "bookmark-labels.json" in files:
        from . import bookmark_names

        try:
            bookmark_names.decode(
                read_metadata(folder / bookmark_names.FILE, bookmark_names.LIMIT),
                info.get("id"),
                bookmark_names.values(folder),
            )
        except RecursionError, ValueError, OSError:
            raise ValueError("Check this recording’s bookmark names before removing it.") from None
    return files


def trash(folder):
    from gi.repository import Gio

    checked_files(folder)
    if not Gio.File.new_for_path(str(folder)).trash(None):
        raise OSError("Trash is unavailable for this location.")


@dataclass
class Maintenance:
    moved: int = 0
    held: int = 0
    failed: int = 0

    def summary(self):
        parts = []
        if self.moved:
            parts.append(f"{self.moved} moved to Trash")
        if self.held:
            parts.append(f"{self.held} held for work")
        if self.failed:
            parts.append(f"{self.failed} to review")
        return " · ".join(parts)


def maintain(protected=(), *, report=None, stop=None, started=None):
    """Run at app start. Leave all other files and foreign directories untouched."""
    from gi.repository import GLib

    recovered = []
    if report is None:
        report = Maintenance()
    now = time.time() if started is None else started
    for folder in paths.RECORDINGS.iterdir():
        if stop is not None and stop.is_set():
            break
        try:
            info = metadata(folder)
            if type(info.get("created")) in (float, int) and info["created"] >= now:
                continue
            if (folder / ".capturing").exists():
                if recover(folder):
                    recovered.append(folder)
                continue
            if expired(info, now):
                if not known(folder, info):
                    report.failed += 1
                elif folder.name in protected:
                    report.held += 1
                else:
                    if metadata(folder) != info:
                        raise ValueError("Retention changed.")
                    trash(folder)
                    report.moved += 1
                    policy.audit("expire", info["mode"])
        except OSError, ValueError, GLib.Error:
            report.failed += 1
    return recovered
