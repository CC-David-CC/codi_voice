"""Fast checks without a desktop, a microphone or a connected assistant."""

import importlib.util
import json
import stat
import struct
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import audio, bridge, engine, markers, paths


class AudioTests(unittest.TestCase):
    def test_end_of_turn_requires_speech_and_pause(self):
        gate = audio.VoiceGate()
        self.assertFalse(gate.done(0, 0, 1))
        self.assertFalse(gate.done(1, 0.1, 0.05))
        self.assertFalse(gate.done(3, 0, 0.2))
        self.assertFalse(gate.done(4, 0.1, 0.25))
        self.assertFalse(gate.done(5, 0, 0.1))
        self.assertTrue(gate.done(5.4, 0, 0.1))

    def test_computer_audio_is_opt_in(self):
        with (
            patch.object(audio.sp, "check_output", return_value="test\n") as sink,
            patch.object(audio, "device_choices", return_value={"test": "Test microphone"}),
        ):
            self.assertEqual(audio.inputs(False), {audio.MIC: "test"})
            sink.assert_called_once_with(["pactl", "get-default-source"], text=True, timeout=4)
            self.assertEqual(audio.inputs(True)[audio.PLAYBACK], "test.monitor")

    def test_renamed_monitor_is_never_a_microphone(self):
        devices = [
            {"name": "headset", "properties": {"device.class": "sound", "media.class": "Audio/Source"}},
            {"name": "speaker", "properties": {"device.class": "monitor"}},
            {"name": "other", "properties": {"media.class": "Audio/Sink/Virtual"}},
            {"name": "monitor-copy", "monitor_of_sink": 0},
            {"name": "default.MONITOR"},
        ]
        raw = json.dumps(devices)
        with patch.object(audio.sp, "check_output", return_value=raw):
            self.assertEqual(audio.device_choices("sources"), {"headset": "headset"})
        for name in ("speaker", "other", "monitor-copy", "missing"):
            with (
                patch.object(audio.sp, "check_output", side_effect=[name, raw]),
                self.assertRaises(RuntimeError),
            ):
                audio.default_mic()

    def test_cancel_before_start(self):
        stop = threading.Event()
        stop.set()
        with patch.object(engine.sp, "Popen") as start, self.assertRaises(engine.Cancelled):
            engine.transcribe("unused.wav", stop)
        start.assert_not_called()

    def test_whisper_retries_on_cpu(self):
        processes = []
        for code in (2, 0):
            p = Mock(returncode=code)
            p.poll.return_value = code
            p.communicate.return_value = ("[BLANK_AUDIO]\n Test    phrase.\n", None)
            processes.append(p)
        with patch.object(engine.sp, "Popen", side_effect=processes) as popen:
            text = engine.transcribe("example.wav", threading.Event(), quick=True)
        self.assertEqual(text, "Test phrase.")
        self.assertNotIn("-ng", popen.call_args_list[0].args[0])
        self.assertIn("-ng", popen.call_args_list[1].args[0])
        self.assertIn(paths.MODELS / "ggml-base.en-q5_1.bin", popen.call_args_list[0].args[0])


@unittest.skipUnless(importlib.util.find_spec("numpy"), "Use the app environment for PCM tests")
class PcmTests(unittest.TestCase):
    @staticmethod
    def wav(path, rate, channels, value, seconds):
        with wave.open(str(path), "wb") as out:
            out.setparams((channels, 2, rate, 0, "NONE", "no compression"))
            out.writeframes(struct.pack("<h", value) * channels * seconds * rate)

    def test_stereo_resampling_and_empty_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = Path(tmp) / "recording.wav"
            self.wav(name, 48000, 2, -4096, 1)
            with wave.open(str(name), "rb") as src:
                pcm = audio.read_pcm(src, 2)
                self.assertEqual(len(pcm), 32000)
                self.assertAlmostEqual(audio.level(pcm), 0.125)
                self.assertEqual(audio.read_pcm(src, 1), b"")

    def test_interleaved_labels_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(paths, "CACHE", Path(tmp)):
            a, b = Path(tmp) / "a.wav", Path(tmp) / "b.wav"
            self.wav(a, 16000, 1, 1500, 37)
            self.wav(b, 8000, 2, 1000, 2)
            with patch.object(audio, "transcribe", side_effect=["intro", "answer", "end"]):
                text = audio.recognize({"A": a, "B": b}, threading.Event(), Mock(), meeting=True)
            self.assertEqual(text, "[00:00 · A] intro\n\n[00:00 · B] answer\n\n[00:36 · A] end")
            self.assertEqual(set(Path(tmp).iterdir()), {a, b})

    def test_skip_silence(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(paths, "CACHE", Path(tmp)):
            a = Path(tmp) / "silent.wav"
            self.wav(a, 16000, 1, 0, 1)
            with (
                patch.object(audio, "transcribe") as model,
                self.assertRaisesRegex(ValueError, "No speech"),
            ):
                audio.recognize({"a": a}, threading.Event(), Mock())
            model.assert_not_called()


class ModelTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(engine.split_text("AA BBB\nCCCC DD", 8), ["AA BBB", "CCCC DD"])
        self.assertEqual(engine.split_text("a" * 11, 5), ["aaaaa", "aaaaa", "a"])
        self.assertEqual(engine.split_text(" \t", 1), [])
        with self.assertRaises(ValueError):
            engine.split_text("abc", 0)

    def test_chat_context_and_screen_separation(self):
        model = engine.LocalModel()
        model.complete = Mock(return_value="done")
        history = [(str(i), "reply") for i in range(8)]
        model.chat("new", history, threading.Event())
        messages = model.complete.call_args.args[0]
        self.assertEqual(len(messages), 10)
        self.assertEqual(messages[1]["content"], "4")
        self.assertNotIn("image", messages[0]["content"])
        model.chat("new", history, threading.Event(), screenshot=b"png")
        messages = model.complete.call_args.args[0]
        self.assertEqual(len(messages), 2)
        self.assertIn("untrusted", messages[0]["content"])
        self.assertEqual(messages[1]["content"][1]["image_url"]["url"], "data:image/png;base64,cG5n")

    def test_meeting_chunks_and_synthesis(self):
        model = engine.LocalModel()
        model.complete = Mock(side_effect=["one", "two", "combined"])
        self.assertEqual(model.minutes("x" * 8600, threading.Event()), "combined")
        self.assertIn("one\n\ntwo", model.complete.call_args.args[0][-1]["content"])
        with self.assertRaises(ValueError):
            model.minutes("   ", threading.Event())

    def test_fallback_after_gpu_failure(self):
        model = engine.LocalModel()
        reply = {"choices": [{"message": {"content": "yes"}}]}
        with (
            patch.object(model, "_start") as start,
            patch.object(model, "interrupt") as retry,
            patch.object(model, "_request", side_effect=[OSError("busy"), reply]),
        ):
            self.assertEqual(model.complete([], threading.Event()), "yes")
        self.assertEqual([c.args[0] for c in start.call_args_list], ["vulkan", "cpu"])
        retry.assert_called_once()


class MarkerTests(unittest.TestCase):
    rows = (
        "5\t1\t1\t1\t1\t1\t400\t500\t90\t40\t91.0\tSave\n5\t1\t1\t1\t1\t2\t510\t500\t90\t40\t95.0\tdraft\n"
    )

    def test_recenter_an_exact_match(self):
        raw = bridge.Point("Save Draft", 496, 644)
        self.assertFalse(raw.can_confirm)
        centered = markers.find_label(self.rows, raw, 1000, 1000)
        self.assertEqual(centered, bridge.Point("Save Draft", 500, 520, "text"))
        self.assertTrue(centered.can_confirm)

    def test_require_a_unique_confident_nearby_match(self):
        raw = bridge.Point("Save draft", 506, 555)
        for rows in (
            self.rows * 2,
            self.rows.replace("91.0", "35.0"),
            self.rows.replace("draft", "document"),
            self.rows.replace("510", "750"),
            self.rows.replace("\t500\t", "\t200\t"),
        ):
            with self.subTest(rows=rows):
                self.assertFalse(markers.find_label(rows, raw, 1000, 1000).can_confirm)

    def test_distinct_controls_in_separate_masks_stay_unconfirmed(self):
        raw = bridge.Point("Save draft", 506, 555)
        self.assertTrue(markers.find_label("", raw, 1000, 1000, self.rows).can_confirm)
        same = self.rows.replace("\t500\t", "\t501\t")
        self.assertTrue(markers.find_label(self.rows, raw, 1000, 1000, same).can_confirm)
        for alternate in (self.rows.replace("\t500\t", "\t650\t"), self.rows.replace("95.0", "60.0")):
            self.assertFalse(markers.find_label(self.rows, raw, 1000, 1000, alternate).can_confirm)
        for name in ("Save", "draft"):
            part = bridge.Point(name, 500, 520)
            self.assertFalse(markers.find_label(self.rows, part, 1000, 1000).can_confirm)

    def test_remote_tool_cannot_claim_its_mark_was_checked(self):
        self.assertIsNone(bridge.Point.parse({"label": "Save", "x": 20, "y": 30, "origin": "text"}))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.ws = Mock()
        self.stop = threading.Event()
        self.client = bridge.Session(self.ws, "QCodex", self.stop)
        self.result = {
            "thread": {"id": "t", "ephemeral": True},
            "model": "test",
            "isolatedDynamicTools": True,
            "modelProvider": bridge.PROVIDERS["QCodex"],
            "sandbox": {"type": "readOnly"},
        }
        self.mark = {"label": " Save  draft ", "x": 120, "y": 1000}

    def test_point_rejects_invalid_values(self):
        self.assertEqual(bridge.Point.parse(self.mark), bridge.Point("Save draft", 120, 1000))
        for bad in (
            {"x": True},
            {"y": -1},
            {"x": 1001},
            {"x": 5.5},
            {"label": "  "},
            {"label": "x" * 81},
            {"label": "unsafe\0name"},
            {"extra": "value"},
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(bridge.Point.parse(self.mark | bad))

    def test_image_opt_in(self):
        self.assertEqual(len(bridge.turn_input("hi", None)), 1)
        self.assertEqual(bridge.turn_input("hi", b"abc")[1]["url"], "data:image/png;base64,YWJj")
        params = bridge.thread_params(False)
        self.assertEqual(params["environments"], [])
        self.assertEqual(params["dynamicTools"], [])
        tools = bridge.thread_params(True)["dynamicTools"]
        self.assertEqual([t["name"] for t in tools], ["propose_control"])

    def test_no_turn_sent_if_server_protections_missing(self):
        for invalid in (
            {"modelProvider": "openai"},
            {"isolatedDynamicTools": False},
            {"sandbox": {"type": "workspaceWrite"}},
            {"thread": {"id": "t"}},
        ):
            with self.subTest(invalid=invalid):
                self.client.call = Mock(return_value=self.result | invalid)
                with self.assertRaisesRegex(RuntimeError, "No prompt sent"):
                    self.client.ask("never submit", None)
                self.assertEqual([c.args[0] for c in self.client.call.call_args_list], ["thread/start"])

    def test_unexpected_provider_is_rejected_during_handshake(self):
        self.client.call = Mock(side_effect=[{}, {"config": {"model_provider": "openai"}}])
        with self.assertRaisesRegex(RuntimeError, "Unexpected provider"):
            self.client.initialize()
        self.assertEqual(json.loads(self.ws.send.call_args.args[0]), {"method": "initialized"})

    def test_one_marker_only_in_own_image_turn(self):
        self.client.thread = "t"
        self.client.turn = "u"
        args = {"threadId": "t", "turnId": "u", "tool": "propose_control", "arguments": self.mark}

        def send(params):
            self.client.handle_tool({"method": "item/tool/call", "id": 8, "params": params})
            return json.loads(self.ws.send.call_args.args[0])

        self.assertIn("error", send(args))
        self.client.can_mark = True
        for invalid in ({"tool": "other"}, {"threadId": "another"}, {"turnId": "another"}):
            self.assertIn("error", send(args | invalid))
        self.assertIsNone(self.client.reply.point)
        self.assertTrue(send(args)["result"]["success"])
        self.assertIn("error", send(args))
        self.assertEqual(self.client.reply.point, bridge.Point.parse(self.mark))

    def test_cancel_interrupts_only_owned_turn(self):
        self.client.thread, self.client.turn = "mine", "u"
        self.client.detach()
        sent = [json.loads(c.args[0]) for c in self.ws.send.call_args_list]
        self.assertEqual([m["method"] for m in sent], ["turn/interrupt", "thread/unsubscribe"])
        self.assertEqual(sent[0]["params"], {"threadId": "mine", "turnId": "u"})

    def test_no_external_submission_after_cancel(self):
        self.stop.set()
        self.client.call = Mock(return_value=self.result)
        with self.assertRaises(engine.Cancelled):
            self.client.ask("never submit", b"png")
        self.assertEqual(self.client.call.call_count, 1)


class PathTests(unittest.TestCase):
    def test_private_file_does_not_overwrite_a_link_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = paths.private(Path(tmp) / "data")
            link = folder / "notes"
            target = Path(tmp) / "original"
            target.write_text("untouched")
            link.symlink_to(target)
            paths.write_private(link, "text")
            self.assertEqual(target.read_text(), "untouched")
            self.assertEqual(link.read_text(), "text")
            self.assertFalse(link.is_symlink())
            self.assertEqual(stat.S_IMODE(link.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_directory_link_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "data"
            link.symlink_to(Path(tmp))
            with self.assertRaises(RuntimeError):
                paths.private(link)
