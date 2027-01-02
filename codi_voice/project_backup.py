"""Transfer a single saved project. The receiving workspace always gets a copy."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import archive, audio, bookmark_names, paths, policy, projects, sealed, wave_io
from . import backup_schema as schema
from .engine import check

SOURCE_CHANGED = "An original recording is missing or has changed. Check Projects → Audio. You can still export the current text."
BUSY = "Finish or pause this project's recording and transcription before making a backup."
CHANGED = "The saved project changed. Check it and make the backup again."
NOT_SAVED = "Could not save the backup. Check the folder, free space and drive connection."
NOT_RESTORED = "Could not add the copy. Check storage and reopen Projects before retrying."


def permitted():
    policy.require("files")
    policy.require("project_backup")


def progress(report, title):
    last = -1

    def update(done, total):
        nonlocal last
        amount = min(100, int(100 * done / max(1, total)))
        if amount > last:
            report(f"{title} · {amount}%")
            last = amount

    return update


@dataclass
class Take:
    folder: Path
    info: dict
    files: dict
    tracks: dict
    lengths: dict
    summary: dict

    def unchanged(self):
        if archive.checked_files(self.folder) != self.files or archive.metadata(self.folder) != self.info:
            raise ValueError(SOURCE_CHANGED)


def source(job):
    folder = paths.RECORDINGS / job["folder"]
    try:
        files = archive.checked_files(folder)
        info = archive.metadata(folder)
        if folder.name != job["folder"] or not archive.known(folder, info) or job["take"] != info["id"]:
            raise ValueError(SOURCE_CHANGED)
        recording = audio.recording_report(folder)
        if not recording.tracks or {f"{s}.wav" for s in recording.tracks} != {
            f for f in files if f.endswith(".wav")
        }:
            raise ValueError(SOURCE_CHANGED)
        marks = (
            archive.read_metadata(folder / "bookmarks.json", 1024**2) if "bookmarks.json" in files else []
        )
        summary = dict(
            id=job["take"],
            created=info.get("original_time", info["created"]),
            marks=marks,
            tracks={label: files[path.name][1] for label, path in recording.tracks.items()},
            sources=info.get("sources", list(recording.tracks)),
            stopped=info.get("stopped", {}),
            end=info.get("end", ""),
        )
        if bookmark_names.FILE in files:
            names = bookmark_names.decode(
                archive.read_metadata(folder / bookmark_names.FILE, bookmark_names.LIMIT),
                job["take"],
                marks,
            )
            if names:
                summary["labels"] = names
        result = Take(folder, info, files, recording.tracks, recording.lengths, summary)
        result.unchanged()
        return result
    except (ValueError, OSError, RecursionError) as exc:
        raise ValueError(SOURCE_CHANGED) from exc


def saved(store, key):
    title = store.title(key)
    records = store.history(key)
    jobs = store.jobs(key)
    if not title or not (records or jobs):
        raise ValueError("Select a saved project with audio or meeting text.")
    if len(records) > schema.MAX_COUNT or len(jobs) > schema.MAX_COUNT:
        raise ValueError("This project exceeds the backup limit. Export text separately.")
    if any(job["state"] not in ("done", "saved", "paused", "failed") for job in jobs):
        raise ValueError(BUSY)
    with store.session() as db:
        row = db.execute("SELECT latest FROM projects WHERE id=?", (key,)).fetchone()
        if not row or row[0] != (records[0]["id"] if records else None):
            raise ValueError(CHANGED)
    return title, records, jobs


def export_record(store, key, revision, takes):
    doc = store.read(key, revision["id"])
    for link in doc["links"]:
        take = takes.get(link.get("take"))
        if not take:
            raise ValueError(SOURCE_CHANGED)
        path = take.tracks.get(link["source"])
        if not path or str(path) != link.get("path") or link.get("file") != list(take.files[path.name][:3]):
            raise ValueError(SOURCE_CHANGED)
        del link["path"], link["file"]
    return dict(created=revision["created"], reason=revision["reason"], document=doc)


def copy_bytes(src, n, write, stop):
    while n:
        check(stop)
        part = src.read(min(n, sealed.BLOCK))
        if not part:
            raise ValueError("An audio file ended early. Check the original recording.")
        write(part)
        n -= len(part)


def create(store, key, path, secret, stop, report=lambda _: None):
    permitted()
    check(stop)
    try:
        target = path.parent.resolve(strict=True)
        if any(target.is_relative_to(root.resolve()) for root in (paths.RECORDINGS, store.root)):
            raise ValueError("Choose a backup folder outside the recordings and meeting library.")
        snapshot = saved(store, key)
        title, records, jobs = snapshot
        takes = {}
        for job in jobs:
            check(stop)
            token = job["take"]
            if token in takes:
                if takes[token].folder.name != job["folder"]:
                    raise ValueError(SOURCE_CHANGED)
                continue
            takes[token] = source(job)
        data = schema.manifest(
            dict(
                title=title,
                created=time.time(),
                revisions=len(records),
                recordings=[take.summary for take in takes.values()],
            )
        )
        header = schema.encode(data, schema.MAX_INDEX)
        audio_bytes = sum(sum(t.summary["tracks"].values()) for t in takes.values())
        if audio_bytes + len(header) > sealed.MAX_BODY:
            raise ValueError("This backup would exceed 16 GiB.")
        sealed.room(target, audio_bytes + len(header))
        durations = {
            (uid, label): length for uid, take in takes.items() for label, length in take.lengths.items()
        }

        def produce(write):
            write(header)
            advance = progress(report, "Backing up original audio")
            written = 0

            def block(b):
                nonlocal written
                write(b)
                written += len(b)
                advance(written, audio_bytes)

            for take in takes.values():
                take.unchanged()
                for label, wav in take.tracks.items():
                    with wave_io.checked(wav) as (src, signature):
                        if signature[1:] != take.files[wav.name]:
                            raise ValueError(SOURCE_CHANGED)
                        copy_bytes(src, take.summary["tracks"][label], block, stop)
            advance = progress(report, "Checking notes and history")
            identities = {}
            total = 0
            for i, revision in enumerate(reversed(records), 1):
                check(stop)
                item = export_record(store, key, revision, takes)
                schema.validate_revision(item, durations, identities)
                blob = schema.encode(item, schema.MAX_REVISION)
                total += len(blob)
                if total > schema.MAX_HISTORY:
                    raise ValueError("The revision history exceeds 1 GiB. Export the text instead.")
                sealed.room(target, len(blob))
                write(blob)
                advance(i, len(records))
            for take in takes.values():
                take.unchanged()
            if snapshot != saved(store, key):
                raise ValueError(CHANGED)

        sealed.create(path, secret, stop, produce, progress(report, "Verifying saved backup"))
        policy.audit("backup", "Meeting")
        return path
    except FileExistsError as exc:
        raise ValueError("A file already exists there. Choose a new name for the backup.") from exc
    except (OSError, sqlite3.Error) as exc:
        raise RuntimeError(NOT_SAVED) from exc


@dataclass
class Verified:
    stream: object
    index: schema.Index
    signature: tuple

    def close(self):
        self.stream.close()


def verify(path, secret, stop, report=lambda _: None):
    permitted()
    try:
        stream = sealed.unlock(path, secret, stop, progress(report, "Verifying backup"))
        try:
            report("Checking tracks, links and revisions…")
            index = schema.inspect(stream, stop)
            policy.audit("verify_backup", "Meeting")
            return Verified(stream, index, wave_io.identity(stream))
        except BaseException:
            stream.close()
            raise
    except OSError as exc:
        raise RuntimeError(
            "Could not read this backup. Check the drive, file type and available space."
        ) from exc


def cleanup(store, token=None):
    """Remove only uncommitted copies reserved in this library.

    A crash may leave private, partially written files. Require both the database
    journal and the per-recording token. Leave ambiguous folders for review.
    """
    issues = 0
    with store.session() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT folder,take,token FROM restoring WHERE ? IS NULL OR token=?", (token, token)
        ).fetchall()
        for row in rows:
            try:
                folder = paths.RECORDINGS / row["folder"]
                if (
                    folder.parent != paths.RECORDINGS
                    or folder.name != row["folder"]
                    or not (schema.identifier(row["take"]) and schema.identifier(row["token"]))
                    or db.execute(
                        "SELECT 1 FROM jobs WHERE folder=? OR take=? LIMIT 1", (row["folder"], row["take"])
                    ).fetchone()
                ):
                    raise ValueError()
                if os.path.lexists(folder):
                    files = archive.checked_files(folder)
                    info = archive.metadata(folder)
                    if info.get("restored_by") != row["token"] or info.get("id") != row["take"]:
                        raise ValueError()
                    # Delete the ownership marker last so an interrupted cleanup is retryable.
                    for name in sorted(files, key=lambda name: name == "recording.json"):
                        (folder / name).unlink()
                    folder.rmdir()
                    paths.sync_directory(paths.RECORDINGS)
                db.execute("DELETE FROM restoring WHERE folder=? AND take=? AND token=?", tuple(row))
            except OSError, ValueError:
                issues += 1
    return issues


def reserve(store, token, days):
    folder = audio.new_recording("Meeting", days)
    info = archive.metadata(folder)
    info.update(status="restoring", restored_by=token)
    archive.write(folder, info)
    try:
        with store.session() as db:
            db.execute("INSERT INTO restoring VALUES(?,?,?)", (folder.name, info["id"], token))
    except BaseException:
        # No user content has entered this new directory yet.
        if list(folder.iterdir()) == [folder / "recording.json"] and archive.metadata(folder) == info:
            (folder / "recording.json").unlink()
            folder.rmdir()
        raise
    return folder, info


def materialize(store, token, verified, days, stop, report):
    index = verified.index
    stream = verified.stream
    stream.seek(index.audio_start)
    advance = progress(report, "Restoring audio")
    written = 0
    takes = {}
    for take in index.manifest["recordings"]:
        check(stop)
        folder, info = reserve(store, token, days)
        for label, length in take["tracks"].items():
            wav = folder / (label + ".wav")
            with wav.open("xb") as out:
                os.fchmod(out.fileno(), 0o600)

                def put(data, out=out):
                    nonlocal written
                    out.write(data)
                    written += len(data)
                    advance(written, index.audio_size)

                copy_bytes(stream, length, put, stop)
                out.flush()
                os.fsync(out.fileno())
            with wave_io.checked(wav):
                pass
        if take["marks"]:
            paths.write_private(folder / "bookmarks.json", json.dumps(take["marks"], separators=(",", ":")))
        if take.get("labels"):
            data = bookmark_names.payload(info["id"], take["labels"], take["marks"])
            paths.write_private(folder / bookmark_names.FILE, json.dumps(data, ensure_ascii=False) + "\n")
        info.update(
            status="imported",
            finished=time.time(),
            original_time=take["created"],
            originals=archive.originals(folder),
            sources=take["sources"],
            stopped=take["stopped"],
            end=take["end"],
        )
        archive.write(folder, info)
        fingerprints = {label: projects.fingerprint(folder / (label + ".wav")) for label in take["tracks"]}
        if not all(fingerprints.values()):
            raise ValueError("A restored file is unavailable. Check your storage.")
        takes[take["id"]] = (folder, info["id"], fingerprints)
    schema.ensure(stream.tell() == index.revisions_start)
    return takes


def commit(store, token, verified, takes, stop, report):
    index = verified.index
    now = time.time()
    title = "Restored · " + index.manifest["title"]
    advance = progress(report, "Restoring meeting history")
    with store.session() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO projects VALUES(?,?,?,NULL)", (token, title[:125], now))
        latest = None
        for i, revision in enumerate(index.history(verified.stream, stop), 1):
            doc = revision["document"]
            for link in doc["links"]:
                folder, uid, files = takes[link["take"]]
                source = link["source"]
                link.update(path=str(folder / (source + ".wav")), file=files[source], take=uid)
            latest = db.execute(
                "INSERT INTO revisions(project,created,reason,data) VALUES(?,?,?,?)",
                (token, revision["created"], revision["reason"], projects.pack(doc, canonical=True)),
            ).lastrowid
            advance(i, index.manifest["revisions"])
        db.execute("UPDATE projects SET latest=? WHERE id=?", (latest, token))
        for folder, uid, files in takes.values():
            check(stop)
            info = archive.metadata(folder)
            actual = archive.checked_files(folder)
            if (
                info.get("id") != uid
                or info.get("restored_by") != token
                or not all(actual.get(label + ".wav", ())[:3] == tuple(sig) for label, sig in files.items())
            ):
                raise ValueError("A restored track changed. Check Recordings.")
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,'saved',?,'{}',?)",
                (uuid.uuid4().hex, token, folder.name, uid, now, "Restored from backup"),
            )
        if db.execute("DELETE FROM restoring WHERE token=?", (token,)).rowcount != len(takes):
            raise ValueError("The recording library changed. Check the restored files.")
        if wave_io.identity(verified.stream) != verified.signature:
            raise schema.Invalid()
        check(stop)


def restore(store, verified, days, stop, report=lambda _: None):
    """The caller owns the verified file. Keep the library lease through rollback."""
    permitted()
    check(stop)
    if verified.stream.closed or wave_io.identity(verified.stream) != verified.signature:
        raise schema.Invalid()
    index = verified.index
    token = uuid.uuid4().hex
    temporary = store._lease is None
    if temporary:
        store.reserve()
    try:
        try:
            sealed.room(paths.RECORDINGS, index.audio_size)
            sealed.room(store.root, index.size - index.audio_size)
            try:
                takes = materialize(store, token, verified, days, stop, report)
                commit(store, token, verified, takes, stop, report)
            except BaseException:
                cleanup(store, token)
                raise
            policy.audit("restore_copy", "Meeting")
            return token
        finally:
            if temporary:
                store.release()
    except (OSError, sqlite3.Error) as exc:
        raise RuntimeError(NOT_RESTORED) from exc
