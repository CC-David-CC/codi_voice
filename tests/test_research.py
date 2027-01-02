"""Source-first recall and stale playback checks with synthetic files."""

import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, bookmark_names, engine, paths, policy, projects, research
from tests.test_backup import populate, take


class Archive(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", paths.private(self.root / "audio")))
        self.store = projects.Store(self.root / "db")

    def search(self, text="", **kwargs):
        return research.search(self.store, text, **kwargs)

    def test_no_words_yet_then_recognized_then_corrected_then_another_model(self):
        key = self.store.new("CS lecture")
        tracks = take(self.store, key, {audio.MIC: b"\x05\x00", audio.PLAYBACK: b"\x00\x09"}, seconds=28)
        folder = tracks[audio.MIC].parent
        past = time.time() - 3600 * 24 * 28
        archive.write(folder, dict(archive.metadata(folder), created=past))
        positions = [{"Microphone": 15.6, "Computer": 19.5}, {"Computer": 27.8}]
        paths.write_private(folder / "bookmarks.json", json.dumps(positions))
        [first, _], _ = bookmark_names.read(folder)
        bookmark_names.rename(folder, first, "Neural networks")
        [job] = self.store.jobs(key)
        for state in ("running", "failed", "paused", "saved"):
            self.store.state(job["id"], state)
            self.store = projects.Store(self.store.root)
            hits = self.search("NEURAL  networks").hits
            self.assertEqual(len(hits), 2)
            self.assertEqual([h.at for h in hits], [15.6, 19.5])
            for h in hits:
                self.assertEqual(h.date, past)
                self.assertEqual(h.quote, "")
                self.assertIsNone(h.locate("", []))
                self.assertEqual(h.resolve(), tracks[h.source])
                self.assertEqual(h.excerpt(), (h.at - 6, 24))
        self.assertEqual(len(self.search().hits), 3)
        text = "[00:15 · Speaker 1 · Microphone] Near all networks.\n[00:15 · Speaker 2 · Computer] Other device."
        doc = projects.append_transcript(projects.blank(), text, tracks)
        self.store.save(key, doc)
        a, b = self.search("neural networks").hits
        self.assertEqual(a.quote, "Near all networks.")
        self.assertEqual(b.quote, "Other device.")
        self.assertEqual(a.resolve(), tracks[audio.MIC])
        fixed = dict(doc, text=doc["text"].replace("Near all", "Neural"))
        fixed["links"] = [dict(v, offset=v["offset"] - (2 if v["offset"] else 0)) for v in fixed["links"]]
        self.store.save(key, fixed, "Corrected lecture")
        self.assertIsNone(a.locate(fixed["text"], fixed["links"]))
        a, b, direct = self.search("neural networks").hits
        self.assertEqual(a.at, 15.6)
        self.assertEqual(direct.at, 15)
        self.assertEqual(direct.uid, a.uid)
        self.assertNotEqual(direct.identity, a.identity)
        self.assertEqual(direct.locate(fixed["text"], fixed["links"])[0], 0)
        for hit in (a, b, direct):
            self.assertEqual(hit.resolve(), tracks[hit.source])
        second = projects.append_transcript(
            fixed, "[00:15 · Speaker 1 · Microphone] Neural networks compute.", tracks
        )
        self.store.attach(key, folder, {}, state="done")
        self.store.save(key, second, "Second model")
        self.assertEqual(len(self.search("cs lecture", bookmarks_only=True).hits), 3)
        self.assertEqual(len(self.search("neural networks").hits), 4)
        self.assertEqual(self.store.read(key, self.store.history(key)[1]["id"]), fixed)
        self.assertEqual(a.resolve(), tracks[audio.MIC])
        self.assertEqual(self.search("neural networks").hits[0].quote, "Neural networks compute.")

    def test_reprocess_pins_exact_audio_and_keeps_original_history(self):
        key, doc = populate(self.store)
        history = self.store.history(key)
        link = doc["links"][0]
        folder = Path(link["path"]).parent
        tracks = audio.recording_tracks(folder)
        files = {k: archive.fingerprint(p) for k, p in tracks.items()}
        options = {"meeting_engine": "cohere"}
        for take_id, expectations in [
            ("0000", files),
            (link["take"], {}),
            (link["take"], {audio.MIC: files[audio.MIC]}),
            (link["take"], dict(files, Microphone=None)),
            (link["take"], dict(files, Computer=[4, 5, 6])),
        ]:
            with self.assertRaises(ValueError):
                self.store.reprocess(folder, take_id, expectations, "Another", options)
            self.assertEqual(self.store.active(), key)
            self.assertEqual(len(list(self.store.list())), 1)
        with (
            patch.object(policy, "current", policy.Policy().temporary()),
            self.assertRaises(PermissionError),
        ):
            self.store.reprocess(folder, link["take"], files, "Private", options)
        new = self.store.reprocess(folder, link["take"], files, "Updated", options)
        self.assertNotEqual(key, new)
        self.assertEqual(self.store.active(), new)
        self.assertEqual(self.store.history(new), [])
        self.assertEqual(self.store.read(new), projects.blank())
        [job] = self.store.jobs(new)
        self.assertEqual(job["state"], "queued")
        self.assertEqual(json.loads(job["options"]), options)
        self.assertEqual(projects.tracks_for(job), tracks)
        os.utime(tracks[audio.MIC], ns=(110, 110))
        with self.assertRaises(ValueError):
            projects.Checkpoint(self.store, job["id"], tracks)
        self.assertEqual(self.store.read(key), doc)
        self.assertEqual(self.store.history(key), history)

    def test_failed_queue_transaction_cannot_leave_a_new_project_or_unpinned_job(self):
        key, doc = populate(self.store)
        link = doc["links"][0]
        folder = Path(link["path"]).parent
        files = {k: archive.fingerprint(p) for k, p in audio.recording_tracks(folder).items()}
        before = self.store.jobs()
        with self.store.session() as db:
            db.execute(
                "CREATE TRIGGER block BEFORE INSERT ON progress BEGIN SELECT RAISE(ABORT, 'no space'); END;"
            )
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.reprocess(folder, link["take"], files, "Retry", {"meeting_engine": "cohere"})
        reopened = projects.Store(self.store.root)
        self.assertEqual(reopened.active(), key)
        self.assertEqual(reopened.jobs(), before)
        self.assertEqual(reopened.read(key), doc)
        self.assertEqual([p["id"] for p in reopened.list()], [key])

    def test_other_source_or_duplicate_time_never_owns_audio(self):
        key, doc = populate(self.store)
        (hit,) = [h for h in self.search("cameras").hits if not h.mark]
        self.assertEqual(hit.source, "Microphone")
        self.assertEqual(hit.uid, doc["links"][-1]["id"])
        self.assertNotEqual(hit.resolve(), projects.resolve_link(doc["links"][0]))
        self.assertEqual(hit.speaker, "David")
        for term in ("Action items", "david"):
            self.assertEqual([x.uid for x in self.search(term).hits if not x.mark], [hit.uid])
        self.assertEqual(len(self.search("", limit=2).hits), 2)
        self.assertTrue(self.search("", limit=2).more)
        audiofile = hit.resolve()
        os.utime(audiofile, ns=(100, 100))
        self.assertIsNone(hit.resolve())
        self.assertTrue(self.search().issues)
        self.assertTrue(any("cameras" in h.quote for h in self.search("cameras").hits))
        self.assertFalse(any(h.resolve() == audiofile for h in self.search().hits))
        self.assertEqual(self.store.read(key), doc)

    def test_unreadable_text_cannot_hide_bookmarks(self):
        key, _ = populate(self.store)
        with self.store.session() as db:
            db.execute("UPDATE revisions SET data=? WHERE project=?", (bytes(128), key))
        result = self.search()
        self.assertEqual(result.issues, 1)
        self.assertEqual(len(result.hits), 6)
        self.assertTrue(all(x.resolve() and not x.quote for x in result.hits))

    def test_unavailable_track_and_changed_name_do_not_redirect_bookmark(self):
        key = self.store.new("Class")
        tracks = take(self.store, key, {audio.MIC: b"\x10\x01", audio.PLAYBACK: b"\x00\x21"})
        saved = self.search().hits
        mic, computer = saved[0], saved[1]
        self.assertEqual(mic.source, audio.MIC)
        self.assertEqual(computer.source, audio.PLAYBACK)
        micfile = tracks[audio.MIC]
        folder = micfile.parent
        other = folder / "different"
        other.write_bytes(tracks[audio.PLAYBACK].read_bytes())
        other.replace(micfile)
        self.assertIsNone(mic.resolve())
        self.assertEqual(computer.resolve(), tracks[audio.PLAYBACK])
        self.assertNotIn(audio.MIC, audio.recording_report(folder).tracks)
        with self.assertRaises(ValueError):
            archive.checked_files(folder)
        paths.write_private(folder / "bookmarks.json", "[1.5]")
        self.assertIsNone(computer.resolve())

    def test_text_only_cancellation_and_temporary_profiles(self):
        key = self.store.new("Lecture")
        doc = dict(projects.blank(), text="Quantum networks\nΔοκιμή")
        self.store.save(key, doc)
        (hit,) = self.search("δοκιμή").hits
        self.assertEqual(hit.locate(doc["text"], []), (17, len(doc["text"])))
        self.assertFalse(hit.resolve())
        self.assertIsNone(hit.excerpt())
        self.assertFalse(self.search("quantum", bookmarks_only=True).hits)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(engine.Cancelled):
            self.search(stop=stop)
        with (
            patch.object(policy, "current", policy.Policy().temporary()),
            self.assertRaises(PermissionError),
        ):
            self.search("quantum")
