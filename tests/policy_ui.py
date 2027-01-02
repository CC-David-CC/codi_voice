"""Exercise policy replacement with disposable GTK and synthetic test inputs."""

import json
import os
import time
import wave
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import archive, audio, paths, policy, policy_view, shared, soundcheck, window
from codi_voice.ui_parts import put
from tests.access_ui import fits
from tests.device_check import streams


@contextmanager
def fixture(*capabilities, temporary=False):
    assert str(paths.HOME).startswith("/tmp/codi-x11.")
    trusted = paths.HOME / "policy-test"
    trusted.mkdir(mode=0o700, exist_ok=True)
    file = trusted / "policy.json"

    def replace(value):
        next_file = trusted / "new"
        next_file.write_text(value)
        next_file.chmod(0o600)
        next_file.replace(file)

    def make(features):
        return json.dumps(dict(version=1, profile="managed", allow=list(features)))

    replace(make(capabilities))
    original = policy.load

    def load():
        return original(file, owner=os.getuid())

    with (
        patch.object(policy, "_watch", None),
        patch.object(policy, "current", policy.current),
        patch.object(policy, "load", side_effect=load),
    ):
        system = policy.initialize(shared=temporary)
        policy.observe(system)
        assert policy.fresh(force=True)
        replace(make(reversed(capabilities)))
        assert policy.fresh(force=True)
        yield file, lambda: replace(make([])), lambda: replace(make(capabilities))


def check(app, output, pump, activate, save):
    with fixture("files", "microphone") as (_, change, restore):
        w = window.VoiceWindow(app)
        watch = policy_view.Watch(w)
        activate(w)
        w.choose("Meeting")
        put(w.draft, "Preserve this synthetic edit.")
        calls = []

        def revoke():
            calls.append(len(policy_view._choosers))
            change()
            return False

        def emergency():
            for chooser in tuple(policy_view._choosers):
                chooser.hide()
            return False

        timer = GLib.timeout_add_seconds(5, emergency)

        def preview():
            for dlg in Gtk.Window.list_toplevels():
                if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Save text" and dlg.get_visible():
                    dlg.response(Gtk.ResponseType.OK)
                    GLib.timeout_add(230, revoke)
                    return False
            return True

        GLib.timeout_add(150, preview)
        with patch.object(policy_view, "_choosers", set()):
            w.save()
        GLib.source_remove(timer)
        pump(0.48)
        assert calls == [1] and not policy_view._choosers
        assert watch.stopped and w.closing and not w.get_visible() and not w.is_sensitive()
        assert w.meetings.store.read(w.meetings.key)["text"] == "Preserve this synthetic edit."
        assert not list(paths.HOME.rglob("Codi Meeting*.txt"))
        assert watch.notice.get_visible()
        fits(watch.notice)
        save(watch.notice, output / "Policy-change.png")
        restore()
        assert not policy.fresh(force=True)
        w.show()
        assert not w.get_visible()
        watch.notice.close()
        pump()
        assert not watch.notice and w.presence.closed
        print("Verified replacement canceled native export, saved meeting text and required restart.")
    with fixture("microphone", temporary=True) as (file, _, restore):
        pad = shared.Shared(app)
        watch = policy_view.Watch(pad)
        activate(pad)
        pad.text.set_text("Sample words")
        file.chmod(0o620)
        pump(0.8)
        assert pad.closing and not pad.get_visible() and not pad.text.get_text()
        assert watch.notice and not policy.allowed("microphone")
        restore()
        assert not policy.fresh(force=True)
        fits(watch.notice)
        watch.notice.close()
        pump()
        print("Verified unsafe permissions cleared Shared, without widening access after repair.")


def while_recording(app, pump, activate, until):
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    with fixture("microphone", "computer_audio") as (_, change, restore):
        w = window.VoiceWindow(app)
        watch = policy_view.Watch(w)
        activate(w)
        until(lambda: not w.meetings.checking)
        w.choose("Meeting")
        w.system_audio.set_active(True)
        selection = soundcheck.Selection("qa_speech", "qa_output")
        with patch.object(window.soundcheck_view, "choose", return_value=selection):
            w.toggle_mic()
        until(lambda: w.recording and w.capture_state.position > 0.30)
        folder = Path(w.capture_state.folder)
        assert len(streams("source-outputs")) == 2
        before = time.monotonic()
        change()
        # Deliberately withhold GTK events. The capture loop checks independently.
        while time.monotonic() < before + 3 and (
            streams("source-outputs") or (folder / ".capturing").exists()
        ):
            time.sleep(0.04)
        assert not watch.stopped
        assert not streams("source-outputs") and not (folder / ".capturing").exists()
        assert archive.metadata(folder)["status"] == "interrupted"
        tracks = audio.recording_report(folder).tracks
        assert set(tracks) == {audio.MIC, audio.PLAYBACK}
        for path in tracks.values():
            with wave.open(str(path)) as wav:
                assert wav.getnframes() > 0
        print(
            "Verified both virtual tracks stopped before GTK resumed in",
            round(time.monotonic() - before, 2),
            "seconds. Both files reopened.",
        )
        restore()
        until(lambda: watch.stopped and watch.notice is not None)
        assert not policy.fresh(force=True) and not w.get_visible()
        watch.notice.close()
        pump()
        w.meetings.store.release()
