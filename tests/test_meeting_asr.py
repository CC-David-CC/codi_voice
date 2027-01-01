"""Speech model selection, fallback, timing and end-to-end routing without model weights."""

import hashlib
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, engine, paths, speakers
from codi_voice import meeting_asr as asr
from tools import prepare_parakeet


class Recognition(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = self.folder = Path(temp.name)
        self.wav = folder / "source.wav"
        self.stop = threading.Event()
        self.reports = []
        cache = patch.object(paths, "CACHE", folder)
        cache.start()
        self.addCleanup(cache.stop)
        with wave.open(str(self.wav), "wb") as wav:
            wav.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
            wav.writeframes(b"\x00\x10" * (audio.RATE * 3))
        self.words = [(0, 0.45, "Welcome"), (0.58, 0.93, "today."), (1.23, 2.34, "Ready?")]

    def transcribe(self, cpu=False, **kw):
        return audio.recognize(
            {audio.MIC: self.wav},
            self.stop,
            lambda _: None,
            meeting=True,
            cpu=cpu,
            meeting_engine="auto",
            report=self.reports.append,
            **kw,
        )

    def test_speaker_boundaries_and_overlaps(self):
        spans = [(20.0, 20.5, 7), (20.5, 21.4, 3), (20.7, 21.2, 7)]
        lines = list(asr.lines(self.words, spans, 20, audio.MIC, labeled=True))
        self.assertEqual(
            [(line.who, line.text) for line in lines],
            [(7, "Welcome"), (speakers.OVERLAP, "today."), (speakers.UNLABELED, "Ready?")],
        )
        self.assertEqual(lines[0].at, 20.0)

        gaps = list(asr.missing(self.words, spans + [(24, 27, 1)], 20, 8, "Recording"))
        self.assertEqual(gaps, [speakers.Line(24, "Recording", speakers.GAP, "")])
        from codi_voice import evidence

        marker = speakers.render(gaps)
        self.assertEqual(list(evidence.entries(marker, [])), [])
        self.assertEqual(speakers.HEADER.match(marker)["label"], "Check audio")
        self.assertIn("unclear", asr.report(lines, {"Parakeet CPU"}, 0))
        self.assertIn("Fewer voices", asr.report(lines, {"Parakeet CPU"}, 7))
        both = [speakers.Line(0, audio.MIC, 1, "Hi"), speakers.Line(0, audio.PLAYBACK, 1, "Hi")]
        self.assertIn("Fewer voices", asr.report(both, {"Whisper"}, 2, counted_source=audio.MIC))
        self.assertEqual(
            list(asr.lines(self.words, [], 0, audio.MIC, labeled=False))[0].text, "Welcome today."
        )

    def test_offsets_must_be_ordered_and_preserve_text(self):
        data = {
            "text": "Hi there!",
            "words": [
                {"word": "Hi", "start": 0, "end": 0.35},
                {"word": "there!", "start": 0.37, "end": 0.64},
            ],
        }
        self.assertEqual(asr.decode(data, 1)[1], (0.37, 0.64, "there!"))
        for change in (
            {"text": "Unknown."},
            {"words": []},
            {"words": data["words"][::-1]},
            {"words": [{"start": 0, "end": float("nan"), "word": "Hi there!"}]},
            {"words": [{"start": 32, "end": 33, "word": "Hi there!"}]},
        ):
            with self.assertRaises(ValueError):
                asr.decode({**data, **change}, 1)

    def test_acceleration_failure_recovers_once_on_cpu(self):
        with (
            patch.object(asr, "available", return_value=True),
            patch.object(asr, "attempt", side_effect=[RuntimeError(), self.words]) as run,
            patch.object(audio, "transcribe") as whisper,
        ):
            text = self.transcribe(label_speakers=True, speaker_count=1)
            self.assertEqual([c.args[-1] for c in run.call_args_list], ["vulkan", "cpu"])
            self.assertEqual(text.count("Welcome"), 1)
            self.assertIn("[00:01 · Speaker 1 · Microphone] Ready?", text)
            self.assertIn("Parakeet CPU", self.reports[0])
            whisper.assert_not_called()

    def test_cpu_only_and_disabled_labels(self):
        with (
            patch.object(asr, "available", return_value=True),
            patch.object(asr, "attempt", return_value=self.words) as run,
        ):
            self.assertIn("[00:01 · Microphone]", self.transcribe(cpu=True))
            self.assertEqual([c.args[-1] for c in run.call_args_list], ["cpu"])

    def test_both_attempts_failed_and_fell_back_to_whisper(self):
        with (
            patch.object(asr, "available", return_value=True),
            patch.object(asr, "attempt", side_effect=[TimeoutError(), ValueError()]),
            patch.object(audio, "transcribe", return_value="Still here.") as whisper,
        ):
            self.assertIn("Still here.", self.transcribe())
            self.assertIn("Whisper Small", self.reports[0])
            self.assertFalse(whisper.call_args.kwargs["quick"])
            whisper.assert_called_once()

    def test_speaker_and_whisper_hangs_are_bounded(self):
        worker = Mock(returncode=-15)
        worker.poll.return_value = None
        with (
            patch.object(audio.diarize, "_deadline", return_value=-1),
            patch.object(engine.sp, "Popen", return_value=worker),
            patch.object(engine.time, "monotonic", side_effect=[0, 0, 301]),
        ):
            self.assertIsNone(audio.diarize._nemotron(self.wav, self.stop, "cpu"))
            with self.assertRaises(TimeoutError):
                engine.transcribe(self.wav, self.stop, cpu=True)
        self.assertEqual(worker.terminate.call_count, 2)

    def test_whisper_misses_signaled_speech(self):
        with (
            patch.object(asr, "available", return_value=False),
            patch.object(audio.diarize, "detect", return_value=[(0, 2, 0)]),
            patch.object(audio, "transcribe", return_value=[]),
        ):
            self.assertEqual(self.transcribe(label_speakers=True), "[00:00 · Check audio · Microphone]")

    def test_cancellation_never_enables_fallback(self):
        with (
            patch.object(asr, "available", return_value=True),
            patch.object(asr, "attempt", side_effect=engine.Cancelled()) as run,
            patch.object(audio, "transcribe") as backup,
        ):
            with self.assertRaises(engine.Cancelled):
                self.transcribe()
            run.assert_called_once()
            backup.assert_not_called()

    def test_empty_pass_retries_short_windows_preserving_timeline(self):
        with wave.open(str(self.wav), "wb") as dest:
            dest.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
            dest.writeframes(b"\x00\x10" * (audio.RATE * 65))
        with (
            patch.object(asr, "available", return_value=True),
            patch.object(asr, "attempt", side_effect=[[], [], self.words, []]) as run,
            patch.object(audio.diarize, "detect", return_value=[(5, 8, 0), (24, 26, 0), (52, 55, 1)]),
        ):
            text = self.transcribe(label_speakers=True)
            self.assertEqual([c.args[1] for c in run.call_args_list], [65, 24, 24, 17])
            self.assertIn("00:24 · Speaker 1", text)
            self.assertEqual(text.count("Welcome"), 1)
            self.assertEqual(text.count("Check audio"), 2)
            self.assertIn("2 possible speech gaps", self.reports[0])

    def test_only_meetings_use_the_optional_model(self):
        with (
            patch.object(asr, "available") as ready,
            patch.object(audio, "transcribe", return_value="Yes."),
        ):
            self.assertEqual(
                audio.recognize({audio.MIC: self.wav}, self.stop, Mock(), meeting_engine="auto"), "Yes."
            )
            ready.assert_not_called()

    def test_private_atomic_import_and_change_detection(self):
        expected = hashlib.sha256(self.wav.read_bytes()).hexdigest()
        dest = self.folder / "model"
        with (
            patch.object(paths, "PARAKEET", dest),
            patch.object(paths, "PARAKEET_DIGEST", expected),
            patch.object(paths, "NEMO", Path("/usr/bin/true")),
        ):
            self.assertFalse(asr.available())
            prepare_parakeet.install(self.wav, dest, expected)
            self.assertTrue(asr.available())
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            previous = dest.read_bytes()
            self.wav.write_bytes(b"unexpected")
            with self.assertRaises(ValueError):
                prepare_parakeet.install(self.wav, dest, expected)
            self.assertEqual(dest.read_bytes(), previous)
            dest.write_bytes(b"changed")
            self.assertFalse(asr.available())
