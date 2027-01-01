"""Durable meeting projects. Audio belongs to a take, never to a speaker number."""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
import uuid
import wave
import zlib
from contextlib import contextmanager
from pathlib import Path

from . import archive, audio, paths, policy, speakers
from .engine import check


def import_audio(source, days, stop):
    """Own a copy for durable links. Never rewrite a selected original."""
    policy.require("files")
    source = Path(source)
    if not source.is_file():
        raise ValueError("Choose a WAV file.")
    try:
        with wave.open(str(source)) as f:
            if f.getnframes() / f.getframerate() > audio.MAX_DURATION:
                raise ValueError("Choose a recording up to four hours long.")
            audio.read_pcm(f, 1)
    except (wave.Error, EOFError) as e:
        raise ValueError("Choose a 16-bit PCM WAV.") from e
    if source.stat().st_size + 128 * 1024**2 > shutil.disk_usage(paths.RECORDINGS).free:
        raise ValueError("Free some storage for the meeting copy.")
    folder = audio.new_recording("Meeting", days)
    temp = folder / "import.partial"
    try:
        with source.open("rb") as src, temp.open("xb") as out:
            temp.chmod(0o600)
            while data := src.read(1024 * 1024):
                check(stop)
                out.write(data)
        check(stop)
        temp.replace(folder / "Recording.wav")
        info = archive.metadata(folder)
        info.update(status="imported", finished=time.time())
        archive.write(folder, info)
        return audio.recording_tracks(folder)
    finally:
        temp.unlink(missing_ok=True)


def pack(data):
    return zlib.compress(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode(), level=2)


def unpack(data):
    return json.loads(zlib.decompress(data))


def blank():
    return {"text": "", "links": [], "notes": "", "evidence": [], "memo": ""}


def fingerprint(path):
    try:
        stat = Path(path).stat()
        return [stat.st_ino, stat.st_size, stat.st_mtime_ns]
    except OSError:
        return None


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


class Store:
    """Short independent transactions keep audio workers away from GTK state."""

    def __init__(self, root=None):
        self.root = paths.private(root or paths.DATA / "meetings")
        self.path = self.root / "projects.sqlite3"
        if self.path.is_symlink():
            raise RuntimeError("Choose a private folder for meeting data.")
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
            CREATE TABLE IF NOT EXISTS progress(
                job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, key TEXT, data BLOB,
                PRIMARY KEY(job,key));
            """)
        self.path.chmod(0o600)

    @contextmanager
    def session(self):
        db = sqlite3.connect(self.path, timeout=12)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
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

    def rename(self, key, title):
        title = title.strip()
        if not title or len(title) > 125 or not title.isprintable():
            raise ValueError("Enter a project name up to 125 characters.")
        with self.session() as db:
            db.execute("UPDATE projects SET title=?,updated=? WHERE id=?", (title, time.time(), key))

    def title(self, key):
        with self.session() as db:
            row = db.execute("SELECT title FROM projects WHERE id=?", (key,)).fetchone()
            return row[0] if row else ""

    def list(self, query=""):
        with self.session() as db:
            rows = db.execute(
                "SELECT id,title,updated,latest FROM projects ORDER BY updated DESC"
            ).fetchall()
            needle = query.strip().casefold()
            for row in rows:
                if needle and needle not in row["title"].casefold():
                    if not row["latest"]:
                        continue
                    data = unpack(
                        db.execute("SELECT data FROM revisions WHERE id=?", (row["latest"],)).fetchone()[0]
                    )
                    if all(needle not in data[k].casefold() for k in ("text", "memo", "notes")):
                        continue
                yield dict(row)

    def save(self, key, doc, reason="Edited", job=None, summary=""):
        packed = pack(doc)
        now = time.time()
        with self.session() as db:
            db.execute("BEGIN IMMEDIATE")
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
            if prev and prev[0] == packed:
                return False
            seq = db.execute(
                "INSERT INTO revisions(project,created,reason,data) VALUES (?,?,?,?)",
                (key, now, reason, packed),
            ).lastrowid
            db.execute("UPDATE projects SET updated=?,latest=? WHERE id=?", (now, seq, key))
        return True

    def read(self, key, revision=None):
        with self.session() as db:
            row = db.execute(
                """SELECT data FROM revisions JOIN projects ON projects.id=revisions.project
                               WHERE project=? AND revisions.id=coalesce(?,projects.latest)""",
                (key, revision),
            ).fetchone()
            return unpack(row[0]) if row else blank()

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

    def jobs(self, key=None):
        with self.session() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM jobs WHERE (? IS NULL OR project=?) ORDER BY created", (key, key)
                )
            ]

    def recover(self):
        with self.session() as db:
            db.execute("UPDATE jobs SET state='queued', message='Resuming' WHERE state='running'")
            db.execute("UPDATE jobs SET state='saved',message='Recovered audio' WHERE state='recording'")
        return {j["folder"] for j in self.jobs() if j["state"] in ("queued", "paused", "failed")}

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


def tracks_for(job):
    folder = paths.RECORDINGS / job["folder"]
    if not archive.safe(folder) or not folder.name == job["folder"]:
        raise ValueError("Audio is no longer in Recordings.")
    if job["take"] and archive.metadata(folder).get("id") != job["take"]:
        raise ValueError("The original recording is missing.")
    tracks = audio.recording_tracks(folder)
    if not tracks:
        raise ValueError("No playable tracks remain in this recording.")
    return tracks


class Checkpoint:
    """Read a completed segment only for the same files, job and processing version."""

    def __init__(self, store, job, tracks):
        self.store, self.job = store, job
        self.signature = json.dumps(
            [
                (k, p.stat().st_ino, p.stat().st_size, p.stat().st_mtime_ns)
                for k, p in sorted(tracks.items())
            ]
        )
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
