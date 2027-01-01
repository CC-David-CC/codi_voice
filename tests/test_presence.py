"""An interrupted meeting must not silently grow a second, post-sleep half."""

import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import archive, audio, engine, paths, presence
from tests.test_recordings import source


class Presence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", self.root / "sessions"))
        self.state = self.enterContext(patch.object(presence, "current", presence.Session()))
        self.mic = "org.xfce.ScreenSaver"
        self.data = b"\x00\x04" * 1024

    def test_locks_invalidate_short_turns_and_playback_even_after_unlock(self):
        meeting = presence.Guard(meeting=True)
        voice = presence.Guard()
        player = presence.Playback(threading.Event())
        self.assertTrue(self.state.update(self.mic, True))
        self.assertFalse(self.state.update(self.mic, True))
        no_start = presence.Guard(meeting=True)
        self.assertTrue(presence.away())
        self.assertTrue(player.wait(0))
        self.state.update(self.mic, False)
        self.assertFalse(presence.away())
        self.assertTrue(voice.expired())
        self.assertFalse(meeting.expired())
        self.assertTrue(no_start.expired())
        self.assertTrue(player.is_set())
        self.assertFalse(presence.Guard().expired())

    def test_nested_sleep_and_lock_do_not_rearm_each_other(self):
        for reason in presence.POWER:
            before = presence.Guard(meeting=True)
            self.state.update(reason, True)
            self.state.update(self.mic, True)
            self.state.update(reason, False)
            self.assertTrue(presence.away())
            self.state.update(self.mic, False)
            self.assertFalse(presence.away())
            self.assertTrue(before.expired())

    def test_sleep_without_warning_invalidates_current_request_only(self):
        guard = presence.Guard(meeting=True)
        self.state.update(presence.POWER[0], False)
        self.assertTrue(guard.expired())
        self.assertFalse(presence.Guard(meeting=True).expired())

    def test_denied_mic_and_speaker_do_not_start_subprocesses(self):
        self.state.update(self.mic, True)
        with patch.object(audio.sp, "Popen") as popen:
            with self.assertRaises(RuntimeError):
                audio.capture(
                    self.root, {audio.MIC: "sample"}, threading.Event(), threading.Event(), Mock()
                )
            with self.assertRaises(engine.Cancelled):
                engine.Speaker().speak("test", threading.Event())
            with self.assertRaises(engine.Cancelled):
                audio.play(self.root / "missing", 0, threading.Event(), Mock())
            popen.assert_not_called()

    def test_audio_checkpoint_survives_sleep_even_if_dbus_was_not_available(self):
        folder = audio.new_recording("Meeting")
        notices = []
        clock = [9.9]

        def meter(*_):
            clock[0] += 3

        with (
            source(self.data) as proc,
            patch.object(audio.sp, "Popen", return_value=proc),
            patch.object(audio, "time") as timers,
            patch.object(presence, "sleep_time", side_effect=lambda: clock[0]),
        ):
            timers.monotonic.side_effect = [0, 0.3]
            tracks = audio.capture(
                folder,
                {audio.MIC: "unused"},
                threading.Event(),
                threading.Event(),
                meter,
                meeting=True,
                notify=notices.append,
            )
        self.assertIn("sleep", notices[-1])
        self.assertIn("sleep", audio.recording_report(folder).warning)
        self.assertEqual(archive.metadata(folder)["status"], "complete")
        with wave.open(str(tracks[audio.MIC])) as stream:
            self.assertEqual(stream.readframes(stream.getnframes()), self.data)

    def test_audio_from_the_first_read_after_wake_is_discarded(self):
        folder = audio.new_recording("Meeting")
        frames = b"\x01\x23" * 100
        original = audio.os.read
        with source(frames) as proc:

            def during_resume(fd, n):
                data = original(fd, n)
                if fd == proc.stdout.fileno():
                    self.state.invalidate(True)
                return data

            with (
                patch.object(audio.sp, "Popen", return_value=proc),
                patch.object(audio.os, "read", side_effect=during_resume),
            ):
                tracks = audio.capture(
                    folder,
                    {audio.MIC: "unused"},
                    threading.Event(),
                    threading.Event(),
                    Mock(),
                    meeting=True,
                )
        with wave.open(str(tracks[audio.MIC])) as stream:
            self.assertEqual(stream.getnframes(), 0)
        self.assertEqual(archive.metadata(folder)["end"], "sleep")
