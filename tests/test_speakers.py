"""Test attribution, per-meeting identity and recovery without using any microphone."""

import importlib.util
import json
import os
import struct
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, diarize, engine, paths, speakers


def phrase(text, start, end, tokens=None):
    return {"text": text, "offsets": {"from": start, "to": end}, "tokens": tokens or []}


class Attribution(unittest.TestCase):
    def test_long_meeting_timecodes(self):
        text = speakers.render([speakers.Line(10020, "Microphone", 5, "Opening.")])
        self.assertEqual(speakers.people(text)[1].time, "02:47:00")
        self.assertEqual(speakers.stamp(3599), "59:59")
        self.assertEqual(speakers.stamp(10800), "03:00:00")

    def test_changing_an_individual_turn_leaves_the_rest_alone(self):
        raw = (
            "[00:01 · Speaker 1 · Recording] First.\n\n"
            "[00:10 · Speaker 1 · Recording] Actually mine.\n\n"
            "[00:11 · Overlap · Recording] Hello."
        )
        text = speakers.rename(raw, {1: "Lee", 2: "Avery"}, change=(raw.index("[00:10"), 2))
        self.assertIn("[00:01 · Lee (Speaker 1) · Recording] First.", text)
        self.assertIn("[00:10 · Avery (Speaker 2) · Recording] Actually mine.", text)
        self.assertIn("[00:11 · Overlap · Recording] Hello.", text)
        self.assertEqual(len(speakers.people(text)), 2)
        corrected = speakers.rename(text, {2: "Avery"}, change=(text.index("[00:11"), 2))
        self.assertEqual(corrected.count("Avery (Speaker 2)"), 2)
        uncertain = speakers.rename(corrected, {}, change=(0, 0))
        self.assertTrue(uncertain.startswith("[00:01 · Unlabeled · Recording] First."))

    def test_order_and_tracks_are_independent(self):
        text = speakers.render(
            [
                speakers.Line(5, "Microphone", 0, "Reminder."),
                speakers.Line(2, "Computer", 0, "Someone else."),
                speakers.Line(1, "Microphone", 0, "Hello."),
            ],
            first=3,
        )
        self.assertEqual(
            text,
            (
                "[00:01 · Speaker 3 · Microphone] Hello.\n\n"
                "[00:02 · Speaker 4 · Computer] Someone else.\n\n"
                "[00:05 · Speaker 3 · Microphone] Reminder."
            ),
        )
        self.assertEqual(speakers.next_number(text), 5)
        self.assertEqual(speakers.next_number(""), 1)

    def test_name_edit_is_local_and_reversible(self):
        raw = (
            "[00:00 · Speaker 1 · Microphone] Speaker 2 said 'Speaker 1'.\n\n"
            "[00:03 · Speaker 2 · Computer] Fine.\n\n"
            "[100:00 · Speaker 1 · Microphone] A [00:00 · Speaker 1 · Recording] quote.\n\n"
            "[100:30 · Speaker 12 · Recording] Which one?"
        )
        revised = speakers.rename(raw, {1: " François (IT) ", 2: "Li Si"})
        labels = speakers.people(revised)
        self.assertEqual(labels[1].name, "François (IT)")
        self.assertEqual(labels[2].name, "Li Si")
        self.assertEqual(labels[12].name, "")
        self.assertEqual(revised.count("François (IT) (Speaker 1)"), 2)
        self.assertEqual(speakers.rename(revised, {1: "", 2: ""}), raw)
        self.assertEqual(speakers.next_number(revised), 13)
        for bad in ("Morgan] broken", "a\nb", "a·b", "x" * 49, "a\u202eb"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                speakers.rename(raw, {1: bad})

    def test_chunk_offset_and_rounded_boundary(self):
        result = list(
            speakers.align(
                [phrase("Thanks.", 0, 1600), phrase("Welcome.", 1600, 3700)],
                [(35.5, 37.7, 2), (37.78, 39.7, 4)],
                36,
                "Recording",
            )
        )
        self.assertEqual([x.who for x in result], [2, 4])
        self.assertAlmostEqual(result[-1].at, 37.78)

    def test_multi_voice_phrase_uses_token_timing(self):
        tokens = [
            phrase("[_BEG_]", 0, 0),
            phrase(" Who", 0, 700),
            phrase(" agrees", 730, 1280),
            phrase("?", 1310, 1360),
            phrase(" I", 1560, 1770),
            phrase(" do.", 1800, 2400),
        ]
        seg = phrase(" Who agrees? I do.", 0, 2400, tokens)
        spans = [(0, 1.4, 3), (1.5, 2.4, 0)]
        result = list(speakers.align([seg], spans, 0, "Recording"))
        self.assertEqual([(x.who, x.text) for x in result], [(3, "Who agrees?"), (0, "I do.")])
        tokens[1]["text"] = "something else"
        result = list(speakers.align([seg], spans, 0, "Recording"))
        self.assertEqual(result[0].who, speakers.MIXED)
        self.assertEqual(result[0].text, "Who agrees? I do.")

    def test_overlaps_not_guessed_and_preserve_transcript(self):
        seg = phrase("It is Tuesday.", 0, 2000)
        lines = list(speakers.align([seg], [(0, 2, 0), (0, 2, 1)], 0, "Recording"))
        self.assertEqual(lines[0].who, speakers.OVERLAP)
        for missing in ([{"text": "No timing."}], [phrase("No speech match.", 0, 1000)]):
            result = list(speakers.align(missing, [], 0, "Recording"))
            self.assertEqual(result[0].who, speakers.UNLABELED)
            self.assertEqual(result[0].text, missing[0]["text"])

    def test_worker_cancel_before_spawn(self):
        stop = threading.Event()
        stop.set()
        with patch.object(diarize.subprocess, "Popen") as run, self.assertRaises(engine.Cancelled):
            diarize.detect("test.wav", stop, lambda _: None)
        run.assert_not_called()

    def test_private_timing_output_and_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            original = path / "input.json"
            original.write_text("My existing sidecar")
            process = Mock(returncode=0)
            process.poll.return_value = 0
            process.communicate.return_value = ("", None)
            segment = phrase(" Message.", 0, 4000)

            def run(args, **kwargs):
                self.assertIn("-ojf", args)
                output = Path(args[args.index("-of") + 1] + ".json")
                self.assertEqual(output.parent.parent, path)
                self.assertTrue(output.is_symlink())
                (output_fd,) = kwargs["pass_fds"]
                self.assertEqual(os.readlink(output), f"/proc/self/fd/{output_fd}")
                self.assertEqual(os.fstat(output_fd).st_nlink, 0)
                output.write_text(
                    json.dumps({"transcription": [segment, phrase(" [BLANK_AUDIO]", 4200, 5000)]})
                )
                return process

            with patch.object(paths, "CACHE", path), patch.object(engine.sp, "Popen", side_effect=run):
                result = engine.transcribe(path / "input.wav", threading.Event(), timed=True)
            self.assertEqual([segment], result)
            self.assertEqual(original.read_text(), "My existing sidecar")
            self.assertEqual(list(path.iterdir()), [original])

    def test_failed_gpu_timings_never_reach_fallback(self):
        def run(args, **kwargs):
            process = Mock(returncode=0 if "-ng" in args else 2)
            process.poll.return_value = process.returncode
            process.communicate.return_value = ("Final words.\n", None)
            output = Path(args[args.index("-of") + 1] + ".json")
            self.assertEqual(output.read_bytes(), b"")
            self.assertEqual(kwargs["pass_fds"][0], mic.fileno())
            self.assertEqual(len(kwargs["pass_fds"]), 2)
            if process.returncode:
                output.write_text(json.dumps({"transcription": [phrase("Stale words.", 0, 100)]}))
            return process

        with (
            tempfile.TemporaryDirectory() as folder,
            tempfile.TemporaryFile() as mic,
            patch.object(paths, "CACHE", Path(folder)),
            patch.object(engine.sp, "Popen", side_effect=run) as execute,
        ):
            self.assertEqual(
                engine.transcribe(mic.fileno(), threading.Event(), timed=True), [{"text": "Final words."}]
            )
            self.assertEqual(execute.call_count, 2)
            self.assertFalse(list(paths.CACHE.iterdir()))


@unittest.skipUnless(importlib.util.find_spec("numpy"), "Use the app environment for PCM tests")
class Integration(unittest.TestCase):
    def test_one_room_voice_and_automatic_computer_voices(self):
        with tempfile.TemporaryDirectory() as folder:
            wav = Path(folder) / "audio.wav"
            with wave.open(str(wav), "wb") as out:
                out.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
                out.writeframes(struct.pack("<h", 1000) * audio.RATE * 7)
            with (
                patch.object(paths, "CACHE", Path(folder)),
                patch.object(
                    audio,
                    "transcribe",
                    return_value=[phrase("First.", 50, 1200), phrase("Next.", 3200, 5800)],
                ),
                patch.object(diarize, "detect", return_value=[(0, 1.9, 0), (2.5, 6, 1)]) as worker,
            ):
                report = audio.recognize(
                    {audio.MIC: wav, audio.PLAYBACK: wav},
                    threading.Event(),
                    lambda _: None,
                    meeting=True,
                    label_speakers=True,
                    speaker_count=1,
                )
                self.assertEqual(worker.call_count, 1)
                self.assertEqual(worker.call_args.kwargs["count"], 0)
                self.assertEqual(report.count("Speaker 1 · Microphone"), 2)
                self.assertEqual(len(speakers.people(report)), 3)

    def test_cuts_use_a_pause_without_skipping_or_repeating_pcm(self):
        import io

        pcm = b"\x4d\x20" * (27 * audio.RATE) + b"\0\0" * audio.RATE + b"\x20\x55" * (48 * audio.RATE)
        with io.BytesIO() as data:
            with wave.open(data, "wb") as f:
                f.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
                f.writeframes(pcm)
            data.seek(0)
            with wave.open(data, "rb") as src:
                clips = list(audio._clips("Mic", src, [(0, 27, 0), (28, 76, 1)], threading.Event()))
        self.assertEqual(b"".join(chunk for _, _, chunk in clips), pcm)
        self.assertTrue(27 < clips[1][0] < 28)
        self.assertEqual(len(clips), 3)

    def test_one_pass_per_source_and_clean_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            wav = Path(folder) / "sample.wav"
            with wave.open(str(wav), "wb") as out:
                out.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
                out.writeframes(struct.pack("<h", 1000) * audio.RATE * 38)
            tracks = {"Recording": wav}
            cache = paths.private(Path(folder) / "private")
            with (
                patch.object(paths, "CACHE", cache),
                patch.object(audio, "transcribe", return_value=[phrase("Testing.", 0, 1000)]) as asr,
                patch.object(diarize, "detect", return_value=[(0, 1, 7), (36, 37, 7)]) as worker,
            ):
                asr.side_effect = [[phrase("Testing.", 0, 1000)], [phrase("Testing.", 6400, 7400)]]
                text = audio.recognize(
                    tracks,
                    threading.Event(),
                    lambda _: None,
                    meeting=True,
                    label_speakers=True,
                    first_speaker=3,
                )
                self.assertEqual(worker.call_count, 1)
                self.assertIn("[00:36 · Speaker 3 · Recording] Testing.", text)
                self.assertEqual(len(speakers.people(text)), 1)
                asr.side_effect = None
                worker.return_value = []
                text = audio.recognize(
                    tracks, threading.Event(), lambda _: None, meeting=True, label_speakers=True
                )
                self.assertEqual(text.count("Unlabeled"), 2)
                self.assertEqual(text.count("Testing."), 2)
                asr.return_value = "Words"
                worker.reset_mock()
                text = audio.recognize(
                    tracks, threading.Event(), lambda _: None, meeting=True, label_speakers=False
                )
                self.assertIn("[00:36 · Recording] Words", text)
                self.assertEqual(
                    audio.recognize(tracks, threading.Event(), lambda _: None, label_speakers=True),
                    "Words Words",
                )
                worker.assert_not_called()
                self.assertFalse(any(cache.iterdir()))
