"""Exercise the meeting confirmation with dummy sources in a scratch account."""

import os
import subprocess
import time
import wave
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import audio, paths, soundcheck, soundcheck_view, window
from tests.device_check import attach, pactl, streams, unplug


def check(app, output, pump, activate, save):
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    assert str(paths.HOME).startswith("/tmp/codi-x11.")
    assert pactl("get-default-source") == "qa_input.monitor"
    pactl("set-default-source", "qa_speech")
    root = Path(os.environ["CODI_TEST_VOICE_ROOT"])
    w = window.VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    w.system_audio.set_active(True)
    sample = paths.CACHE / "speech.wav"
    with wave.open(str(sample), "wb") as wav:
        wav.setparams((1, 2, audio.RATE, 0, "NONE", ""))
        wav.writeframes((b"\x00\x15" * 40 + b"\x00\xeb" * 40) * 1200)
    initial = w.options.copy()

    def until(ready, seconds=8):
        deadline = time.monotonic() + seconds
        while not ready() and time.monotonic() < deadline:
            pump(0.09)
        assert ready(), "Unexpected sound check state"

    def form(dual):
        view = soundcheck_view.Check(w, dual)
        view.dlg.show_all()
        activate(view.dlg)
        until(lambda: not view.token)
        assert not streams("source-outputs") and not list(paths.RECORDINGS.iterdir())
        assert view.dlg.get_size().height < Gdk.get_default_root_window().get_height()
        return view

    with patch.object(paths, "PCM", root / "engines" / "pulse" / "codi-pcm"):
        v = form(True)
        assert v.sources.selected == soundcheck.Selection("qa_speech", "qa_output")
        assert v.start.get_sensitive()
        save(v.dlg, output / "Check.png")
        v.test.clicked()
        assert not v.start.get_sensitive()
        until(lambda: len(streams("source-outputs")) == 2)
        with subprocess.Popen(["paplay", "-d", "qa_input", sample]) as playback:
            until(lambda: v.meters[audio.MIC][1].get_text() == "Heard sound")
            assert v.meters[audio.PLAYBACK][1].get_text() == "Quiet"
            pump(0.25)
            save(v.dlg, output / "Check-live.png")
            assert playback.wait(timeout=10) == 0
        until(lambda: not v.token)
        assert v.meters[audio.PLAYBACK][1].get_text() == "Little sound"
        assert v.meters[audio.MIC][1].get_text() == "Heard sound"
        assert v.start.get_sensitive()
        assert not streams("source-outputs") and not list(paths.RECORDINGS.iterdir())
        print("Verified separate signal and quiet readings with no file and no automatic recording.")
        puck = attach()
        v.scan.clicked()
        until(lambda: not v.token)
        v.combos[audio.MIC].set_active_id("qa_headset_mic")
        assert v.sources.selected.mic == "qa_headset_mic"
        assert v.meters[audio.MIC][1].get_text() == "Off"
        unplug(puck)
        v.scan.clicked()
        until(lambda: not v.token)
        assert not v.start.get_sensitive() and not v.test.get_sensitive()
        assert v.combos[audio.MIC].get_active_id() == "qa_headset_mic"
        assert not streams("source-outputs")
        v.combos[audio.MIC].set_active_id("qa_speech")
        assert v.start.get_sensitive()
        v.dlg.destroy()
        pump()
        print("Verified a disconnected selected headset needs reconnection or an explicit choice.")
        v = form(False)
        assert not v.sources.selected.output and len(v.meters) == 1
        v.test.clicked()
        until(lambda: len(streams("source-outputs")) == 1)
        v.dlg.destroy()
        until(lambda: not streams("source-outputs"))
        assert not list(paths.RECORDINGS.iterdir())
        print("Verified closing the mic-only test releases the source.")

        def external_stop():
            if not w.input_check or not w.input_check.test.get_sensitive():
                return True
            w.input_check.test.clicked()

            def stop_when_started():
                if not streams("source-outputs"):
                    return True
                w.abort()
                return False

            GLib.timeout_add(110, stop_when_started)
            return False

        GLib.timeout_add(90, external_stop)
        w.toggle_mic()
        until(lambda: not streams("source-outputs"))
        assert not w.input_check and not w.busy and not list(paths.RECORDINGS.iterdir())
        print("Verified the global Stop action cancels a live check without starting a recording.")
        capture = []
        original = soundcheck_view.Check.run

        def start(dialog):
            def ready():
                if dialog.token:
                    return True
                capture.append(dialog.selected())
                dialog.dlg.response(Gtk.ResponseType.OK)
                return False

            GLib.timeout_add(150, ready)
            return original(dialog)

        with patch.object(soundcheck_view.Check, "run", start):
            w.toggle_mic()
        until(lambda: w.recording and w.capture_state.position > 0.25)
        assert capture == [soundcheck.Selection("qa_speech", "qa_output")]
        assert len(streams("source-outputs")) == 2
        pump(0.5)
        save(w, output / "Dual.png")
        w.abort()
        until(lambda: not w.busy and not streams("source-outputs"))
        assert w.options == initial
        [folder] = list(paths.RECORDINGS.iterdir())
        assert len(audio.recording_report(folder).tracks) == 2
        w.close()
        pump()
        print(
            "Verified only Start recording saved a take. Both WAVs survived Stop and defaults stayed unchanged."
        )
