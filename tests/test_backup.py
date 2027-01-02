"""Project backup tests use private synthetic recordings and random test secrets."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import (
    archive,
    audio,
    bookmark_names,
    engine,
    evidence,
    paths,
    policy,
    projects,
    sealed,
)
from codi_voice import backup_schema as schema
from codi_voice import project_backup as backup


def take(store, key, tracks, seconds=4):
    folder = audio.new_recording("Meeting", days=30)
    with archive.capturing(folder, tracks):
        for source, sample in tracks.items():
            with wave.open(str(folder / (source + ".wav")), "wb") as wav:
                wav.setparams((1, 2, audio.RATE, 0, "NONE", ""))
                wav.writeframes(sample * audio.RATE * seconds)
        paths.write_private(folder / "bookmarks.json", json.dumps([0.25, 1.75]))
    store.attach(key, folder, {}, state="done")
    return audio.recording_tracks(folder)


def populate(store, length=4):
    key = store.new("Studio rehearsal")
    track1 = take(store, key, {"Microphone": b"\x01\x02", "Computer": b"\x19\x02"}, length)
    track2 = take(store, key, {"Microphone": b"\x00\x04"}, length)
    text = "[00:01 · Speaker 1 · Microphone] We agreed to use the studio.\n[00:03 · Speaker 2 · Computer] Who will bring the equipment?"
    doc = projects.append_transcript(projects.blank(), text, track1)
    store.save(key, doc, "Added recording")
    doc = projects.append_transcript(
        doc, "[00:01 · Speaker 1 · Microphone] I will bring the cameras on Friday.", track2
    )
    doc["text"] = doc["text"].replace("Speaker 3 ·", "David (Speaker 3) ·")
    doc["memo"] = "Studio 7 · 研究"
    rows = list(evidence.entries(doc["text"], doc["links"]))
    doc["notes"], doc["evidence"] = evidence.reviewed(
        rows,
        {
            r["offset"]: v
            for r, v in zip(rows, ("Decisions", "Open questions", "Action items"), strict=True)
        },
    )
    store.save(key, doc, "Reviewed")
    return key, doc


class Projects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.audio = self.root / "originals"
        self.enterContext(patch.object(paths, "RECORDINGS", self.audio))
        self.store = projects.Store(self.root / "db")
        self.key, self.doc = populate(self.store)
        self.out = self.root / "safe.codi"
        self.password = secrets.token_urlsafe(27)
        self.stop = threading.Event()

    def make(self, **kwargs):
        return backup.create(self.store, self.key, self.out, self.password, self.stop, **kwargs)

    def unlocked(self):
        return self.enterContext(closing(backup.verify(self.out, self.password, self.stop)))

    def restore(self, verified, **kwargs):
        return backup.restore(self.store, verified, 7, self.stop, **kwargs)

    def assert_clean(self):
        self.assertEqual([r["id"] for r in self.store.list()], [self.key])
        self.assertEqual(len(list(self.audio.iterdir())), 2)
        self.assertEqual(self.store.active(), self.key)
        self.assertEqual(self.store.read(self.key), self.doc)
        with self.store.session() as db:
            self.assertFalse(db.execute("SELECT * FROM restoring").fetchall())

    def test_separate_library_restores_originals_history_and_duplicate_timestamps(self):
        synthetic = Mock()
        self.make(report=synthetic)
        self.assertIn("Verifying saved backup", str(synthetic.call_args))
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        blob = self.out.read_bytes()
        for term in ("David", "rehearsal", "cameras", "Microphone", self.password, str(self.root)):
            self.assertNotIn(term.encode(), blob)
        first = self.store.history(self.key)
        verified = self.unlocked()
        stream = verified.stream
        self.assertEqual(os.fstat(stream.fileno()).st_nlink, 0)
        stream.seek(0)
        self.assertNotIn(str(self.root).encode(), stream.read())
        self.assertEqual(verified.index.tracks, 3)
        self.assertEqual(verified.index.manifest["revisions"], 2)
        old_ids = {link["take"] for link in self.doc["links"]}
        original = [projects.resolve_link(link).read_bytes() for link in self.doc["links"]]
        self.audio.rename(self.root / "disconnected")
        receiver = paths.private(self.root / "received")
        rules = policy.parse(
            '{"version":1,"profile":"managed","allow":["files","project_backup"],"recording_days":1}'
        )
        with patch.object(paths, "RECORDINGS", receiver), patch.object(policy, "current", rules):
            library = projects.Store(self.root / "new-db")
            old = library.new("Existing project")
            key = backup.restore(library, verified, 90, self.stop)
            self.assertNotEqual(key, self.key)
            self.assertEqual(library.active(), old)
            self.assertFalse(library.pending())
            self.assertEqual(len(library.jobs(key)), 2)
            library = projects.Store(library.root)
            after = library.history(key)
            self.assertEqual(
                [(r["created"], r["reason"]) for r in first], [(r["created"], r["reason"]) for r in after]
            )
            self.assertEqual(len(library.read(key, after[1]["id"])["links"]), 2)
            restored = library.read(key)
            for name in ("text", "memo", "notes", "evidence"):
                self.assertEqual(restored[name], self.doc[name])
            self.assertEqual([v["id"] for v in restored["links"]], [v["id"] for v in self.doc["links"]])
            for i, link in enumerate(restored["links"]):
                p = projects.resolve_link(link)
                self.assertTrue(p.is_relative_to(receiver))
                self.assertEqual(p.read_bytes(), original[i])
                self.assertEqual(p.stat().st_mode & 0o777, 0o600)
                self.assertEqual(p.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(archive.bookmarks(p.parent), [0.25, 1.75])
                self.assertEqual(archive.metadata(p.parent)["days"], 1)
                self.assertNotIn(link["take"], old_ids)
            proof = next(e for e in restored["evidence"] if e["category"] == "Action items")
            link, _, _ = evidence.clip(proof["uid"], restored["links"])
            self.assertEqual(projects.resolve_link(link).read_bytes(), original[2])
            self.assertNotEqual(original[0], original[2])
            self.assertEqual([row["id"] for row in library.list("研究")], [key])
            again = backup.restore(library, verified, 0, self.stop)
            self.assertNotEqual(again, key)
            self.assertEqual(len(list(receiver.iterdir())), 4)
            self.assertNotEqual(library.read(again)["links"][0]["path"], restored["links"][0]["path"])
            self.assertEqual(library.read(key), restored)
            backup.create(library, key, self.root / "twice.codi", self.password, self.stop)
            self.assertEqual(library.recover(), set())
            self.assertEqual(len(list(receiver.iterdir())), 4)

    def test_names_travel_with_recording_and_rebind_to_new_take(self):
        folder = projects.resolve_link(self.doc["links"][0]).parent
        marks, warn = bookmark_names.read(folder)
        self.assertFalse(warn)
        bookmark_names.rename(folder, marks[1], "Neural networks · 研究")
        self.make()
        verified = self.unlocked()
        self.assertNotIn("Neural networks".encode(), self.out.read_bytes())
        key = self.restore(verified)
        restored = projects.resolve_link(self.store.read(key)["links"][0]).parent
        after, warn = bookmark_names.read(restored)
        self.assertFalse(warn)
        self.assertNotEqual(after[1].take, marks[1].take)
        self.assertEqual(after[1].label, "Neural networks · 研究")
        self.assertEqual(after[1].when("Microphone"), 1.75)
        for invalid in ({"0": "A"}, {"3": "Z"}, {"2": "A\nB"}, {"2": True}, [], None):
            data = verified.index.manifest
            data["recordings"][0]["labels"] = invalid
            with self.assertRaises(schema.Invalid):
                schema.manifest(data)

    def test_interrupted_take_and_track_bookmarks_survive_restore(self):
        first = projects.resolve_link(self.doc["links"][0]).parent
        metadata = archive.metadata(first)
        archive.write(first, dict(metadata, end="sleep"))
        marks = [0.125, {"Microphone": 1.2, "Computer": 1.8}, {"Computer": 2.5}]
        paths.write_private(first / "bookmarks.json", json.dumps(marks))
        self.make()
        key = self.restore(self.unlocked())
        copy = projects.resolve_link(self.store.read(key)["links"][0]).parent
        self.assertIn("sleep", audio.recording_report(copy).warning)
        self.assertEqual(archive.bookmarks(copy, "Computer"), [0.125, 1.8, 2.5])
        self.assertEqual(archive.bookmarks(copy, "Microphone"), [0.125, 1.2])

    def test_multiple_quotations_on_one_timestamp_survive_restore(self):
        doc = dict(self.doc, text=self.doc["text"] + " Who can sign? We agreed on green.")
        rows = list(evidence.passages(doc["text"], doc["links"]))
        doc["notes"], doc["evidence"] = evidence.reviewed(
            rows, {evidence.key(r): g for r, g in zip(rows[-3:], evidence.SECTIONS[1:], strict=True)}
        )
        self.store.save(self.key, doc)
        self.make()
        key = backup.restore(self.store, self.unlocked(), 0, self.stop)
        restored = self.store.read(key)
        self.assertEqual(restored["evidence"], doc["evidence"])
        self.assertEqual(restored["notes"], doc["notes"])
        self.assertEqual(len({p["uid"] for p in restored["evidence"]}), 1)

    def test_cancellation_during_audio_and_after_last_history_row(self):
        self.make()
        verified = self.unlocked()
        for marker in ("Restoring audio", "history · 100%"):
            self.stop.clear()

            def cancel(text, marker=marker):
                if marker in text:
                    self.stop.set()

            with self.assertRaises(engine.Cancelled):
                self.restore(verified, report=cancel)
            self.assert_clean()

    def test_disk_full_and_sql_error_roll_back_all_tracks(self):
        self.make()
        verified = self.unlocked()

        def disk_full(*args):
            raise OSError(28, "No space")

        with patch.object(backup, "copy_bytes", disk_full), self.assertRaises(RuntimeError):
            self.restore(verified)
        self.assert_clean()
        with self.store.session() as db:
            db.execute("""CREATE TRIGGER fail_save BEFORE INSERT ON revisions BEGIN
                 SELECT RAISE(ABORT, 'simulated storage failure'); END;""")
        with self.assertRaises(RuntimeError):
            self.restore(verified)
        self.assert_clean()

    def test_disk_preflight_in_each_direction(self):
        with (
            patch.object(sealed.shutil, "disk_usage", return_value=Mock(free=1)),
            self.assertRaisesRegex(ValueError, "Free space"),
        ):
            self.make()
        self.assertFalse(self.out.exists())
        self.make()
        with (
            patch.object(sealed.shutil, "disk_usage", return_value=Mock(free=1)),
            self.assertRaisesRegex(ValueError, "Free space"),
        ):
            self.unlocked()
        verified = self.unlocked()
        with (
            patch.object(sealed.shutil, "disk_usage", return_value=Mock(free=1)),
            self.assertRaisesRegex(ValueError, "Free space"),
        ):
            self.restore(verified)
        self.assert_clean()

    def test_process_death_restores_journal_without_touching_originals(self):
        self.make()
        child = """
import os,signal,threading,sys
from pathlib import Path
from codi_voice import paths,project_backup,projects
root=Path(sys.argv[1])
paths.RECORDINGS=root/"originals"
store=projects.Store(root/"db",reserve=True)
stop=threading.Event()
ready=project_backup.verify(root/"safe.codi",sys.stdin.read(),stop)
def report(value):
    if sys.argv[2] in value:
        os.kill(os.getpid(),signal.SIGKILL)
project_backup.restore(store,ready,7,stop,report)
"""
        for point in ("Restoring audio", "history · 100%"):
            runner = subprocess.run(
                [sys.executable, "-c", child, str(self.root), point],
                input=self.password,
                text=True,
                timeout=14,
                capture_output=True,
            )
            self.assertEqual(runner.returncode, -9, runner.stderr)
            self.assertGreater(len(list(self.audio.iterdir())), 2)
            self.assertEqual(self.store.recover(), set())
            self.assertEqual(self.store.restore_issues, 0)
            self.assert_clean()

    def test_unfamiliar_files_and_changed_take_id_survive_recovery(self):
        folder, info = backup.reserve(self.store, secrets.token_hex(16), 30)
        extra = folder / "unrelated.txt"
        extra.write_text("leave this alone")
        self.store.recover()
        self.assertEqual(self.store.restore_issues, 1)
        self.assertEqual(extra.read_text(), "leave this alone")
        extra.unlink()
        archive.write(folder, {**info, "id": secrets.token_hex(16)})
        self.store.recover()
        self.assertEqual(self.store.restore_issues, 1)
        self.assertTrue(folder.exists())
        archive.write(folder, info)
        self.store.recover()
        self.assert_clean()

    def test_wrong_passphrase_truncation_trailing_bytes_and_modified_content_rejected_before_parse(self):
        self.make()
        with patch.object(schema, "inspect", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "verify"):
                backup.verify(self.out, secrets.token_urlsafe(24), self.stop)
            raw = self.out.read_bytes()
            damage = bytearray(raw)
            damage[len(raw) // 3] ^= 1
            for bad in (raw[6:], raw[:-1], raw + b"x", damage):
                self.out.write_bytes(bad)
                with self.assertRaises(ValueError):
                    self.unlocked()
        self.assert_clean()

    def test_standard_aesgcm_reads_complete_message_and_passphrase_is_not_a_filename(self):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

        self.password = "🍎 研究 " + self.password
        self.make()
        blob = self.out.read_bytes()
        header = blob[: sealed.HEADER]
        key = Argon2id(
            salt=header[len(sealed.MAGIC) : -12], length=32, iterations=3, lanes=4, memory_cost=65536
        ).derive(self.password.encode())
        plain = AESGCM(key).decrypt(header[-12:], blob[sealed.HEADER :], header)
        self.assertIn(b"Friday", plain)
        self.assertNotIn(str(self.audio).encode(), plain)
        self.out = self.root / "second.codi"
        self.make()
        self.assertNotEqual(header, self.out.read_bytes()[: sealed.HEADER])
        for password in ("short", " " * 24, "x" * 513, "a" * 15 + "\0"):
            with self.assertRaises(ValueError):
                sealed.password(password)

    def test_unauthorized_or_wrong_project_cannot_read_sources(self):
        for profile in (
            '{"profile":"shared","version":1}',
            '{"profile":"managed","version":1,"allow":["files"]}',
        ):
            with patch.object(policy, "current", policy.parse(profile)):
                with self.assertRaises(PermissionError):
                    self.make()
                with self.assertRaises(PermissionError):
                    self.unlocked()
                with self.assertRaises(PermissionError):
                    self.restore(None)
        with self.assertRaises(policy.Invalid):
            policy.parse('{"version":1,"profile":"managed","allow":["project_backup"]}')
        self.assertFalse(self.out.exists())
        self.assert_clean()

    def test_refuses_missing_original_unavailable_project_and_live_jobs(self):
        item = self.store.jobs(self.key)[0]
        self.store.state(item["id"], "running")
        with self.assertRaisesRegex(ValueError, "pause"):
            self.make()
        self.store.state(item["id"], "done")
        source = projects.resolve_link(self.doc["links"][0])
        with source.open("ab") as file:
            file.write(b"changed")
        with self.assertRaisesRegex(ValueError, "missing"):
            self.make()
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.root.glob("*.partial")))

    def test_project_changes_or_cancel_during_save_never_publish(self):
        def edit(_):
            self.store.rename(self.key, "Change during backup")

        with self.assertRaisesRegex(ValueError, "project changed"):
            self.make(report=edit)
        self.assertFalse(self.out.exists())
        with self.assertRaises(engine.Cancelled):
            self.make(report=lambda msg: self.stop.set())
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.root.glob("*.partial")))

    def test_refuses_symlinks_or_existing_destination_even_if_added_during_write(self):
        original = self.root / "keep"
        original.write_bytes(b"original")
        self.out.symlink_to(original)
        with self.assertRaisesRegex(ValueError, "new name"):
            self.make()
        with self.assertRaises(RuntimeError):
            self.unlocked()
        self.out.unlink()

        def race(text):
            if "Verifying" in text and not self.out.exists():
                self.out.write_bytes(b"another file")

        with self.assertRaisesRegex(ValueError, "new name"):
            self.make(report=race)
        self.assertEqual(self.out.read_bytes(), b"another file")
        self.assertEqual(original.read_bytes(), b"original")
        self.assertFalse(list(self.root.glob("*.partial")))

    def test_authenticated_content_still_needs_strict_time_track_and_note_references(self):
        self.make()
        verified = self.unlocked()
        index = verified.index
        stream = verified.stream
        entries = list(index.history(stream, self.stop))
        head = index.manifest
        durations = {(take["id"], label): 4 for take in head["recordings"] for label in take["tracks"]}
        last = entries[-1]
        schema.validate_revision(last, durations, {})
        for field, value in (
            ("path", "/tmp/example.wav"),
            ("offset", True),
            ("source", "../Computer"),
            ("time", "00:53"),
        ):
            bad = json.loads(json.dumps(last))
            bad["document"]["links"][0][field] = value
            with self.assertRaises(schema.Invalid):
                schema.validate_revision(bad, durations, {})
        proof = last["document"]["evidence"][0]
        proof["uid"] = last["document"]["links"][2]["id"]
        with self.assertRaises(schema.Invalid):
            schema.validate_revision(last, durations, {})
        for invalid in (
            {"revisions": False},
            {"created": float("inf")},
            {"title": "\0"},
            {"folder": "../outside"},
        ):
            with self.assertRaises(schema.Invalid):
                schema.manifest({**head, **invalid})
        with self.assertRaises(schema.Invalid):
            schema.manifest({**head, "recordings": head["recordings"] * 2})
        stream.seek(index.audio_start)
        stream.write(b"RIFF\0\0\0\0")
        stream.flush()
        with self.assertRaises(ValueError):
            schema.inspect(stream, self.stop)
        with self.assertRaises(ValueError):
            self.restore(verified)
        self.assert_clean()

    def test_text_only_project_and_no_work_queued(self):
        self.key = self.store.new("Study group")
        self.store.save(self.key, {**projects.blank(), "text": "Share the results.", "memo": "Monday"})
        self.make()
        verified = self.unlocked()
        self.assertFalse(verified.index.audio_size)
        key = self.restore(verified)
        self.assertEqual(self.store.read(key), self.store.read(self.key))
        self.assertEqual(self.store.jobs(key), [])
        self.assertFalse(self.store.pending())
