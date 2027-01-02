"""Verify resumable notes against generated, disposable meeting documents."""

import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from codi_voice import engine, evidence, note_progress, projects

EMPTY = '{"items":[]}'
ONE = '{"items":[{"line":1,"category":"Key points"}]}'


class NoteProgress(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = projects.Store(root)
        self.key = self.store.new()
        self.stop = threading.Event()
        lines = [f"Unusual synthetic observation number {n} next to the garden gate." for n in range(260)]
        self.text = "\n".join(lines)
        self.original = dict(projects.blank(), text=self.text, memo="Do not change my observations")
        self.store.save(self.key, self.original)
        self.parts = list(evidence.batches(evidence.passages(self.text, [])))
        self.assertGreater(len(self.parts), 2)
        self.model = Mock()
        self.model.complete.return_value = ONE

    def load(self):
        return note_progress.Progress(self.store, self.key)

    def test_resume_after_cancel_and_reopen(self):
        self.model.complete.side_effect = [ONE, engine.Cancelled()]
        with self.assertRaises(engine.Cancelled):
            self.load().generate(self.model, self.text, [], self.stop)
        self.assertEqual(self.store.note_status(self.key), 1)
        self.assertEqual(self.store.read(self.key), self.original)
        self.store = projects.Store(self.store.root)
        self.model.complete.side_effect = None
        cache = self.load()
        notes, proofs = cache.generate(self.model, self.text, [], self.stop)
        self.assertEqual(cache.reused, 1)
        self.assertEqual(len(proofs), len(self.parts))
        after = dict(self.original, notes=notes, evidence=proofs)
        self.assertTrue(evidence.verified(after))
        self.assertTrue(self.store.save(self.key, after, note_revision=cache.revision))
        self.assertEqual(len(self.store.history(self.key)), 2)
        self.assertFalse(self.store.note_status(self.key))
        self.assertEqual(self.store.read(self.key), after)

    def test_new_revision_invalidates_pending_and_finished_work(self):
        cache = self.load()
        result = cache.generate(self.model, self.text, [], self.stop)
        edited = dict(self.original, text="Another topic.\n" + self.text)
        self.store.save(self.key, edited)
        self.assertFalse(self.store.note_status(self.key))
        with self.assertRaisesRegex(ValueError, "changed"):
            cache.put(1, self.parts[0], [])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.store.save(
                self.key,
                dict(self.original, notes=result[0], evidence=result[1]),
                note_revision=cache.revision,
            )
        self.assertEqual(self.store.read(self.key), edited)

    def test_no_second_transcript_in_progress_and_delete_cascades(self):
        cache = self.load()
        cache.generate(self.model, self.text, [], self.stop)
        with self.store.session() as db:
            records = db.execute("SELECT data FROM note_progress").fetchall()
        self.assertEqual(len(records), len(self.parts))
        self.assertTrue(all(projects.unpack(data[0]) == [[0, "Key points"]] for data in records))
        self.store.forget(self.key)
        with self.store.session() as db:
            self.assertFalse(db.execute("SELECT 1 FROM note_progress").fetchone())

    def test_partial_invalid_reply_or_storage_failure_keeps_last_complete_part(self):
        self.model.complete.side_effect = [EMPTY, '{"items":[{"line":9999,"category":"Decisions"}]}']
        cache = self.load()
        with self.assertRaisesRegex(ValueError, "verify"):
            cache.generate(self.model, self.text, [], self.stop)
        self.assertEqual(self.load().get(1, self.parts[0]), [])
        self.assertIsNone(self.load().get(2, self.parts[1]))
        self.model.complete.side_effect = None
        with self.store.session() as db:
            db.execute(
                "CREATE TRIGGER fail BEFORE INSERT ON note_progress BEGIN SELECT RAISE(ABORT,'full'); END"
            )
        with self.assertRaisesRegex(RuntimeError, "storage"):
            self.load().generate(self.model, self.text, [], self.stop)
        self.assertEqual(self.store.note_status(self.key), 1)
        self.assertEqual(self.store.read(self.key), self.original)

    def test_missing_suggestions_does_not_leave_a_resume_loop(self):
        self.model.complete.return_value = EMPTY
        with self.assertRaisesRegex(ValueError, "No supporting"):
            self.load().generate(self.model, self.text, [], self.stop)
        self.assertFalse(self.store.note_status(self.key))

    def test_changed_source_identity_and_corrupt_cache_are_reprocessed(self):
        cache = self.load()
        part = self.parts[0]
        cache.put(1, part, [("Key points", part[0])])
        for change in ({"quote": "Different"}, {"id": "Other"}, {"time": "00:01"}, {"offset": 3}):
            self.assertIsNone(cache.get(1, [dict(part[0], **change)] + part[1:]))
        with self.store.session() as db:
            db.execute("UPDATE note_progress SET data=?", (b"bad",))
        self.assertIsNone(cache.get(1, part))
        for record in (
            [[True, "Decisions"]],
            [[2, "Other"]],
            [[5000, "Decisions"]],
            [[1, "Decisions"], [1, "Decisions"]],
            ["source"],
        ):
            signature = note_progress.digest(cache.revision, 1, part, record)
            with self.store.session() as db:
                db.execute(
                    "UPDATE note_progress SET data=?, signature=?", (projects.pack(record), signature)
                )
            self.assertIsNone(cache.get(1, part))
        cache.generate(self.model, self.text, [], self.stop)
        self.assertEqual(self.model.complete.call_count, len(self.parts))

    def test_failed_commit_preserves_ready_results(self):
        cache = self.load()
        first = cache.generate(self.model, self.text, [], self.stop)
        with self.store.session() as db:
            db.execute(
                "CREATE TRIGGER fail BEFORE INSERT ON revisions BEGIN SELECT RAISE(ABORT,'full'); END"
            )
        with self.assertRaises(sqlite3.Error):
            self.store.save(
                self.key,
                dict(self.original, notes=first[0], evidence=first[1]),
                note_revision=cache.revision,
            )
        model = Mock()
        self.assertEqual(self.load().generate(model, self.text, [], self.stop), first)
        model.complete.assert_not_called()
        self.assertEqual(self.store.read(self.key), self.original)

    def test_direct_cues_beyond_model_cap_and_ambiguous_statements(self):
        lines = ["Observation number " + str(i) for i in range(12)] + [
            "I might take the cameras.",
            "I am not going to send the agenda.",
            "I'll send the survey subject to approval.",
            "The appointment will start on Friday.",
            "The committee voted against the change.",
            "Ava is going to send the agenda tomorrow.",
            "Who is going to collect the surveys?",
            "I will bring the cameras on May 16.",
        ]
        self.model.complete.return_value = json.dumps(
            dict(items=[dict(line=i, category="Decisions") for i in range(1, 13)])
        )
        text = "\n".join(lines)
        notes, proofs = evidence.generate(self.model, text, [], self.stop)
        self.assertEqual(
            [p["category"] for p in proofs if p["category"] != "Key points"],
            ["Decisions", "Action items", "Action items", "Open questions"],
        )
        self.assertTrue(evidence.verified(dict(self.original, text=text, notes=notes, evidence=proofs)))
        self.assertEqual(evidence.classify(lines[15], "Decisions"), "Key points")
        for line in lines[12:15]:
            self.assertEqual(evidence.classify(line, "Action items"), "Key points")
