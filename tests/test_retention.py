"""Retention and pending job review use disposable files. Never touch the user's Trash."""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, paths, policy, projects, storage


class Library(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", paths.private(self.root / "audio")))
        self.store = projects.Store(self.root / "projects", reserve=True)
        self.addCleanup(self.store.release)
        self.folder = audio.new_recording("Meeting", 1)
        self.wav = self.folder / "Microphone.wav"
        self.file = self.folder / "recording.json"
        self.wav.write_bytes(bytes(64))
        self.info = dict(archive.metadata(self.folder), status="complete", created=100, finished=104)
        archive.write(self.folder, self.info)
        self.stop = threading.Event()

    def scan(self):
        return storage.scan(self.store, self.stop)

    def test_suspicious_metadata_requires_review(self):
        for attrs in [
            dict(format=True),
            dict(id="changed"),
            dict(id=0),
            dict(days=True),
            dict(days=[]),
            dict(days=-1),
            dict(mode="Talk"),
            dict(mode={}),
            dict(status="starting"),
            dict(finished=-5),
            dict(created=False),
            dict(finished=float("inf")),
            dict(finished=105, created=106),
            dict(created=float("nan")),
        ]:
            with self.subTest(overrides=attrs):
                archive.write(self.folder, dict(self.info, **attrs))
                [take] = self.scan().audio
                self.assertEqual(take.status, "Check")
                with self.assertRaises(ValueError):
                    storage.change(take, 0, self.store)
        for raw in ["{", "[]", '{"format":1,"format":1}', json.dumps(self.info) + " " * 16500, "[" * 4000]:
            self.file.write_text(raw)
            self.assertFalse(archive.metadata(self.folder))
        self.file.unlink()
        os.mkfifo(self.file)
        self.assertFalse(archive.metadata(self.folder))

    def test_folder_identity_and_changed_tracks(self):
        [take] = self.scan().audio
        self.assertEqual(take.status, "Overdue")
        self.assertIn("has passed", take.consequence(1, time.time()))
        self.assertTrue(archive.known(self.folder.with_name(self.folder.name + " (11)"), self.info))
        self.assertFalse(archive.known(self.folder.with_name("custom - Meeting"), self.info))
        os.link(self.wav, self.root / "other.wav")
        self.assertEqual(self.scan().count("Check"), 1)
        (self.root / "other.wav").unlink()
        self.wav.write_bytes(b"another take")
        with patch.object(archive, "trash") as remove:
            with self.assertRaises(ValueError):
                storage.move(take, self.store)
            remove.assert_not_called()
        (self.folder / "other.data").write_bytes(b"keep")
        self.assertEqual(self.scan().count("Check"), 1)
        self.assertEqual(archive.metadata(self.folder)["days"], 1)

    def test_managed_shared_and_cancel(self):
        [take] = self.scan().audio
        cfg = policy.parse('{"version":1,"profile":"managed","recording_days":30}')
        with patch.object(policy, "current", cfg), self.assertRaises(PermissionError):
            storage.change(take, 30, self.store)
        with patch.object(policy, "current", policy.Policy().temporary()):
            with self.assertRaises(PermissionError):
                self.scan()
            with self.assertRaises(ValueError):
                storage.change(take, 0, self.store)
            with self.assertRaises(PermissionError):
                self.store.change_pending({}, "resume")
        self.stop.set()
        self.assertIsNone(self.scan())
        self.assertEqual(archive.metadata(self.folder), self.info)

    def test_review_is_bound_to_unfinished_work_and_its_state(self):
        [before] = self.scan().audio
        key = self.store.new()
        identifier = self.store.attach(key, self.folder, {}, "failed")
        checkpoint = projects.Checkpoint(self.store, identifier, {"Microphone": self.wav})
        checkpoint.cached("clip", lambda: "unfinished")
        snapshot = self.scan()
        self.assertEqual(snapshot.count("Held"), 1)
        with self.assertRaises(ValueError):
            storage.change(before, 0, self.store)
        [job] = snapshot.jobs
        self.store.change_pending(job, "resume")
        with self.assertRaises(ValueError):
            self.store.change_pending(job, "discard")
        [queued] = self.store.pending()
        with self.assertRaises(ValueError):
            self.store.change_pending(queued, "discard")
        self.store.change_pending(queued, "pause")
        [paused] = self.store.pending()
        for attr in ("id", "project", "folder", "take", "state"):
            with self.assertRaises(ValueError):
                self.store.change_pending(dict(paused, **{attr: "changed"}), "discard")
        self.assertEqual(checkpoint.cached("clip", lambda: "lost"), "unfinished")
        self.store.change_pending(paused, "discard")
        self.assertFalse(self.store.pending())
        with self.store.session() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM progress").fetchone()[0], 0)
        self.assertTrue(self.wav.exists())
        self.assertEqual(self.store.jobs(key)[0]["state"], "saved")
        self.assertEqual(self.scan().count("Overdue"), 1)
