"""Checks for the opt-in meeting engine. No model download or microphone."""

import hashlib
import json
import os
import tarfile
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, engine, health, meeting_asr, paths
from codi_voice import cohere_asr as cohere
from tools import prepare_cohere


def response():
    return {
        "transcription": [
            {
                "text": "Good evening.",
                "words": [
                    {"text": "Good", "offsets": {"from": 190, "to": 430}},
                    {"text": "evening.", "offsets": {"from": 620, "to": 1450}},
                ],
            }
        ]
    }


class OptionalEngine(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clip = self.root / "private lecture.wav"
        self.stop = threading.Event()
        self.notes = []
        self.entries = []
        self.words = cohere.decode(response(), 2)
        self.write(3)

    def write(self, seconds):
        with wave.open(str(self.clip), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "pcm"))
            f.writeframes(b"\x00\x06" * (16000 * seconds))

    def run_app(self, method="cohere", **kw):
        return audio.recognize(
            {audio.MIC: self.clip},
            self.stop,
            self.notes.append,
            meeting=True,
            meeting_engine=method,
            report=self.entries.append,
            **kw,
        )

    def test_units_order_content_and_silence(self):
        self.assertEqual(self.words, [(0.19, 0.43, "Good"), (0.62, 1.45, "evening.")])
        self.assertEqual(cohere.decode({"transcription": []}, 5), [])
        self.assertEqual(cohere.decode({"transcription": [{"text": "", "words": []}]}, 5), [])
        bad = response()["transcription"][0]
        for item in (
            {},
            None,
            dict(bad, text="Unknown"),
            dict(bad, words=list(reversed(bad["words"]))),
            dict(bad, words=[{"text": "Good evening.", "offsets": {"from": True, "to": 171}}]),
        ):
            with self.assertRaises(ValueError):
                cohere.decode({"transcription": [item]}, 2)
        with self.assertRaises(ValueError):
            cohere.decode(response(), 0.5)

    def test_acceleration_failure_then_cpu_and_no_other_model(self):
        with (
            patch.object(cohere, "available", return_value=True),
            patch.object(cohere, "attempt", side_effect=[TimeoutError(), self.words]) as attempt,
            patch.object(audio, "transcribe") as fallback,
            patch.object(meeting_asr, "available") as parakeet,
        ):
            result = self.run_app(label_speakers=True, speaker_count=1)
            self.assertEqual([x.args[-1] for x in attempt.call_args_list], ["vulkan", "cpu"])
            self.assertEqual(result, "[00:00 · Speaker 1 · Microphone] Good evening.")
            self.assertIn("Cohere Transcribe 2 CPU", self.entries[0])
            fallback.assert_not_called()
            parakeet.assert_not_called()

    def test_only_cpu_and_role_limits(self):
        with (
            patch.object(cohere, "available", return_value=True),
            patch.object(cohere, "attempt", return_value=self.words) as used,
            patch.object(meeting_asr, "available", return_value=False),
            patch.object(audio, "transcribe", return_value="Other"),
        ):
            self.run_app(cpu=True)
            self.run_app(method="auto")
            text = audio.recognize(
                {audio.MIC: self.clip}, self.stop, lambda _: None, meeting=False, meeting_engine="cohere"
            )
            self.assertEqual(text, "Other")
            self.assertEqual([x.args[-1] for x in used.call_args_list], ["cpu"])

    def test_long_failure_splits_remainder_for_automatic_without_dropping_audio(self):
        self.write(188)
        seen = []

        def inspect(path, seconds, stop, cpu):
            with wave.open(str(path)) as f:
                frames = f.getnframes()
                self.assertEqual(seconds, frames / 16000)
                self.assertLessEqual(seconds, 24)
                seen.append(frames)
            return dict(words=self.words, device="vulkan")

        with (
            patch.object(cohere, "available", return_value=True),
            patch.object(cohere, "attempt", side_effect=RuntimeError) as bad,
            patch.object(meeting_asr, "available", return_value=True),
            patch.object(meeting_asr, "recognize", side_effect=inspect),
        ):
            text = self.run_app()
            self.assertEqual(bad.call_count, 2)
        self.assertEqual(sum(seen), 188 * 16000)
        self.assertEqual(text.count("Good evening."), len(seen))
        self.assertIn("[03:00 · Microphone]", text)
        self.assertIn("Parakeet GPU", self.entries[0])
        self.assertTrue(any("Cohere stopped" in msg for msg in self.notes))

    def test_fallback_during_missing_install_and_pause(self):
        with (
            patch.object(cohere, "available", return_value=False),
            patch.object(meeting_asr, "available", return_value=False),
            patch.object(audio, "transcribe", return_value="Fallback"),
        ):
            self.assertIn("Fallback", self.run_app())
            self.assertIn("Whisper Small", self.entries[0])
        with (
            patch.object(cohere, "available", return_value=True),
            patch.object(cohere, "attempt", side_effect=engine.Cancelled) as worker,
            patch.object(audio, "transcribe") as backup,
        ):
            with self.assertRaises(engine.Cancelled):
                self.run_app()
            worker.assert_called_once()
            backup.assert_not_called()

    def test_network_namespace_bounded_file_and_no_source_name(self):
        worker = Mock(returncode=0)
        worker.communicate.return_value = (
            json.dumps(response()).encode(),
            b"cohere_v2: encoder 48, backend CPU\n",
        )
        with (
            patch.object(cohere, "available", return_value=True),
            patch.object(cohere.subprocess, "Popen", return_value=worker) as runner,
        ):
            self.assertEqual(cohere.attempt(self.clip, 3, self.stop, "cpu"), self.words)
            args = runner.call_args.args[0]
            self.assertIn("--unshare-all", args)
            self.assertIn("--clearenv", args)
            self.assertIn("--tmpfs", args)
            self.assertIn("--file", args)
            self.assertNotIn("--dev-bind", args)
            self.assertNotIn(str(self.clip), str(args))
            self.assertNotIn(str(paths.RECORDINGS), str(args))
            self.assertEqual(runner.call_args.kwargs["stdin"].name, str(self.clip))
            worker.communicate.return_value = (b"[]", b"crispasr: fallback disabled")
            with self.assertRaises(RuntimeError):
                cohere.attempt(self.clip, 3, self.stop, "cpu")

    def test_diagnostics_distinguish_absence_partial_and_unverified_model(self):
        with (
            patch.object(paths, "MODELS", self.root / "models"),
            patch.object(paths, "TOOLS", self.root / "tools"),
            patch.object(cohere, "BWRAP", self.root / "test-runtime"),
        ):
            self.assertEqual(health.cohere_status(), "optional")
            paths.MODELS.mkdir()
            (paths.MODELS / cohere.MODEL).write_bytes(b"test")
            self.assertEqual(health.cohere_status(), "check")
            cohere.runtime().mkdir(parents=True)
            for name in cohere.FILES:
                (cohere.runtime() / name).write_bytes(b"test")
            cohere.BWRAP.write_bytes(b"test")
            cohere.BWRAP.chmod(0o700)
            self.assertEqual(health.cohere_status(), "check")
            (cohere.runtime() / "crispasr").chmod(0o700)
            self.assertEqual(health.cohere_status(), "ok")
            self.assertFalse(cohere.available())
            (cohere.runtime() / "crispasr").unlink()
            (cohere.runtime() / "crispasr").symlink_to(cohere.BWRAP)
            self.assertEqual(health.cohere_status(), "check")
            self.assertFalse(cohere.available())

    def test_pinned_installer_keeps_unknown_files_and_rejects_changed_inputs(self):
        package = self.root / "sample.tar.gz"
        raw = self.root / "crispasr"

        def digest(file):
            return hashlib.sha256(file.read_bytes()).hexdigest()

        raw.write_bytes(b"Synthetic fixture")
        with tarfile.open(package, "w:gz") as f:
            f.add(raw, arcname="release/crispasr")
        target = self.root / "asr"
        expected = {"crispasr": digest(raw)}
        with self.assertRaises(ValueError):
            prepare_cohere.install(package, target)
        self.assertFalse(target.exists())
        with patch.object(cohere, "DIGEST", digest(package)), patch.object(cohere, "FILES", expected):
            prepare_cohere.install(package, target)
            prepare_cohere.install(package, target)
            exe = target / "crispasr"
            self.assertTrue(os.access(exe, os.X_OK))
            exe.write_bytes(b"Keep")
            with self.assertRaises(ValueError):
                prepare_cohere.install(package, target)
            self.assertEqual(exe.read_bytes(), b"Keep")
        with (
            patch.object(cohere, "DIGEST", digest(package)),
            patch.object(cohere, "FILES", {"crispasr": "unexpected"}),
            self.assertRaises(ValueError),
        ):
            prepare_cohere.install(package, self.root / "other")
        self.assertFalse((self.root / "other").exists())
