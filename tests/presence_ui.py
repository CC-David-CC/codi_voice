"""Deliver synthetic lock and logind signals only on a new, disposable bus."""

import os
import subprocess
import time
import wave
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gio, GLib, Gtk

from codi_voice import archive, audio, bookmark_names, paths, policy, presence, shared, soundcheck, window
from tests.access_ui import children, fits
from tests.device_check import streams


def check(app, pump, activate):
    assert str(paths.HOME).startswith("/tmp/codi-x11.")
    address = os.environ["DBUS_SESSION_BUS_ADDRESS"]
    assert address.startswith("unix:path=/tmp/dbus-") and os.environ["DBUS_SYSTEM_BUS_ADDRESS"] == address
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    subprocess.run(["pactl", "set-default-source", "qa_speech"], check=True)
    root = Path(os.environ["CODI_TEST_VOICE_ROOT"])
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    screen, path = presence.SCREEN_SAVERS[0]
    for service in (screen, presence.LOGIN):
        reply = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "RequestName",
            GLib.Variant("(su)", (service, 4)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        assert reply.unpack() == (1,), service

    def send(active, power=False):
        target, interface, name = (
            ("/org/freedesktop/login1", presence.MANAGER, presence.POWER[0])
            if power
            else (path, screen, "ActiveChanged")
        )
        bus.emit_signal(None, target, interface, name, GLib.Variant("(b)", (active,)))
        bus.flush_sync(None)
        pump(0.17)

    def until(ready, seconds=7):
        deadline = time.monotonic() + seconds
        while not ready() and time.monotonic() < deadline:
            pump(0.095)
        assert ready(), "Unexpected state after session change"

    with patch.object(paths, "PCM", root / "engines" / "pulse" / "codi-pcm"):
        w = window.VoiceWindow(app)
        activate(w)
        until(lambda: not w.meetings.checking)
        w.options.update(microphone="qa_speech", output="qa_output", partial=False)
        pending = []
        w.show_other(420, lambda: pending.append("desktop action"))
        send(True)
        assert presence.away()
        send(False)
        pump(0.4)
        assert not pending and not w.busy and not w.pending_capture
        activate(w)
        w.choose("Screen")
        w.dialogue["Screen"].append(("Example", "Codi", "Placeholder"))
        send(True)
        assert not w.dialogue["Screen"] and presence.away()
        w.choose("Dictate")
        w.toggle_mic()
        assert not w.busy and not streams("source-outputs")
        send(False)
        w.choose("Talk")
        w.hands.set_active(True)
        send(True)
        assert not w.hands.get_active()
        send(False)
        print("Verified pending desktop actions, screen history and hands-free reset on screen lock.")
        w.choose("Dictate")
        w.toggle_mic()
        until(lambda: w.capture_state.position > 0.18)
        assert streams("source-outputs")
        send(True)
        until(lambda: not w.busy and not streams("source-outputs"))
        assert not w.recording and len(list(paths.RECORDINGS.iterdir())) == 1
        send(False)
        pump(0.5)
        assert not streams("source-outputs")
        print("Verified personal microphone closes, retained take remains and unlock never restarts it.")
        w.choose("Meeting")
        w.system_audio.set_active(True)
        with (
            patch.object(
                window.soundcheck_view,
                "choose",
                return_value=soundcheck.Selection("qa_speech", "qa_output"),
            ),
            patch.object(audio, "recognize", return_value="[00:00 · Microphone] Status check."),
        ):
            w.toggle_mic()
            until(lambda: w.recording and w.capture_state.position > 0.25)
            started = w.capture_state.positions.copy()
            assert set(started) == {audio.MIC, audio.PLAYBACK}
            w.bookmark()
            assert w.name_mark.is_sensitive()
            opened = []

            def name():
                for dlg in Gtk.Window.list_toplevels():
                    if (
                        isinstance(dlg, Gtk.Dialog)
                        and dlg.get_title() == "Name bookmark"
                        and dlg.get_visible()
                    ):
                        matches = [x for x in children(dlg) if isinstance(x, Gtk.Entry)]
                        matches[0].set_text("Neural networks")
                        try:
                            fits(dlg)
                            opened.append(len(streams("source-outputs")))
                        finally:
                            dlg.response(Gtk.ResponseType.OK)
                        return False
                return True

            GLib.timeout_add(350, name)
            w.name_mark.clicked()
            assert opened == [2]
            [mark], issue = bookmark_names.read(w.capture_state.folder)
            assert not issue and mark.label == "Neural networks"
            assert all(w.capture_state.positions[k] > started[k] for k in started)
            print("Verified naming a bookmark during two-track capture kept both streams advancing.")
            assert len(streams("source-outputs")) == 2
            send(True)
            until(lambda: all(w.capture_state.positions[k] > v + 1.1 for k, v in started.items()))
            assert w.recording and len(streams("source-outputs")) == 2
            folder = w.capture_state.folder
            send(True, power=True)
            until(lambda: not w.busy and not w.meetings.job and not streams("source-outputs"))
            report = audio.recording_report(folder)
            assert "sleep" in report.warning and archive.metadata(folder)["status"] == "complete"
            print(
                "Timer at lock", started, "lengths after sleep", report.lengths, report.warning, flush=True
            )
            assert len(report.tracks) == 2 and all(report.lengths[k] > started[k] for k in report.tracks)
            for key, position in started.items():
                assert archive.bookmarks(folder, key) == [round(position, 3)]
            if abs(report.lengths[audio.MIC] - report.lengths[audio.PLAYBACK]) >= 0.5:
                assert "differ" in report.warning
            send(False, power=True)
            assert presence.away()
            send(False)
            assert not presence.away() and not w.recording and not streams("source-outputs")
            assert "sleep" in w.meetings.store.jobs()[0]["message"]
            print("Verified live meeting survived ordinary lock and ended both tracks on simulated sleep.")
        w.run_job(
            "Test playback",
            lambda token, _: audio.play(
                report.tracks[audio.MIC], 0, token, lambda t: None, device="qa_output"
            ),
            lambda _: None,
        )
        until(lambda: bool(streams("sink-inputs")))
        send(True)
        until(lambda: not streams("sink-inputs") and not w.busy)
        send(False)
        w.close()
        pump()
        assert w.presence.closed
        for recording in report.tracks.values():
            with wave.open(str(recording)) as wav:
                assert wav.getnframes() > 0
        print("Verified playback stopped on lock and both saved WAV files reopened.")
        expected = set(paths.RECORDINGS.iterdir())
        with patch.object(policy, "current", policy.current.temporary()):
            pad = shared.Shared(app)
            activate(pad)
            pad.text.set_text("My turn")
            send(True)
            assert not pad.text.get_text()
            send(False)
            pad.toggle()
            until(lambda: bool(streams("source-outputs")))
            send(True, power=True)
            until(lambda: not pad.operation and not streams("source-outputs"))
            send(False, power=True)
            assert not pad.text.get_text() and set(paths.RECORDINGS.iterdir()) == expected
            print("Verified Shared clears and closes the microphone without archiving a take.")
            pad.close()
            pump()
        assert not presence.away()
        from tests import policy_ui

        policy_ui.while_recording(app, pump, activate, until)
