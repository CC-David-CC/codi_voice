"""Durable meeting projects. Audio belongs to a take, never to a speaker number."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import sqlite3
import stat
import time
import uuid
import weakref
import zlib
from contextlib import contextmanager
from pathlib import Path

from . import archive, audio, evidence, paths, policy, speakers, wave_io
from .engine import check


def import_audio(source, days, stop):
    """Own a copy for durable links. Never rewrite a selected original."""
    policy.require("files")
    with wave_io.checked(source) as (src, signature):
        size = signature[2]
        if size + 128 * 1024**2 > shutil.disk_usage(paths.RECORDINGS).free:
            raise ValueError("Free some storage for the meeting copy.")
        check(stop)
        folder = audio.new_recording("Meeting", days)
        temp = folder / "import.partial"
        try:
            with temp.open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                remaining = size
                while remaining:
                    check(stop)
                    data = src.read(min(remaining, 1024 * 1024))
                    if not data:
                        raise ValueError(wave_io.BAD_FILE)
                    out.write(data)
                    remaining -= len(data)
                out.flush()
                os.fsync(out.fileno())
            check(stop)
            if wave_io.identity(src) != signature or src.read(1):
                raise ValueError("The WAV changed while copying. Save it first and try again.")
            with wave_io.checked(temp):
                pass
            temp.replace(folder / "Recording.wav")
            info = archive.metadata(folder)
            info.update(status="imported", finished=time.time(), originals=archive.originals(folder))
            archive.write(folder, info)
            return audio.recording_tracks(folder)
        finally:
            temp.unlink(missing_ok=True)


MAX_RECORD = 128 * 1024**2


class Unreadable(ValueError):
    def __init__(self):
        super().__init__(
            "Cannot read this revision. Open Projects → History to restore an earlier version."
        )


def pack(data, *, canonical=False):
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False, sort_keys=canonical).encode()
    if len(raw) > MAX_RECORD:
        raise ValueError("This meeting record is too large. Use a new project.")
    return zlib.compress(raw, level=2)


def unpack(data):
    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(data, MAX_RECORD + 1)
        if not decoder.eof or decoder.unused_data or len(raw) > MAX_RECORD:
            raise ValueError()
        return json.loads(raw)
    except (TypeError, ValueError, zlib.error, RecursionError) as exc:
        raise Unreadable() from exc


def document(data):
    return validate_document(unpack(data))


def validate_document(doc):
    """Check the fields used for GTK text offsets and evidence before presenting a revision."""

    def text(v):
        if not isinstance(v, str) or "\0" in v:
            return False
        v.encode("utf-8")
        return True

    def offset(v, limit):
        return type(v) is int and 0 <= v <= limit

    try:
        if not isinstance(doc, dict) or not all(text(doc[k]) for k in ("text", "notes", "memo")):
            raise Unreadable()
        if not isinstance(doc["links"], list) or not isinstance(doc["evidence"], list):
            raise Unreadable()
        identifiers = {}
        positions = set()
        for link in doc["links"]:
            if not (
                all(text(link[k]) for k in ("id", "source", "time", "path"))
                and link["id"]
                and link["id"] not in identifiers
                and offset(link["offset"], len(doc["text"]))
                and link["offset"] not in positions
                and speakers.stamp(speakers.seconds(link["time"])) == link["time"]
            ):
                raise Unreadable()
            identifiers[link["id"]] = link["offset"]
            positions.add(link["offset"])
        for item in doc["evidence"]:
            if "span" in item and not (
                isinstance(item["span"], list)
                and len(item["span"]) == 2
                and all(offset(i, len(doc["text"])) for i in item["span"])
                and item["span"][0] < item["span"][1]
            ):
                raise Unreadable()
            if not (
                text(item["category"])
                and text(item["uid"])
                and offset(item["offset"], len(doc["text"]))
                and (not item["uid"] or identifiers.get(item["uid"]) == item["offset"])
                and offset(item["start"], len(doc["notes"]))
                and offset(item["end"], len(doc["notes"]))
                and item["start"] < item["end"]
            ):
                raise Unreadable()
        if not evidence.verified(doc):
            raise Unreadable()
    except (KeyError, TypeError, IndexError, ValueError, OverflowError) as exc:
        raise Unreadable() from exc
    return doc


def blank():
    return {"text": "", "links": [], "notes": "", "evidence": [], "memo": ""}


fingerprint = archive.fingerprint


def link_text(text, tracks):
    """Assign immutable utterance IDs once, before inserting editable text."""
    ids = {label: archive.metadata(Path(p).parent).get("id", "") for label, p in tracks.items()}
    files = {label: fingerprint(path) for label, path in tracks.items()}
    return [
        {
            "id": uuid.uuid4().hex,
            "source": m["source"],
            "time": m["time"],
            "path": str(tracks[m["source"]]),
            "take": ids[m["source"]],
            "file": files[m["source"]],
            "offset": m.start(),
        }
        for m in speakers.TIMED.finditer(text)
        if m["source"] in tracks
    ]


def resolve_link(link):
    """A moved or replaced recording must never play as the original."""
    path = Path(link["path"])
    source = link["source"]
    if not archive.safe(path.parent) or source not in (audio.MIC, audio.PLAYBACK, "Recording"):
        return None
    if path.name != source + ".wav" or path.is_symlink() or not path.is_file():
        return None
    if link.get("take") and archive.metadata(path.parent).get("id") != link["take"]:
        return None
    if "file" in link and (not link["file"] or fingerprint(path) != link["file"]):
        return None
    return path


def append_transcript(doc, text, tracks):
    first = speakers.next_number(doc["text"])
    if first > 1:

        def renumber(match):
            if not match["number"]:
                return match[0]
            index = int(match["number"]) + first - 1
            return f"[{match['time']} · Speaker {index} · {match['source']}]"

        text = speakers.HEADER.sub(renumber, text)
    prefix = doc["text"] + ("\n\n" if doc["text"] else "")
    links = [dict(item, offset=item["offset"] + len(prefix)) for item in link_text(text, tracks)]
    return {**doc, "text": prefix + text, "links": doc["links"] + links}


class InUse(RuntimeError):
    """A different Codi session owns the meeting library."""


class Store:
    """Short independent transactions keep audio workers away from GTK state."""

    def __init__(self, root=None, *, reserve=False):
        self.root = paths.private(root or paths.DATA / "meetings")
        self.path = self.root / "projects.sqlite3"
        self._lease = None
        self.restore_issues = 0
        if reserve:
            self.reserve()
        try:
            self._init()
        except BaseException:
            self.release()
            raise

    def reserve(self):
        if self._lease:
            return
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if isinstance(exc, BlockingIOError):
                raise InUse("Close the other Codi session and reopen to use Meeting.") from exc
            raise
        self._lease = weakref.finalize(self, os.close, fd)

    def release(self):
        if self._lease:
            self._lease()
            self._lease = None

    def _init(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        else:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise RuntimeError("Choose a private file for meeting data.")
        with self.session() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS projects(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, updated REAL, latest INTEGER);
            CREATE TABLE IF NOT EXISTS revisions(
                id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                created REAL NOT NULL, reason TEXT, data BLOB NOT NULL);
            CREATE INDEX IF NOT EXISTS by_project ON revisions(project,id);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                folder TEXT NOT NULL, take TEXT, state TEXT NOT NULL, created REAL,
                options TEXT, message TEXT DEFAULT '');
            CREATE INDEX IF NOT EXISTS by_job ON jobs(project,created);
            CREATE TABLE IF NOT EXISTS restoring(
                folder TEXT PRIMARY KEY, take TEXT UNIQUE NOT NULL, token TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS progress(
                job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, key TEXT, data BLOB,
                PRIMARY KEY(job,key));
            CREATE TABLE IF NOT EXISTS note_progress(
                project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
                part INTEGER NOT NULL, signature TEXT NOT NULL, data BLOB NOT NULL,
                PRIMARY KEY(project,part));
            """)
        self.path.chmod(0o600)

    @contextmanager
    def session(self):
        db = sqlite3.connect(self.path, timeout=12)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA synchronous = FULL")
            with db:
                yield db
        finally:
            db.close()

    def new(self, title=""):
        key = uuid.uuid4().hex
        title = title.strip() or time.strftime("Meeting · %b %d, %H:%M:%S")
        with self.session() as db:
            db.execute("INSERT INTO projects VALUES (?,?,?,NULL)", (key, title[:125], time.time()))
        self.select(key)
        return key

    def select(self, key):
        with self.session() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('active',?)", (key or "",))

    def active(self):
        with self.session() as db:
            row = db.execute(
                "SELECT value FROM settings JOIN projects ON value=projects.id WHERE key='active'"
            ).fetchone()
            return row[0] if row else None

    @staticmethod
    def clean_title(title):
        title = title.strip()
        if not title or len(title) > 125 or not title.isprintable():
            raise ValueError("Enter a project name up to 125 characters.")
        return title

    def rename(self, key, title):
        title = self.clean_title(title)
        with self.session() as db:
            db.execute("UPDATE projects SET title=?,updated=? WHERE id=?", (title, time.time(), key))

    def title(self, key):
        with self.session() as db:
            row = db.execute("SELECT title FROM projects WHERE id=?", (key,)).fetchone()
            return row[0] if row else ""

    def list(self, query="", *, stop=None):
        with self.session() as db:
            rows = db.execute(
                "SELECT id,title,updated,latest FROM projects ORDER BY updated DESC,id"
            ).fetchall()
            needle = query.strip().casefold()
            for row in rows:
                if stop is not None and stop.is_set():
                    return
                if needle and needle not in row["title"].casefold():
                    if not row["latest"]:
                        continue
                    try:
                        item = db.execute(
                            "SELECT data FROM revisions WHERE id=? AND project=?",
                            (row["latest"], row["id"]),
                        ).fetchone()
                        if not item:
                            continue
                        # Check fields that can be searched first. Fully validate
                        # every match before offering it to the reviewer.
                        data = unpack(item[0])
                        if not isinstance(data, dict) or not any(
                            isinstance(data.get(k), str) and needle in data[k].casefold()
                            for k in ("text", "memo", "notes")
                        ):
                            continue
                        validate_document(data)
                    except Unreadable:
                        continue
                yield dict(row)

    def save(self, key, doc, reason="Edited", job=None, summary="", *, title=None, note_revision=None):
        packed = pack(doc, canonical=True)
        now = time.time()
        with self.session() as db:
            db.execute("BEGIN IMMEDIATE")
            if note_revision is not None:
                if not db.execute(
                    "SELECT 1 FROM projects WHERE id=? AND latest=?", (key, note_revision)
                ).fetchone():
                    raise ValueError("This meeting changed. Reopen it before making notes.")
                db.execute("DELETE FROM note_progress WHERE project=?", (key,))
            if title is not None:
                if job:
                    raise ValueError("A transcription cannot rename the meeting.")
                db.execute(
                    "UPDATE projects SET title=?,updated=? WHERE id=?", (self.clean_title(title), now, key)
                )
            if job:
                # This transaction commits the transcript and completion together.
                if not db.execute(
                    "UPDATE jobs SET state='done',message=? WHERE id=? AND project=? AND state='running'",
                    (summary, job, key),
                ).rowcount:
                    return False
                db.execute("DELETE FROM progress WHERE job=?", (job,))
            prev = db.execute(
                "SELECT data FROM revisions JOIN projects ON latest=revisions.id WHERE projects.id=?",
                (key,),
            ).fetchone()
            if prev:
                if prev[0] == packed:
                    return False
                # Earlier versions and the background recognizer may have
                # written the same document fields in different orders.
                try:
                    if unpack(prev[0]) == doc:
                        return False
                except Unreadable:
                    # An explicit restore may supersede damaged history.
                    pass
            seq = db.execute(
                "INSERT INTO revisions(project,created,reason,data) VALUES (?,?,?,?)",
                (key, now, reason, packed),
            ).lastrowid
            db.execute("DELETE FROM note_progress WHERE project=?", (key,))
            db.execute("UPDATE projects SET updated=?,latest=? WHERE id=?", (now, seq, key))
        return True

    def note_status(self, key):
        with self.session() as db:
            return db.execute(
                """SELECT count(*) FROM note_progress AS c
                JOIN projects AS p ON p.id=c.project AND p.latest=c.revision WHERE p.id=?""",
                (key,),
            ).fetchone()[0]

    def read(self, key, revision=None):
        with self.session() as db:
            row = db.execute(
                """SELECT data FROM revisions JOIN projects ON projects.id=revisions.project
                               WHERE project=? AND revisions.id=coalesce(?,projects.latest)""",
                (key, revision),
            ).fetchone()
            if row:
                return document(row[0])
            if (
                revision is not None
                or db.execute("SELECT 1 FROM projects WHERE id=? AND latest IS NOT NULL", (key,)).fetchone()
            ):
                raise Unreadable()
            return blank()

    def history(self, key):
        with self.session() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,created,reason FROM revisions WHERE project=? ORDER BY id DESC", (key,)
                )
            ]

    def attach(self, key, folder, options, state="queued"):
        if not archive.safe(folder):
            raise ValueError("Recording folder is unavailable.")
        info = archive.metadata(folder)
        job = uuid.uuid4().hex
        with self.session() as db:
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)",
                (job, key, folder.name, info.get("id", ""), state, time.time(), json.dumps(options), ""),
            )
        return job

    def reprocess(self, folder, take, fingerprints, title, options):
        """Queue an independent project. A failed transaction leaves no empty copy."""
        policy.require_current()
        if policy.current.shared:
            raise PermissionError()
        title = self.clean_title(title)
        changed = "The recording changed. Reopen it before starting a new transcript."
        if not archive.safe(folder) or not take or archive.metadata(folder).get("id") != take:
            raise ValueError(changed)
        report = audio.recording_report(folder)
        if (
            not fingerprints
            or not all(fingerprints.values())
            or {label: fingerprint(file) for label, file in report.tracks.items()} != fingerprints
        ):
            raise ValueError(changed)
        if report.metadata.get("id") != take:
            raise ValueError(changed)
        key = uuid.uuid4().hex
        job = uuid.uuid4().hex
        encoded = json.dumps(options)
        now = time.time()
        with self.session() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO projects VALUES (?,?,?,NULL)", (key, title, now))
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)",
                (job, key, folder.name, take, "queued", now, encoded, ""),
            )
            # Record the source signature before the queue can run. A replacement
            # must not become the new reference if a worker is busy or offline.
            db.execute(
                "INSERT INTO progress VALUES(?, 'signature', ?)", (job, pack(signature(fingerprints)))
            )
            db.execute("INSERT OR REPLACE INTO settings VALUES ('active',?)", (key,))
        return key

    def jobs(self, key=None):
        with self.session() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM jobs WHERE (? IS NULL OR project=?) ORDER BY created", (key, key)
                )
            ]

    def pending(self):
        with self.session() as db:
            return [
                dict(r)
                for r in db.execute("""
                SELECT j.id,j.project,j.folder,j.take,j.state,j.created,j.message,p.title
                  FROM jobs AS j JOIN projects AS p ON p.id=j.project
                 WHERE j.state IN ('running','recording','queued','paused','failed')
                 ORDER BY j.created""")
            ]

    def change_pending(self, job, action):
        """A reviewed pending job can only change in the same project and state."""
        if policy.current.shared:
            raise PermissionError("Shared sessions do not have a queue.")
        before = job["state"]
        if action == "pause" and before == "queued":
            target = "paused"
        elif action == "resume" and before in ("paused", "failed"):
            target = "queued"
        elif action == "discard" and before in ("paused", "failed"):
            target = "saved"
        else:
            raise ValueError("Refresh pending work and choose a paused or waiting transcription.")
        with self.session() as db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                """UPDATE jobs SET state=?,message=?
                     WHERE id=? AND project=? AND folder=? AND take=? AND state=?""",
                (
                    target,
                    "Progress discarded" if action == "discard" else "",
                    job["id"],
                    job["project"],
                    job["folder"],
                    job["take"],
                    before,
                ),
            ).rowcount:
                raise ValueError("The job changed. Refresh pending work.")
            if action == "discard":
                db.execute("DELETE FROM progress WHERE job=?", (job["id"],))
        if action == "discard":
            policy.audit("discard_progress", "Meeting")

    def recover(self):
        from .project_backup import cleanup

        temporary = self._lease is None
        if temporary:
            self.reserve()
        try:
            self.restore_issues = cleanup(self)
            with self.session() as db:
                db.execute("UPDATE jobs SET state='queued', message='Resuming' WHERE state='running'")
                db.execute(
                    "UPDATE jobs SET state='saved',message='Recovered audio' WHERE state='recording'"
                )
            return {j["folder"] for j in self.pending()}
        finally:
            if temporary:
                self.release()

    def state(self, job, status, message=""):
        with self.session() as db:
            db.execute("UPDATE jobs SET state=?,message=? WHERE id=?", (status, message, job))

    def forget(self, key):
        with self.session() as db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM jobs WHERE project=? AND state IN ('recording','running','queued')", (key,)
            ).fetchone():
                raise ValueError("Stop or pause work on this project first.")
            db.execute("DELETE FROM projects WHERE id=?", (key,))
            db.execute("DELETE FROM settings WHERE key='active' AND value=?", (key,))


def tracks_for(job, report=None):
    folder = paths.RECORDINGS / job["folder"]
    if not archive.safe(folder) or not folder.name == job["folder"]:
        raise ValueError("Audio is no longer in Recordings.")
    if job["take"] and archive.metadata(folder).get("id") != job["take"]:
        raise ValueError("The original recording is missing.")
    recording = audio.recording_report(folder)
    if report and recording.warning:
        report(recording.warning)
    tracks = recording.tracks
    if not tracks:
        raise ValueError("No playable tracks remain in this recording.")
    return tracks


def signature(fingerprints):
    return json.dumps([(label, *values) for label, values in sorted(fingerprints.items())])


def signature_for(tracks):
    identities = {label: fingerprint(path) for label, path in tracks.items()}
    if not all(identities.values()):
        raise ValueError("The recording changed. Check the audio tracks.")
    return signature(identities)


def unchanged(job, signature):
    return signature_for(tracks_for(job)) == signature


class Checkpoint:
    """Read a completed segment only for the same files, job and processing version."""

    def __init__(self, store, job, tracks):
        self.store, self.job = store, job
        self.signature = signature_for(tracks)
        with store.session() as db:
            current = db.execute(
                "SELECT data FROM progress WHERE job=? AND key='signature'", (job,)
            ).fetchone()
            if current and unpack(current[0]) != self.signature:
                raise ValueError("Audio changed. Transcribe it as a new take.")
            db.execute(
                "INSERT OR IGNORE INTO progress VALUES(?, 'signature', ?)", (job, pack(self.signature))
            )

    def cached(self, key, fn):
        with self.store.session() as db:
            cached = db.execute(
                "SELECT data FROM progress WHERE job=? AND key=?", (self.job, key)
            ).fetchone()
        if cached:
            return unpack(cached[0])
        result = fn()
        with self.store.session() as db:
            db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?)", (self.job, key, pack(result)))
        return result
