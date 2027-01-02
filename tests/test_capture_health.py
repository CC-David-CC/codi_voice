"""Exercise device faults, pause and interrupted-file recovery without real sound devices."""

import json
import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from codi_voice import archive, audio, bookmark_names, diarize, paths
from codi_voice.capture_state import RESERVE, Controls, Health


class Diarization(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.wav = self.root / "private meeting.wav"
        self.wav.touch()
        self.enterContext(patch.object(paths, "NEMOTRON", self.wav))
        self.enterContext(patch.object(paths, "NEMO", self.wav))
        self.stop = threading.Event()

    def test_defaults_and_retry(self):
        turns = [(0, 1, 0), (1, 2, 1)]
        with patch.object(diarize, "_nemotron", side_effect=[None, turns]) as run:
            self.assertEqual(diarize.detect(self.wav, self.stop, None), turns)
            self.assertEqual([x.args[-1] for x in run.call_args_list], ["vulkan", "cpu"])
        with patch.object(diarize, "_nemotron", return_value=turns) as run:
            self.assertEqual(diarize.detect(self.wav, self.stop, None, cpu=True), turns)
            self.assertEqual(run.call_args.args[-1], "cpu")

    def test_more_voices_wrong_count_and_explicit_fallback(self):
        with (
            patch.object(diarize, "_nemotron", return_value=[(0, 1, 0)]) as run,
            patch.object(diarize, "_cluster", return_value=[]) as old,
        ):
            for count, enabled in ((9, True), (0, False), (7, True)):
                self.assertEqual(diarize.detect(self.wav, self.stop, None, count, nemotron=enabled), [])
                self.assertEqual(old.call_args.args[-1], count)
            self.assertEqual(run.call_count, 1)

    def test_untrusted_output_and_no_private_argument(self):
        proc = Mock(returncode=0)
        proc.poll.return_value = 0
        with patch.object(diarize.subprocess, "Popen", return_value=proc) as start:
            for data in (
                b"not JSON",
                b'{"segments":[{"start":0,"end":1,"speaker":99}]}',
                b'{"segments": [null]}',
            ):
                proc.communicate.return_value = (data, None)
                self.assertIsNone(diarize._nemotron(self.wav, self.stop, "cpu"))
            self.assertIn("/proc/self/fd/0", start.call_args.args[0])
            self.assertIn("v3-offline", start.call_args.args[0])
            self.assertEqual(start.call_args.kwargs["stdin"].name, str(self.wav))


class RecordingHealth(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", self.root / "recordings"))
        self.folder = audio.new_recording("Meeting")
        self.state = Controls()
        self.loud = b"\xff\x7f" * 1024

    def test_health_warns_only_on_affected_channel(self):
        h = Health()
        h.sample(0.9, 0.98, self.loud)
        self.assertEqual(h.describe(1.0), "clipping")
        h.sample(3.0, 0.0, b"\0" * 2048)
        self.assertEqual(h.describe(3.0), "")
        h.sample(9, 0, b"\0" * 2048)
        self.assertEqual(h.describe(9), "silent")
        self.assertEqual(h.describe(15), "stalled")
        self.state.prepare(self.folder, ["a", "b"])
        self.state.update(0, {"a", "b"}, [16000, 16000], 1000, RESERVE + 32000 * 60, audio.RATE)
        self.assertEqual(self.state.remaining, 30)
        self.assertEqual(self.state.bookmark(), 1.0)
        self.assertEqual(json.loads((self.folder / "bookmarks.json").read_text()), [1.0])

    def test_bookmarks_keep_device_time_and_skip_disconnected_sources(self):
        self.state.prepare(self.folder, [audio.MIC, audio.PLAYBACK])
        self.state.update(
            1, {audio.MIC, audio.PLAYBACK}, [16000, 32000], 100, RESERVE + 64000 * 40, audio.RATE
        )
        self.assertIn("differ", self.state.warning)
        self.assertEqual(self.state.bookmark(), 2)
        self.state.update(3, {audio.MIC}, [48000, 32000], 100, RESERVE + 64000 * 40, audio.RATE)
        self.assertEqual(self.state.bookmark(), 3)
        self.assertEqual(archive.cues(self.folder, audio.MIC), [(1, 1.0), (2, 3.0)])
        self.assertEqual(archive.cues(self.folder, audio.PLAYBACK), [(1, 2.0)])
        self.assertEqual(archive.bookmarks(self.folder), [2.0, 3.0])
        self.assertIn("Computer stopped", self.state.warning)

    def test_legacy_and_invalid_bookmarks_do_not_retarget_valid_ones(self):
        data = [1.25, {"Microphone": -1}, {"Computer": True}, {}, 5, {"Microphone": 3.5}, {"Desktop": 9}]
        (self.folder / "bookmarks.json").write_text(json.dumps(data))
        self.assertEqual(archive.cues(self.folder, audio.MIC), [(1, 1.25), (5, 5), (6, 3.5)])
        self.assertEqual(archive.cues(self.folder, audio.PLAYBACK), [(1, 1.25), (5, 5)])

    def test_optional_names_survive_new_marks_and_never_move_to_another_time(self):
        self.state.prepare(self.folder, [audio.MIC])
        self.state.positions = {audio.MIC: 24.6}
        self.state.bookmark()
        [one], failed = bookmark_names.read(self.folder)
        self.assertFalse(failed)
        bookmark_names.rename(self.folder, one, "  Neural networks  ")
        with self.assertRaises(ValueError):
            bookmark_names.rename(self.folder, one, "Stale selection")
        self.state.positions = {audio.MIC: 27.1}
        self.state.bookmark()
        [first, second], failed = bookmark_names.read(self.folder)
        self.assertEqual(first.label, "Neural networks")
        self.assertEqual(second.label, "")
        self.assertEqual(first.when(), 24.6)
        self.assertFalse(failed)
        bookmark_names.rename(self.folder, second, "Precise weights")
        for wrong in ("bad\ninput", "x" * 101):
            with self.assertRaises(ValueError):
                bookmark_names.rename(self.folder, first, wrong)
        paths.write_private(self.folder / "bookmarks.json", "[1.5,27.1]")
        marks, failed = bookmark_names.read(self.folder)
        self.assertTrue(failed)
        self.assertEqual([m.label for m in marks], ["", ""])
        self.assertEqual(archive.bookmarks(self.folder), [1.5, 27.1])
        with self.assertRaises(ValueError):
            bookmark_names.rename(self.folder, first, "No")
        with self.assertRaises(ValueError):
            archive.checked_files(self.folder)

    def test_stall_on_one_track_does_not_stop_the_other(self):
        fake = MagicMock()
        fake.__enter__.return_value = fake

        def key(name, i):
            return (SimpleNamespace(data=name, fd=i), 1)

        mic, other = key(audio.MIC, 32), key(audio.PLAYBACK, 33)
        fake.select.side_effect = [[mic, other], [other], [other], [other]]
        finish = threading.Event()
        snapshots = []
        warnings = []

        def meter(_, values):
            snapshots.append(values)
            if len(snapshots) == 4:
                finish.set()

        with (
            patch.object(audio.sp, "Popen", side_effect=[Mock(), Mock()]),
            patch.object(audio.selectors, "DefaultSelector", return_value=fake),
            patch.object(audio.os, "read", return_value=self.loud),
            patch.object(audio, "time") as clock,
        ):
            clock.monotonic.side_effect = [0, 0.25, 2.1, 4.2, 5.5]
            audio.capture(
                self.folder,
                {audio.MIC: "mic", audio.PLAYBACK: "pc"},
                finish,
                threading.Event(),
                meter,
                meeting=True,
                controls=self.state,
                notify=warnings.append,
            )
        self.assertIn("Microphone stalled", warnings[0])
        report = audio.recording_report(self.folder)
        self.assertIn("Microphone stalled at", report.warning)
        self.assertEqual(set(report.tracks), {audio.MIC, audio.PLAYBACK})
        self.assertNotIn("pc", json.dumps(report.metadata, sort_keys=True))
        self.assertEqual(set(snapshots[-1]), {audio.PLAYBACK})
        self.assertEqual(set(audio.recording_tracks(self.folder)), {audio.MIC, audio.PLAYBACK})

    def test_paused_samples_never_reach_disk(self):
        fake = MagicMock()
        fake.__enter__.return_value = fake
        frame = (SimpleNamespace(data=audio.MIC, fd=31), 1)
        fake.select.return_value = [frame]
        calls = []
        finish = threading.Event()

        def meter(t, values):
            calls.append(self.state.position)
            if len(calls) == 1:
                self.state.paused.set()
            elif len(calls) == 2:
                self.state.paused.clear()
            else:
                finish.set()

        with (
            patch.object(audio.sp, "Popen", return_value=Mock()),
            patch.object(audio.selectors, "DefaultSelector", return_value=fake),
            patch.object(audio.os, "read", side_effect=[self.loud, b"AB" * 300, self.loud]),
            patch.object(audio, "time") as clock,
        ):
            clock.monotonic.side_effect = [0, 0.25, 0.5, 0.75]
            audio.capture(
                self.folder,
                {audio.MIC: "mic"},
                finish,
                threading.Event(),
                meter,
                meeting=True,
                controls=self.state,
            )
        self.assertEqual(calls[0], calls[1])
        with wave.open(str(self.folder / "Microphone.wav")) as f:
            self.assertEqual(f.readframes(f.getnframes()), self.loud * 2)

    def test_repair_only_our_partial_wav(self):
        wav = self.folder / "Microphone.wav"
        with wave.open(str(wav), "wb") as f:
            f.setparams((1, 2, audio.RATE, 0, "NONE", ""))
            f.writeframes(self.loud)
        with wav.open("ab") as out:
            out.write(self.loud)
        self.assertFalse(archive.recover(self.folder))
        with archive.capturing(self.folder):
            self.assertFalse(archive.recover(self.folder))
        (self.folder / ".capturing").touch()
        self.assertTrue(archive.recover(self.folder))
        self.assertEqual(archive.metadata(self.folder)["status"], "recovered")
        self.assertFalse(archive.recover(self.folder))
        with wave.open(str(wav)) as f:
            self.assertEqual(f.readframes(f.getnframes()), self.loud * 2)
        linked = self.root / "linked.wav"
        os.link(wav, linked)
        self.assertFalse(archive.repair_wav(wav))

    def test_existing_files_never_expire_by_default(self):
        self.assertFalse(archive.expired({}, 10**10))
        self.assertFalse(archive.expired(archive.metadata(self.folder), 10**10))
        info = {"days": 7, "finished": 10}
        self.assertTrue(archive.expired(info, 10 + 86400 * 7))
        self.assertFalse(archive.expired(info, 9 + 86400 * 7))

    def test_selected_devices_cannot_silently_switch(self):
        with patch.object(
            audio, "device_choices", side_effect=[{"input": "USB"}, {"sink": "Bluetooth"}, {}]
        ):
            self.assertEqual(
                audio.inputs(True, "input", "sink"), {audio.MIC: "input", audio.PLAYBACK: "sink.monitor"}
            )
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                audio.inputs(False, "missing")
