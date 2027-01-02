"""Exercise the real meeting store across a simulated worker restart, using only QA audio."""

from __future__ import annotations

import json
import secrets
import threading
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, engine, evidence, paths, project_backup, projects, speakers


class Trial:
    def __init__(self, stack, tmp, count):
        self.root = Path(tmp) / "db"
        stack.enter_context(patch.object(paths, "RECORDINGS", paths.private(Path(tmp) / "sessions")))
        self.store = projects.Store(self.root)
        self.key = self.store.new("Synthetic meeting")
        self.folder = audio.new_recording("Meeting")
        self.job = self.store.attach(
            self.key,
            self.folder,
            dict(meeting_engine="auto", label_speakers=True, speaker_count=count),
            "recording",
        )
        self.controls = audio.Controls()

    def mark(self):
        assert self.controls.bookmark() is not None
        assert archive.metadata(self.folder)["status"] == "starting"

    def verify(self, tracks):
        assert archive.metadata(self.folder)["status"] == "complete"
        saved = json.loads((self.folder / "bookmarks.json").read_text())
        assert saved and saved == self.controls.bookmarks
        for name in tracks:
            marks = archive.bookmarks(self.folder, name)
            assert marks and marks == sorted(marks) and len(marks) == len(saved)
        self.store.state(self.job, "running")
        first = self.store.jobs(self.key)[0]
        assert projects.tracks_for(first) == tracks
        options = json.loads(first["options"])
        stop = threading.Event()
        progress = projects.Checkpoint(self.store, self.job, tracks)
        cached = progress.cached
        seen = []

        def cut(key, fn):
            result = cached(key, fn)
            seen.append(key)
            if ":turns:" not in key:
                raise engine.Cancelled()
            return result

        with patch.object(progress, "cached", cut):
            try:
                audio.recognize(tracks, stop, lambda _: None, meeting=True, checkpoint=progress, **options)
            except engine.Cancelled:
                pass
            else:
                raise AssertionError("Unable to simulate interruption")
        print("Stored", len(seen), "stages before worker restart", flush=True)
        store = projects.Store(self.root)
        assert self.folder.name in store.recover()
        assert store.jobs(self.key)[0]["state"] == "queued"
        store.state(self.job, "running")
        cache = projects.Checkpoint(store, self.job, tracks)
        cached = cache.cached
        reused = []

        def resume(key, fn):
            if key in seen:
                reused.append(key)

                def fail():
                    raise AssertionError("Finished stage repeated after restart")

                return cached(key, fail)
            return cached(key, fn)

        reports = []
        with patch.object(cache, "cached", resume):
            text = audio.recognize(
                tracks,
                stop,
                lambda _: None,
                meeting=True,
                checkpoint=cache,
                report=reports.append,
                **options,
            )
        assert reused == seen and reports
        doc = projects.append_transcript(store.read(self.key), text, tracks)
        doc["memo"] = "Synthetic test note"
        assert store.save(self.key, doc, "Synthetic trial", job=self.job, summary=reports[0])
        assert not store.save(self.key, doc, "Retry", job=self.job)
        reopened = projects.Store(self.root)
        assert reopened.read(self.key) == doc and reopened.jobs(self.key)[0]["state"] == "done"
        assert len({row["id"] for row in doc["links"]}) == len(doc["links"])
        for source, path in tracks.items():
            links = [x for x in doc["links"] if x["source"] == source]
            assert links and len(links) == text.count(" · " + source + "]")
            for item in (links[0], links[len(links) // 2], links[-1]):
                assert projects.resolve_link(item) == path
        assert len(doc["links"]) == len(list(speakers.TIMED.finditer(text)))
        print(
            "Project verified with",
            len(saved),
            "bookmarks,",
            len(doc["links"]),
            "unique audio links,",
            len(reused),
            "reused stages,",
            reports[0],
            flush=True,
        )
        return text

    def round_trip(self, tracks):
        from tests.backup_large import digest

        store = projects.Store(self.root)
        doc = store.read(self.key)
        rows = list(evidence.passages(doc["text"], doc["links"]))
        choices = {evidence.key(row): "Key points" for row in rows[:: max(1, len(rows) // 24)] if row["id"]}
        doc["notes"], doc["evidence"] = evidence.reviewed(rows, choices)
        assert doc["evidence"]
        store.save(self.key, doc, "Reviewed synthetic passages")
        target = self.root.parent / "project.codi"
        password = secrets.token_urlsafe(32)
        stop = threading.Event()
        project_backup.create(store, self.key, target, password, stop)
        expected = {
            name: (digest(path), archive.bookmarks(path.parent, name)) for name, path in tracks.items()
        }
        with patch.object(paths, "RECORDINGS", paths.private(self.root.parent / "receiver")):
            library = projects.Store(self.root.parent / "receiver-db")
            with closing(project_backup.verify(target, password, stop)) as verified:
                key = project_backup.restore(library, verified, 1, stop)
            copy = projects.Store(library.root).read(key)
            assert all(copy[k] == doc[k] for k in ("text", "notes", "memo", "evidence"))
            assert evidence.verified(copy)
            files = projects.tracks_for(library.jobs(key)[0])
            assert {
                name: (digest(path), archive.bookmarks(path.parent, name)) for name, path in files.items()
            } == expected
            for old, new in zip(doc["links"], copy["links"], strict=True):
                assert old["id"] == new["id"] and old["time"] == new["time"]
                assert projects.resolve_link(new) == files[old["source"]]
            print(
                "Reopened encrypted copy with",
                len(copy["evidence"]),
                "exact excerpts, all tracks, bookmarks and links verified.",
                flush=True,
            )
