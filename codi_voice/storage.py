"""Privacy review of local recordings and unfinished meeting work."""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from . import archive, paths, policy

FILTERS = ("All recordings", "Overdue", "Held", "Check", "Scheduled", "Kept")


def size(amount):
    if amount < 1024:
        return f"{amount} B"
    if amount < 1024**2:
        return f"{amount / 1024:.1f} KiB"
    if amount < 1024**3:
        return f"{amount / 1024**2:.1f} MiB"
    return f"{amount / 1024**3:.2f} GiB"


def on_disk(path):
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid():
            return info.st_size
    except OSError:
        pass
    return 0


def date(instant):
    return time.strftime("%b %d, %Y · %H:%M", time.localtime(instant))


@dataclass(frozen=True)
class Take:
    folder: Path
    status: str
    size: int
    identity: tuple
    mode: str = ""
    days: int = 0
    finished: float = 0

    def detail(self):
        if self.status == "Check":
            return "Check the files manually. Automatic cleanup is unavailable."
        if self.status == "Held":
            return "An unfinished job protects the audio until the job is finished or discarded."
        if self.status == "Overdue":
            return "Ready for Trash. Check linked project timestamps first."
        if self.days:
            return f"Due {date(self.finished + self.days * 86400)}"
        return "Kept until you move it to Trash."

    def consequence(self, days, now):
        if not days:
            return "Keep this recording until you move it to Trash."
        end = self.finished + days * 86400
        if end <= now:
            return (
                "The new deadline has passed. Codi will move this recording to Trash at the next startup."
            )
        return f"Move this recording to Trash on the next startup after {date(end)}."


def inspect(folder, held, now):
    if not archive.safe(folder):
        return None
    meta = archive.metadata(folder)
    tracks = [folder / f for f in ("Microphone.wav", "Computer.wav", "Recording.wav")]
    if not any(f.is_file() and not f.is_symlink() for f in tracks):
        return None
    total = sum(map(on_disk, tracks))
    try:
        files = archive.checked_files(folder)
    except ValueError, OSError:
        return Take(folder, "Check", total, ())
    if not archive.known(folder, meta):
        return Take(folder, "Check", total, ())
    fingerprint = (folder.stat().st_ino, meta["id"], tuple(sorted(files.items())))
    status = (
        "Held"
        if folder.name in held
        else "Overdue"
        if archive.expired(meta, now)
        else "Scheduled"
        if meta["days"]
        else "Kept"
    )
    return Take(folder, status, total, fingerprint, meta["mode"], meta["days"], meta["finished"])


@dataclass
class Snapshot:
    audio: list[Take]
    jobs: list[dict]
    projects: int
    revisions: int
    database: int
    inaccessible: int

    def count(self, status):
        return sum(t.status == status for t in self.audio)


def scan(store, stop):
    if policy.current.shared:
        raise PermissionError("Shared sessions have no storage library.")
    jobs = store.pending()
    held = {job["folder"] for job in jobs}
    audio = []
    skipped = 0
    now = time.time()
    for folder in paths.RECORDINGS.iterdir():
        if stop.is_set():
            return None
        try:
            item = inspect(folder, held, now)
            if item:
                audio.append(item)
        except OSError, ValueError:
            skipped += 1
    audio.sort(key=lambda v: v.folder.name, reverse=True)
    with store.session() as db:
        projects, revisions = db.execute(
            "SELECT (SELECT count(*) FROM projects),(SELECT count(*) FROM revisions)"
        ).fetchone()
    return Snapshot(audio, jobs, projects, revisions, on_disk(store.path), skipped)


def recheck(take, store, *, due=False):
    if policy.current.shared or not store or not take.identity or take.status in ("Check", "Held"):
        raise ValueError("Check pending work and refresh the list before changing this recording.")
    current = inspect(take.folder, {job["folder"] for job in store.pending()}, time.time())
    if current != take or (due and current.status != "Overdue"):
        raise ValueError("The recording or its pending work changed. Refresh and review it again.")


def change(take, days, store):
    if policy.current.recording_days is not None:
        raise PermissionError("An administrator sets the recording limits.")
    if type(days) is not int or days not in archive.RETENTION:
        raise ValueError("Choose a valid retention period.")
    info = archive.metadata(take.folder)
    recheck(take, store)
    if info.get("id") != take.identity[1]:
        raise ValueError("This recording changed. Refresh the list.")
    archive.write(take.folder, dict(info, days=days))
    policy.audit("retention", take.mode)


def move(take, store):
    recheck(take, store, due=True)
    archive.trash(take.folder)
    policy.audit("trash", take.mode)
