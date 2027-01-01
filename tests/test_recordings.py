"""Verify local audio retention without accessing any audio device."""

from __future__ import annotations

import io
import os
import tempfile
import threading
import unittest
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, engine, paths


@contextmanager
def source(data):
    """One PCM block, then EOF, like a disconnected recording device."""
    reader, writer = os.pipe()
    with os.fdopen(writer, "wb") as out:
        out.write(data)
    with os.fdopen(reader, "rb") as inp:
        proc = Mock(stdout=inp)
        proc.poll.return_value = 0
        yield proc


class Retention(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(paths, "RECORDINGS", self.tmp / "recordings"))
        stack.enter_context(patch.object(audio, "level", return_value=0.08))
        self.data = b"\x00\x04" * 1024

    def test_all_modes_take_new_private_files_even_in_the_same_second(self):
        roots = []
        for mode in ("Meeting", "Chats", "Screen", "Talk", "Dictate", "Dictate"):
            directory = audio.new_recording(mode)
            roots.append(directory)
            finish = threading.Event()
            with source(self.data) as proc, patch.object(audio.sp, "Popen", return_value=proc):

                def meter(*_, signal=finish):
                    signal.set()

                with patch.object(audio, "time") as clock:
                    clock.monotonic.side_effect = [0, 0.3]
                    result = audio.capture(
                        directory,
                        {audio.MIC: "unused"},
                        finish,
                        threading.Event(),
                        meter,
                        meeting=mode == "Meeting",
                    )
            self.assertEqual(audio.recording_tracks(directory), result)
            self.assertIn(mode, directory.name)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual(result[audio.MIC].stat().st_mode & 0o777, 0o600)
            with wave.open(str(result[audio.MIC])) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), self.data)
        self.assertEqual(len(set(roots)), 6)
        self.assertEqual(paths.RECORDINGS.stat().st_mode & 0o777, 0o700)

    def test_stop_finalizes_the_audio_before_raising(self):
        directory = audio.new_recording("Chats")
        stop = threading.Event()
        with (
            source(self.data) as p,
            patch.object(audio.sp, "Popen", return_value=p),
            patch.object(audio, "time") as clock,
            self.assertRaises(engine.Cancelled),
        ):
            clock.monotonic.side_effect = [0, 0.25]
            audio.capture(directory, {audio.MIC: "test"}, threading.Event(), stop, lambda *_: stop.set())
        path = audio.recording_tracks(directory)[audio.MIC]
        with wave.open(str(path)) as f:
            self.assertEqual(f.readframes(f.getnframes()), self.data)

    def test_live_header_is_playable_before_disconnect(self):
        directory = audio.new_recording("Meeting")
        checkpoints = []

        def sync(_fd):
            checkpoints.append((directory / "Microphone.wav").read_bytes())

        with (
            source(self.data) as p,
            patch.object(audio.sp, "Popen", return_value=p),
            patch.object(audio, "time") as clock,
            patch.object(audio.os, "fdatasync", side_effect=sync),
            self.assertRaisesRegex(RuntimeError, "unavailable"),
        ):
            clock.monotonic.side_effect = [0, 0.25, 2.2]
            audio.capture(
                directory, {audio.MIC: "test"}, threading.Event(), threading.Event(), Mock(), meeting=True
            )
        self.assertEqual(len(checkpoints), 1)
        with wave.open(io.BytesIO(checkpoints[0])) as wav:
            self.assertEqual(wav.readframes(wav.getnframes()), self.data)

    def test_silent_microphone_is_visible_when_computer_is_loud(self):
        folder = audio.new_recording("Meeting")
        finish = threading.Event()
        samples = []

        def meter(_, values):
            samples.append(values)
            finish.set()

        with (
            source(bytes(len(self.data))) as mic,
            source(self.data) as playback,
            patch.object(audio.sp, "Popen", side_effect=[mic, playback]),
            patch.object(audio, "time") as clock,
            patch.object(audio, "level", side_effect=lambda block: 0.2 if any(block) else 0.0),
        ):
            clock.monotonic.side_effect = [0, 0.25]
            audio.capture(
                folder,
                {audio.MIC: "silent", audio.PLAYBACK: "loud"},
                finish,
                threading.Event(),
                meter,
                meeting=True,
            )
        self.assertEqual(samples, [{audio.MIC: 0.0, audio.PLAYBACK: 1.0}])

    def test_losing_one_source_keeps_other_track(self):
        folder = audio.new_recording("Meeting")
        finish = threading.Event()
        warnings = []
        with (
            source(self.data) as mic,
            source(b"") as playback,
            patch.object(audio.sp, "Popen", side_effect=[mic, playback]),
            patch.object(audio, "time") as clock,
        ):
            clock.monotonic.side_effect = [0, 0.25]
            tracks = audio.capture(
                folder,
                {audio.MIC: "test", audio.PLAYBACK: "missing"},
                finish,
                threading.Event(),
                lambda *_: finish.set(),
                meeting=True,
                notify=warnings.append,
            )
        self.assertIn(audio.PLAYBACK, warnings[0])
        self.assertEqual(set(tracks), {audio.MIC})
        self.assertEqual(audio.recording_tracks(folder), tracks)

    def test_replaced_path_cannot_overwrite_or_reopen_an_unrelated_file(self):
        with self.assertRaises(ValueError):
            audio.new_recording("../../outside")
        folder = audio.new_recording("Meeting")
        unrelated = self.tmp / "outside.wav"
        unrelated.write_bytes(b"private" * 20)
        (folder / "Microphone.wav").symlink_to(unrelated)
        self.assertEqual(audio.recording_tracks(folder), {})
        with patch.object(audio.sp, "Popen") as run, self.assertRaises(FileExistsError):
            audio.capture(folder, {audio.MIC: "test"}, threading.Event(), threading.Event(), Mock())
        run.assert_not_called()
        self.assertEqual(unrelated.read_bytes(), b"private" * 20)

    def test_three_hour_session_not_stopped_by_old_limit(self):
        folder = audio.new_recording("Meeting")
        done = threading.Event()
        with (
            source(self.data) as p,
            patch.object(audio.sp, "Popen", return_value=p),
            patch.object(audio, "time") as clock,
        ):
            clock.monotonic.side_effect = [0, 3 * 3600 + 4]
            tracks = audio.capture(
                folder, {audio.MIC: "test"}, done, threading.Event(), lambda *_: done.set(), meeting=True
            )
        self.assertGreater(tracks[audio.MIC].stat().st_size, 44)

    def test_disk_limit_stops_before_filling_storage(self):
        folder = audio.new_recording("Meeting")
        with (
            patch.object(audio.shutil, "disk_usage", return_value=Mock(free=16 * 1024**2)),
            patch.object(audio.sp, "Popen") as run,
            self.assertRaisesRegex(RuntimeError, "disk space"),
        ):
            audio.capture(
                folder, {audio.MIC: "test"}, threading.Event(), threading.Event(), Mock(), meeting=True
            )
        run.assert_not_called()
