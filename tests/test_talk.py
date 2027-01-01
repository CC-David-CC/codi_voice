"""Conversation boundaries. All devices, events and file contents are synthetic."""

import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, engine, paths, policy, talk, talk_history, voices
from codi_voice import speech_gate as gate


class StreamTests(unittest.TestCase):
    def test_only_visible_delta(self):
        stop = threading.Event()
        data = b': ping\n\ndata: {"choices":[{"delta":{"reasoning_content":"ignore"}}]}\n'
        data += b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n'
        self.assertEqual(list(engine.deltas(io.BytesIO(data), stop)), ["hello"])
        stop.set()
        with self.assertRaises(engine.Cancelled):
            list(engine.deltas(io.BytesIO(data), stop))

    def test_reject_malformed_or_truncated(self):
        for data in (
            b"",
            b"{}",
            "\0".encode(),
            b"data: {".ljust(65537, b"x"),
            b"data: []\n",
            b'data: {"choices":[{"delta":{"content":22}}]}\n',
            b'data: {"choices":[]}\n',
        ):
            with self.subTest(length=len(data)), self.assertRaises((RuntimeError, ValueError)):
                list(engine.deltas(io.BytesIO(data), threading.Event()))

    def test_no_second_voice_or_backend_after_partial_output(self):
        model = engine.LocalModel()
        seen = []

        def broken(*_):
            yield "first"
            raise RuntimeError("dropped")

        with (
            patch.object(model, "_start") as start,
            patch.object(model, "_stream", side_effect=broken),
            self.assertRaisesRegex(RuntimeError, "partial"),
        ):
            model.complete([], threading.Event(), on_text=seen.append)
        self.assertEqual(start.call_count, 1)
        self.assertEqual(seen, ["first"])

    def test_retry_on_cpu_before_first_word(self):
        model = engine.LocalModel()
        seen = []
        with (
            patch.object(model, "_start") as start,
            patch.object(model, "interrupt"),
            patch.object(model, "_stream", side_effect=[OSError(), ["I am ", "here."]]),
        ):
            self.assertEqual(model.complete([], threading.Event(), on_text=seen.append), "I am here.")
        self.assertEqual([c.args[0] for c in start.call_args_list], ["vulkan", "cpu"])
        self.assertEqual(seen, ["I am ", "here."])

    def test_sentence_breaks_and_unclosed_code(self):
        fence = chr(96) * 3
        sentence = talk.Sentences()
        result = []
        for c in (
            "Dr. Brown owes 2.75 dollars. Easy? "
            + fence
            + "py\nprint(1)\n"
            + fence
            + " Nice. "
            + fence
            + "dont read"
        ):
            result += sentence.feed(c)
        result += sentence.feed("", final=True)
        self.assertEqual(
            result,
            [
                "Dr. Brown owes 2.75 dollars.",
                "Easy?",
                "Code shown on screen.",
                "Nice.",
                "Code shown on screen.",
            ],
        )

    def test_begin_speaking_before_inference_finishes(self):
        speaking = threading.Event()
        spoken = []

        def chat(*args, on_text):
            on_text("Hello, everyone. ")
            self.assertTrue(speaking.wait(1))
            on_text("Nice to see you.")
            return "Hello, everyone. Nice to see you."

        def say(part, *_, **kw):
            spoken.append(part)
            speaking.set()

        reply = talk.Reply(dict(say=True, output="", cpu=True), False, False, Mock())
        with patch.object(audio, "output_name", return_value="test"), patch.object(audio, "capture") as mic:
            result = reply.run(Mock(chat=chat), Mock(speak=say), "Hi", [], threading.Event())
        self.assertEqual(spoken, ["Hello, everyone.", "Nice to see you."])
        self.assertTrue(result.complete)
        mic.assert_not_called()

    def test_output_failure_leaves_the_answer_visible(self):
        def chat(*args, on_text):
            on_text("Here is the answer.")
            return "Here is the answer."

        reply = talk.Reply(dict(say=True, output="fail", cpu=False), False, False, Mock())
        with patch.object(audio, "output_name", side_effect=RuntimeError()):
            result = reply.run(Mock(chat=chat), Mock(), "Hi", [], threading.Event())
        self.assertEqual(result.answer, "Here is the answer.")
        self.assertIn("Speech stopped", result.notice)

    def test_stop_and_speech_interruption_are_separate(self):
        outer = threading.Event()

        def chat(q, h, stop, cpu, on_text):
            on_text("Partial. ")
            reply.skip.set()
            engine.check(stop)

        reply = talk.Reply(dict(say=True, output="test", cpu=False), True, False, Mock())
        with patch.object(audio, "output_name", return_value="test"):
            result = reply.run(Mock(chat=chat), Mock(), "Hi", [], outer)
        self.assertFalse(result.complete)
        self.assertFalse(outer.is_set())
        outer.set()
        with self.assertRaises(engine.Cancelled):
            reply.run(Mock(), Mock(), "Hi", [], outer)


class ListeningTests(unittest.TestCase):
    def test_adaptive_background_and_click(self):
        state = gate.VoiceGate()
        for frame in range(80):
            self.assertFalse(state.done(frame * 0.032, 0.0005, 0.032))
        self.assertLess(state.threshold, 0.003)
        state.done(3, 0.7, 0.032)
        self.assertFalse(state.done(4, 0, 0.032))
        self.assertFalse(state.started)

    def test_recurrence_independent_of_parec_reads(self):
        detector = Mock()
        detector.probability.side_effect = [0.02] * 10 + [0.95] * 15 + [0.01] * 50
        with patch.object(gate, "Detector", return_value=detector):
            turn = gate.Turn()
        data = b"\x87\x00" * (gate.FRAME * 74)
        for i in range(0, len(data), 82):
            if turn.feed(data[i : i + 82]):
                break
        self.assertTrue(turn.gate.started)
        self.assertAlmostEqual(turn.gate.started_at, 0.32, places=2)
        self.assertLess(turn.elapsed, 2.15)
        self.assertGreater(turn.elapsed, 2.0)

    def test_timeout_echo_and_fallback(self):
        with patch.object(gate, "Detector", side_effect=RuntimeError()):
            signal = Mock()
            turn = gate.Turn(notify=signal)
            signal.assert_called_once()
            with self.assertRaisesRegex(RuntimeError, "speech pack"):
                gate.Turn(interrupt=threading.Event())
        with self.assertRaises(gate.Quiet):
            turn.feed(b"\0" * (2 * gate.RATE * 15))
        self.assertTrue(talk.duplicate("The train at noon.", "Meet me by the train at noon."))
        self.assertTrue(
            talk.duplicate(
                "The first train leaves when it gets dark.",
                "The first train leaves when it gets very dark.",
            )
        )
        self.assertFalse(talk.duplicate("Wait, the boat!", "The time is noon."))

    def test_speech_pack_hash_checked_before_inference(self):
        with tempfile.TemporaryDirectory() as root, patch.object(paths, "VAD", Path(root) / "test.onnx"):
            paths.VAD.write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "installation"):
                gate.Detector.load()

    def test_no_accidental_monitor_or_fallback(self):
        with (
            patch.object(audio.sp, "check_output", return_value="headset.monitor\n"),
            self.assertRaises(RuntimeError),
        ):
            audio.inputs(False)
        stop = Mock()
        stop.is_set.return_value = False
        status = Mock()
        with patch.object(
            audio, "device_choices", side_effect=[{"wrong": "Speaker"}, {"correct": "Headset"}]
        ):
            self.assertEqual(audio.output_name("correct", stop, status), "correct")
        status.assert_called_once()
        stop.wait.assert_called_once()
        stop.is_set.return_value = True
        with self.assertRaises(engine.Cancelled):
            audio.output_name("test", stop)

    def test_voice_menu_fallback(self):
        with patch.object(voices, "ready", return_value=False):
            self.assertEqual(list(voices.choices()), [voices.DEFAULT])
            with self.assertRaises(ValueError):
                voices.resolve("libri31", "1.0")
        with patch.object(voices, "ready", return_value=True):
            self.assertEqual(voices.resolve("libri24", "1.25")[1:], (24, 0.8))
            with self.assertRaises(ValueError):
                voices.resolve("libri31", "Inf")

    def test_explicit_managed_permissions(self):
        with self.assertRaises(policy.Invalid):
            policy.parse(
                json.dumps(dict(version=1, profile="managed", allow=["voice_interrupt", "microphone"]))
            )
        with patch.object(policy, "current", policy.Policy().temporary()):
            self.assertFalse(talk_history.Memory(True).active)
            with self.assertRaises(PermissionError):
                talk.Reply({}, True, True, Mock())
            with self.assertRaises(PermissionError):
                gate.Turn(interrupt=threading.Event())


class HistoryTests(unittest.TestCase):
    def test_opt_in_only_and_clear(self):
        with tempfile.TemporaryDirectory() as root, patch.object(paths, "DATA", Path(root)):
            m = talk_history.Memory(False)
            m.remember("Sensitive words", "Unused")
            self.assertFalse(m.file.exists())
            m.active = True
            for i in range(14):
                self.assertFalse(m.remember(f"Question {i}", "Answer"))
            self.assertEqual(m.file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(talk_history.Memory(False).restore(), [])
            pairs = talk_history.Memory(True).restore()
            self.assertEqual(len(pairs), 12)
            self.assertEqual(pairs[0], ("Question 2", "Codi", "Answer"))
            self.assertFalse(m.clear())
            self.assertFalse(m.file.exists())

    def test_invalid_file_not_opened_or_replaced(self):
        with tempfile.TemporaryDirectory() as root, patch.object(paths, "DATA", Path(root)):
            other = Path(root) / "other"
            other.write_text('[["hidden","reply"]]')
            target = Path(root) / "talk.json"
            target.symlink_to(other)
            m = talk_history.Memory(True)
            self.assertTrue(m.warning)
            self.assertEqual(m.restore(), [])
            self.assertTrue(m.remember("q", "a"))
            self.assertTrue(target.is_symlink())
            self.assertFalse(m.clear())
            self.assertTrue(other.exists())
