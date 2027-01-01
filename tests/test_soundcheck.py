"""Sound check uses a fixed pair of routes and has no recording path."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from codi_voice import audio, engine, policy, presence, soundcheck
from codi_voice.capture_state import RESERVE


class SoundCheck(unittest.TestCase):
    def test_storage_allowance_matches_channels_and_limit(self):
        free = RESERVE + 90 * 60 * 2 * audio.RATE
        self.assertEqual(soundcheck.capacity(free, False), 90 * 60)
        self.assertEqual(soundcheck.capacity(free, True), 45 * 60)
        self.assertEqual(soundcheck.capacity(RESERVE - 1, True), 0)
        self.assertEqual(soundcheck.capacity(10**12, True), 4 * 60 * 60)

    def test_lookup_resolves_system_defaults_and_does_not_open_devices(self):
        with (
            patch.object(soundcheck, "default", side_effect=["headset", "speakers"]),
            patch.object(
                audio, "device_choices", side_effect=[{"headset": "Headset"}, {"speakers": "Speakers"}]
            ),
            patch.object(soundcheck.shutil, "disk_usage", return_value=SimpleNamespace(free=10**10)),
            patch.object(audio, "open_input") as start,
        ):
            data = soundcheck.inspect(soundcheck.Selection(""), True)
            self.assertTrue(data.valid)
            self.assertEqual(data.selected, soundcheck.Selection("headset", "speakers"))
            with patch.object(audio, "available") as verify:
                names = data.selected.inputs(threading.Event())
            self.assertEqual(names, {audio.MIC: "headset", audio.PLAYBACK: "speakers.monitor"})
            self.assertEqual(verify.call_count, 2)
            start.assert_not_called()

    def test_missing_device_remains_selected_and_disabled(self):
        with (
            patch.object(soundcheck, "default") as lookup,
            patch.object(audio, "device_choices", return_value={"other": "Other"}) as choices,
            patch.object(soundcheck.shutil, "disk_usage", return_value=SimpleNamespace(free=10**10)),
        ):
            data = soundcheck.inspect(soundcheck.Selection("headset", "unused"), False)
            self.assertFalse(data.valid)
            self.assertEqual(data.selected, soundcheck.Selection("headset"))
            lookup.assert_not_called()
            choices.assert_called_once_with("sources")

    def test_readings_separate_clipping_signal_silence_and_stall(self):
        data = soundcheck.Reading()
        self.assertEqual(data.status(0), "Waiting")
        data.feed(1, bytes(6400))
        self.assertEqual(data.snapshot(1)[1], "Quiet")
        self.assertEqual(data.status(1, True), "Little sound")
        data.feed(2, b"\x01\x06" * 3600)
        self.assertEqual(data.status(2, True), "Heard sound")
        data.feed(3, b"\xff\x7f" * 3200)
        self.assertEqual(data.status(4), "Clipping")
        self.assertEqual(data.status(7), "Clipping")
        self.assertEqual(data.status(9), "No data")
        data.disconnected = True
        self.assertEqual(data.status(9), "Disconnected")

    def test_session_and_policy_checks_precede_device_use(self):
        plan = soundcheck.Selection("headset", "headphones")
        with patch.object(audio, "inputs") as open_device:
            for profile in (
                policy.current.temporary(),
                policy.parse('{"profile":"managed","version":1,"allow":["microphone"]}'),
            ):
                with patch.object(policy, "current", profile), self.assertRaises(PermissionError):
                    soundcheck.measure(plan, threading.Event(), Mock(), presence.Guard())
            with patch.object(presence, "current", presence.Session()):
                earlier = presence.Guard()
                presence.current.invalidate(False)
                with self.assertRaises(engine.Cancelled):
                    soundcheck.measure(plan, threading.Event(), Mock(), earlier)
            with self.assertRaises(ValueError):
                soundcheck.Selection("speaker.monitor").inputs(threading.Event())
            open_device.assert_not_called()
