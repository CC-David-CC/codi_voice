"""Storage faults and interrupted sessions using private, generated files only."""

import errno
import io
import os
import sqlite3
import struct
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import archive, audio, paths, projects, wave_io


def sample():
    with io.BytesIO() as data:
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(b"\x00\x01" * 16000 * 7)
        return data.getvalue()


def sized(data):
    return data[:4] + struct.pack("<I", len(data) - 8) + data[8:]


class Storage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", paths.private(self.root / "takes")))
        self.db = self.root / "library"
        self.stop = threading.Event()
        self.file = self.root / "audio.wav"

    def test_reject_inconsistent_wav_before_inference_or_import(self):
        data = sample()
        for broken in (
            data[:32044],
            sized(data[:32044]),
            sized(data + b"data\x02\0\0\0\0\0"),
            data[:32] + b"\x04\x00" + data[34:],
            data[:34] + b"\x10\x01" + data[36:],
            data[:40] + struct.pack("<I", len(data) - 45) + data[44:],
            sized(data + b"junk"),
            sized(data[:12] + b"JUNK\0\0\0\0" * wave_io.MAX_CHUNKS + data[12:]),
            data[:24] + bytes(8) + data[32:],
            b"",
            b"No wave here.",
        ):
            self.file.write_bytes(broken)
            with self.subTest(length=len(broken)):
                with self.assertRaises(ValueError):
                    projects.import_audio(self.file, 7, self.stop)
                with patch.object(audio.diarize, "detect") as model, self.assertRaises(ValueError):
                    audio.recognize(
                        {"Recording": self.file}, self.stop, Mock(), meeting=True, label_speakers=True
                    )
                model.assert_not_called()
                with patch.object(audio.sp, "Popen") as speaker, self.assertRaises(ValueError):
                    audio.play(self.file, 0, self.stop, Mock())
                speaker.assert_not_called()
        self.assertFalse(list(paths.RECORDINGS.iterdir()))

    def test_valid_pcm_and_ancillary_chunks_preserved(self):
        raw = sample()
        data = sized(raw[:12] + b"JUNK\x01\0\0\0X\0" + raw[12:] + b"LIST\x04\0\0\0INFO")
        self.file.write_bytes(data)
        recording = projects.import_audio(self.file, 0, self.stop)["Recording"]
        self.assertEqual(recording.read_bytes(), data)
        with wave_io.decoded(recording) as pcm:
            self.assertEqual(pcm.getnframes(), 16000 * 7)

    def test_seek_primes_output_without_spending_source_frames(self):
        # Pipe to an inert consumer. No device or user sound server is involved.
        real_popen = audio.sp.Popen
        for rate, channels in ((8000, 1), (16000, 1), (44100, 2), (192000, 2)):
            with self.subTest(rate=rate, channels=channels), tempfile.TemporaryFile() as received:
                frame = 2 * channels
                size = 2 * rate * frame
                pcm = (bytes(range(1, 252)) * (size // 251 + 1))[:size]
                with wave.open(str(self.file), "wb") as out:
                    out.setparams((channels, 2, rate, 0, "NONE", "pcm"))
                    out.writeframes(pcm)
                before = self.file.read_bytes()

                def sink(args, *, stdin, bufsize, stdout, stderr, target=received):
                    self.assertEqual(args[1:3], ["play", "inert"])
                    return real_popen(["cat"], stdin=stdin, bufsize=bufsize, stdout=target, stderr=stderr)

                positions = []
                with (
                    patch.object(audio, "output_name", return_value="inert"),
                    patch.object(audio.sp, "Popen", side_effect=sink),
                ):
                    audio.play(self.file, 1.001, self.stop, positions.append, seconds=0.127)
                received.seek(0)
                first = round(1.001 * rate)
                end = first + round(0.127 * rate)
                self.assertEqual(
                    received.read(), bytes(round(rate * 0.04) * frame) + pcm[first * frame : end * frame]
                )
                self.assertEqual(self.file.read_bytes(), before)
                self.assertEqual(positions[-1], end / rate)
                self.assertEqual(positions, sorted(positions))
                self.assertGreaterEqual(positions[0], first / rate)

    def test_valid_audio_replaced_before_playback(self):
        self.file.write_bytes(sample())
        expected = projects.fingerprint(self.file)
        with wave_io.decoded(self.file, expected=expected) as pcm:
            self.assertEqual(pcm.getnframes(), 16000 * 7)
        other = self.root / "other.wav"
        other.write_bytes(sample())
        other.replace(self.file)
        with patch.object(audio.sp, "Popen") as output, self.assertRaisesRegex(ValueError, "changed"):
            audio.play(self.file, 0, self.stop, Mock(), expected=expected)
        output.assert_not_called()

    def test_links_special_files_and_changes(self):
        os.mkfifo(self.file)
        with self.assertRaises(ValueError):
            projects.import_audio(self.file, 0, self.stop)
        self.file.unlink()
        self.file.write_bytes(sample())
        link = self.root / "link"
        link.symlink_to(self.file)
        with self.assertRaises(ValueError):
            projects.import_audio(link, 0, self.stop)
        with self.assertRaisesRegex(ValueError, "changed"), wave_io.decoded(self.file):
            self.file.write_bytes(b"bad")

    def test_new_clip_has_no_cache_path(self):
        self.file.write_bytes(sample())

        def decode(fd, *args, **kwargs):
            self.assertIsInstance(fd, int)
            self.assertEqual(os.fstat(fd).st_nlink, 0)
            with wave.open(f"/proc/self/fd/{fd}", "rb") as wav:
                self.assertEqual(wav.getnframes(), 16000 * 7)
            return "Test"

        with patch.object(audio, "transcribe", side_effect=decode):
            self.assertEqual(audio.recognize({audio.MIC: self.file}, self.stop, Mock()), "Test")

    def test_two_sessions_cannot_restart_the_same_worker(self):
        store = projects.Store(self.db, reserve=True)
        self.addCleanup(store.release)
        folder = audio.new_recording("Meeting")
        store.attach(store.new(), folder, {}, "running")
        with self.assertRaises(projects.InUse):
            projects.Store(self.db, reserve=True)
        other = projects.Store(self.db)
        with self.assertRaises(projects.InUse):
            other.recover()
        self.assertEqual(store.jobs()[0]["state"], "running")
        store.release()
        self.assertIn(folder.name, other.recover())
        self.assertEqual(other.jobs()[0]["state"], "queued")

    def test_no_overwrite_of_linked_or_broken_database(self):
        self.db.mkdir()
        file = self.db / "projects.sqlite3"
        file.write_bytes(b"Invalid database should remain for recovery." * 10)
        original = file.read_bytes()
        os.link(file, self.root / "unrelated")
        with self.assertRaises(RuntimeError):
            projects.Store(self.db, reserve=True)
        (self.root / "unrelated").unlink()
        with self.assertRaises(sqlite3.DatabaseError):
            projects.Store(self.db, reserve=True)
        self.assertEqual(file.read_bytes(), original)

    def test_failed_sync_keeps_previous_bookmarks(self):
        folder = audio.new_recording("Meeting")
        controls = audio.Controls()
        controls.prepare(folder, [audio.MIC])
        controls.position = 1
        controls.bookmark()
        controls.position = 2
        with (
            patch.object(paths.os, "fsync", side_effect=OSError(errno.ENOSPC, "full")),
            self.assertRaises(OSError),
        ):
            controls.bookmark()
        self.assertEqual((folder / "bookmarks.json").read_text(), "[1]")
        self.assertEqual(controls.bookmarks, [1])
        self.assertEqual({p.name for p in folder.iterdir()}, {"bookmarks.json", "recording.json"})

    def test_failed_flush_keeps_recovery_marker_and_last_whole_sample(self):
        folder = audio.new_recording("Meeting")
        wav = folder / "Microphone.wav"
        data = sample()
        with self.assertRaises(OSError), archive.capturing(folder):
            wav.write_bytes(data + b"A")
            raise OSError(errno.ENOSPC, "full")
        self.assertTrue((folder / ".capturing").exists())
        self.assertTrue(archive.recover(folder))
        self.assertEqual(wav.read_bytes(), data)
        self.assertFalse(archive.recover(folder))

    def test_full_sqlite_transaction_preserves_progress_and_previous_text(self):
        store = projects.Store(self.db)
        key = store.new()
        first = dict(projects.blank(), text="First draft")
        self.assertTrue(store.save(key, first))
        folder = audio.new_recording("Meeting")
        job = store.attach(key, folder, {}, "running")
        checkpoint = projects.Checkpoint(store, job, {})
        self.assertEqual(checkpoint.cached("first", lambda: "voice"), "voice")
        latest = dict(first, memo=os.urandom(128 * 1024).hex())
        connect = sqlite3.connect

        def limited(*args, **kwargs):
            db = connect(*args, **kwargs)
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count = {pages}")
            return db

        with (
            patch.object(sqlite3, "connect", side_effect=limited),
            self.assertRaisesRegex(sqlite3.OperationalError, "full"),
        ):
            store.save(key, latest, job=job)
        self.assertEqual(store.read(key), first)
        self.assertEqual(store.jobs()[0]["state"], "running")
        self.assertEqual(checkpoint.cached("first", lambda: "repeated"), "voice")
        self.assertTrue(store.save(key, latest, job=job))
        self.assertFalse(store.save(key, latest, job=job))
        self.assertEqual(store.read(key), latest)
        self.assertEqual(store.jobs()[0]["state"], "done")

    def test_corrupt_revision_does_not_hide_other_projects_or_older_text(self):
        store = projects.Store(self.db)
        key = store.new("Recording")
        earlier = dict(projects.blank(), text="Keep me")
        store.save(key, earlier)
        store.save(key, dict(earlier, text="Damaged"))
        current, old = store.history(key)
        good = store.new("Second")
        store.save(good, dict(projects.blank(), memo="Other notes"))
        for data in (
            b"not compressed",
            projects.pack({"text": "Everything else missing"}),
            projects.pack(dict(earlier, links=[None])),
            projects.pack(
                dict(
                    earlier,
                    notes="action",
                    evidence=[dict(start=0, end=1, offset=0, category="Action items", uid="unrelated")],
                )
            ),
            projects.pack(dict(earlier, text="Bad\0text")),
            projects.pack(earlier) + b"trailing",
        ):
            with store.session() as db:
                db.execute("UPDATE revisions SET data=? WHERE id=?", (data, current["id"]))
            with self.assertRaises(projects.Unreadable):
                store.read(key)
            self.assertEqual([p["id"] for p in store.list("other notes")], [good])
            self.assertEqual(store.read(key, old["id"]), earlier)
        store.save(key, store.read(key, old["id"]), "Restored revision")
        self.assertEqual(store.read(key), earlier)
        self.assertEqual(len(store.history(key)), 3)
        with self.assertRaises(projects.Unreadable):
            store.read(key, current["id"])

    def test_damaged_companion_does_not_hide_a_usable_track_or_its_warning(self):
        folder = audio.new_recording("Meeting")
        with archive.capturing(folder, (audio.MIC, audio.PLAYBACK)) as info:
            (folder / "Microphone.wav").write_bytes(sample()[:180])
            other = folder / "Computer.wav"
            other.write_bytes(sample())
            info["end"] = "storage"
        report = audio.recording_report(folder)
        self.assertEqual(report.tracks, {audio.PLAYBACK: other})
        self.assertIn("Microphone unreadable", report.warning)
        self.assertIn("Low storage", report.warning)
        store = projects.Store(self.db)
        store.attach(store.new(), folder, {})
        messages = []
        tracks = projects.tracks_for(store.jobs()[0], messages.append)
        self.assertEqual(report.tracks, tracks)
        self.assertEqual(messages, [report.warning])
        self.assertTrue((folder / "Microphone.wav").exists())
