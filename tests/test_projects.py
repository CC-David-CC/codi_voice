"""Durability tests use disposable local WAVs and no assistant account."""

import json
import os
import sqlite3
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, engine, evidence, paths, projects


class Projects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", self.root / "recordings"))
        self.enterContext(patch.object(paths, "CACHE", self.root))
        self.folder = audio.new_recording("Meeting")
        self.wav = self.folder / "Microphone.wav"
        with wave.open(str(self.wav), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(b"\x04\x20" * 16000 * 80)
        self.store = projects.Store(self.root / "projects")
        self.key = self.store.new("Class project")
        self.tracks = audio.recording_tracks(self.folder)
        self.text = "[00:00 · Speaker 1 · Microphone] Welcome.\n\n[00:07 · David (Speaker 2) · Microphone] I'll bring the cameras on Friday."
        self.doc = projects.append_transcript(projects.blank(), self.text, self.tracks)

    def test_same_revision_with_different_json_order_never_counts_as_an_edit(self):
        self.store.save(self.key, self.doc)
        revision = self.store.history(self.key)[0]
        legacy = dict(reversed(self.doc.items()))
        legacy["links"] = [dict(reversed(v.items())) for v in self.doc["links"]]
        with self.store.session() as db:
            db.execute("UPDATE revisions SET data=? WHERE id=?", (projects.pack(legacy), revision["id"]))
        self.assertFalse(self.store.save(self.key, self.doc))
        self.assertEqual(self.store.history(self.key), [revision])

    def test_failed_note_save_rolls_back_title_and_revision_together(self):
        self.store.save(self.key, self.doc)
        before = self.store.history(self.key)
        with self.store.session() as db:
            db.execute(
                "CREATE TRIGGER save_error BEFORE INSERT ON revisions BEGIN SELECT RAISE(ABORT,'write failed'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.save(self.key, dict(self.doc, memo="Another memo"), title="New title")
        self.assertEqual(self.store.history(self.key), before)
        self.assertEqual(self.store.title(self.key), "Class project")
        self.assertEqual(self.store.read(self.key), self.doc)

    def test_search_stops_before_decoding_a_later_meeting(self):
        self.store.save(self.key, self.doc)
        token = threading.Event()
        token.set()
        with patch.object(projects, "unpack", side_effect=AssertionError("cancelled")):
            self.assertEqual(list(self.store.list("cameras", stop=token)), [])

    def test_history_and_search_survive_reopen(self):
        self.store.save(self.key, self.doc)
        self.assertFalse(self.store.save(self.key, self.doc))
        self.store.save(self.key, {**self.doc, "memo": "Room 234"})
        store = projects.Store(self.root / "projects")
        self.assertEqual(store.active(), self.key)
        self.assertEqual(store.read(self.key)["memo"], "Room 234")
        self.assertEqual([p["id"] for p in store.list("234")], [self.key])
        self.assertEqual(len(list(store.list("CAMERAS"))), 1)
        history = store.history(self.key)
        self.assertEqual(len(history), 2)
        before = store.read(self.key, history[-1]["id"])
        self.assertEqual(before, self.doc)
        store.save(self.key, before, "Restore")
        self.assertEqual(len(store.history(self.key)), 3)
        self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(store.root.stat().st_mode & 0o777, 0o700)

    def test_job_checkpoint_recovery_and_exactly_once_append(self):
        job = self.store.attach(self.key, self.folder, {}, "running")
        cache = projects.Checkpoint(self.store, job, self.tracks)
        self.assertEqual(cache.cached("clip", lambda: "original"), "original")
        store = projects.Store(self.root / "projects")
        self.assertIn(self.folder.name, store.recover())
        self.assertEqual(store.jobs()[0]["state"], "queued")
        self.assertEqual(projects.tracks_for(store.jobs()[0]), self.tracks)
        recovered = projects.Checkpoint(store, job, self.tracks)
        self.assertEqual(recovered.cached("clip", lambda: "repeat"), "original")
        store.state(job, "running")
        self.assertTrue(store.save(self.key, self.doc, "Transcribed", job))
        self.assertFalse(store.save(self.key, self.doc, "Transcribed", job))
        self.assertEqual(store.jobs()[0]["state"], "done")
        self.assertEqual(len(store.history(self.key)), 1)
        with store.session() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM progress").fetchone()[0], 0)

    def test_partial_transcription_resumes_at_next_unfinished_clip(self):
        job = self.store.attach(self.key, self.folder, {}, "running")

        def run():
            return audio.recognize(
                self.tracks,
                threading.Event(),
                lambda _: None,
                meeting=True,
                checkpoint=projects.Checkpoint(self.store, job, self.tracks),
            )

        with patch.object(audio, "transcribe", side_effect=["One", engine.Cancelled()]):
            with self.assertRaises(engine.Cancelled):
                run()
        with patch.object(audio, "transcribe", side_effect=["Two", "Three"]) as speech:
            text = run()
            self.assertEqual(speech.call_count, 2)
            self.assertEqual(text.count("One"), 1)
            self.assertIn("Three", text)
        os.utime(self.wav, ns=(0, 3))
        with self.assertRaisesRegex(ValueError, "changed"):
            run()

    def test_new_audio_ids_and_evidence_are_independent_of_display_time(self):
        updated = projects.append_transcript(self.doc, self.text, self.tracks)
        self.assertEqual(len(set(link["id"] for link in updated["links"])), 4)
        self.assertIn("Speaker 3", updated["text"])
        self.assertEqual(projects.resolve_link(updated["links"][0]), self.wav)
        other = self.root / "other.wav"
        self.wav.rename(other)
        self.wav.symlink_to(other)
        self.assertIsNone(projects.resolve_link(updated["links"][0]))
        self.assertIsNone(projects.resolve_link({**updated["links"][0], "path": str(other)}))

    def test_import_retains_original_with_durable_copy(self):
        copy = projects.import_audio(self.wav, 7, threading.Event())["Recording"]
        self.assertNotEqual(copy, self.wav)
        self.assertEqual(copy.read_bytes(), self.wav.read_bytes())
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        ref = projects.link_text("[00:00 · Recording] New.", {"Recording": copy})[0]
        self.assertEqual(projects.resolve_link(ref), copy)
        copy.write_bytes(b"unrelated audio")
        self.assertIsNone(projects.resolve_link(ref))

    def test_file_replacement_in_same_folder_disables_replay(self):
        ref = self.doc["links"][0]
        self.assertEqual(projects.resolve_link(ref), self.wav)
        self.wav.write_bytes(b"different audio")
        self.assertIsNone(projects.resolve_link(ref))

    def test_running_project_cannot_be_removed(self):
        self.store.attach(self.key, self.folder, {}, "running")
        with self.assertRaises(ValueError):
            self.store.forget(self.key)
        self.assertEqual(self.store.active(), self.key)

    def test_review_can_remove_recategorize_and_preserve_on_append(self):
        items = list(evidence.entries(self.text, self.doc["links"]))
        edits = {items[0]["offset"]: "Remove", items[1]["offset"]: "Decisions"}
        notes, refs = evidence.reviewed(items, edits)
        self.assertNotIn("Welcome", notes)
        self.assertEqual(refs[0]["category"], "Decisions")
        doc = projects.append_transcript(dict(self.doc, notes=notes, evidence=refs), self.text, self.tracks)
        self.assertEqual(doc["evidence"], refs)
        self.assertEqual(doc["notes"], notes)

    def test_generated_action_is_always_a_source_quote(self):
        model = Mock()
        model.complete.return_value = json.dumps(
            {
                "items": [
                    {"line": 2, "category": "Action items", "text": "Invented quote"},
                    {"line": 6, "category": "Decisions"},
                    {"line": 1, "category": "Wrong group"},
                    {"line": 2, "category": "Key points"},
                ]
            }
        )
        title, items = evidence.generate(model, self.text, self.doc["links"], threading.Event())
        self.assertIn("David", title)
        self.assertIn("I'll bring the cameras on Friday.", title)
        self.assertNotIn("Invented", title)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["uid"], self.doc["links"][1]["id"])
        link, start, length = evidence.clip(items[0]["uid"], self.doc["links"])
        self.assertEqual(start, 5)
        self.assertGreaterEqual(length, 8)
        self.assertEqual(projects.resolve_link(link), self.wav)
        title, items = evidence.generate(model, self.text, [], threading.Event())
        self.assertIn("Text only", title)
        self.assertEqual(items[0]["uid"], "")
        model.complete.return_value = '{"items":[{"line":0,"category":"Action items"}]}'
        with self.assertRaises(ValueError):
            evidence.generate(model, self.text, self.doc["links"], threading.Event())

    def test_manual_correction_cannot_retarget_unchanged_audio(self):
        altered = self.text.replace("00:07", "00:55")
        rows = list(evidence.entries(altered, self.doc["links"]))
        self.assertTrue(rows[0]["id"])
        self.assertFalse(rows[1]["id"])

    def test_recovered_capture_never_automatically_activates_a_microphone(self):
        self.store.attach(self.key, self.folder, {}, "recording")
        self.store.recover()
        self.assertEqual(self.store.jobs()[0]["state"], "saved")
        self.store.forget(self.key)
        self.assertFalse(list(self.store.list()))
        self.assertTrue(self.wav.exists())
