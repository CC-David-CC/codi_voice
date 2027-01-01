"""Isolated desktop storage tests. Never touch a signed-in user's data."""

import os
import sqlite3
import tempfile
import time
import wave
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import audio, meeting_view, paths
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow


def check(owner, pump, output, save_window):
    app = owner.get_application()
    duplicate = VoiceWindow(app)
    pump(0.15)
    duplicate.choose("Meeting")
    assert duplicate.mode == "Dictate" and duplicate.meetings.store is None
    assert "other Codi" in duplicate.status.get_text()
    duplicate.choose("Talk")
    assert duplicate.mode == "Talk"
    duplicate.close()
    with (
        tempfile.TemporaryDirectory() as raw,
        patch.object(paths, "DATA", Path(raw)),
        patch.object(paths, "RECORDINGS", paths.private(Path(raw) / "recordings")),
    ):
        root = paths.private(paths.DATA / "meetings")
        file = root / "projects.sqlite3"
        broken = b"Damaged test database" * 30
        file.write_bytes(broken)
        other = VoiceWindow(app)
        pump(0.15)
        other.tabs["Meeting"].clicked()
        assert other.mode == "Dictate" and other.meetings.problem and file.read_bytes() == broken
        other.close()
        pump(0.15)
        file.rename(root / "preserved-broken-example")
        w = VoiceWindow(app)
        w.choose("Meeting")
        assert w.mode == "Meeting"
        state = w.meetings
        put(w.draft, "Starting draft.")
        assert state.flush()
        folder = audio.new_recording("Meeting")
        path = folder / "Microphone.wav"
        # The surviving microphone must remain usable beside a damaged track.
        (folder / "Computer.wav").write_bytes(b"interrupted" * 12)
        with wave.open(str(path), "wb") as clip:
            clip.setparams((1, 2, audio.RATE, 0, "NONE", ""))
            clip.writeframes(b"\x00\x08" * audio.RATE * 2)
        original = state.store.save

        def fail_commit(*args, **kwargs):
            if kwargs.get("job"):
                raise sqlite3.OperationalError("disk full")
            return original(*args, **kwargs)

        def wait_for_failure():
            deadline = time.monotonic() + 5
            while not state.retry and time.monotonic() < deadline:
                pump(0.08)
            assert state.retry and state.completed and w.work_button.get_visible()
            assert w.work_button.get_label() == "Retry save"
            assert state.store.jobs()[-1]["state"] == "running"

        with patch.object(audio, "recognize", return_value="[00:00 · Microphone] Test result.") as asr:
            with patch.object(state.store, "save", side_effect=fail_commit):
                state.attach(folder)
                wait_for_failure()
                assert read(w.draft) == "Starting draft."
                pump(0.24)
                save_window(w, output / "Retry-save.png")
                put(w.draft, "Keep this correction.")
            w.work_button.clicked()
            pump(0.2)
            assert asr.call_count == 1 and state.job is None and not state.retry
            assert set(asr.call_args.args[0]) == {audio.MIC}
            assert "Computer unreadable" in state.store.jobs()[0]["message"]
            saved = state.store.read(state.key)["text"]
            assert saved.count("Test result.") == 1 and "Keep this correction." in saved
            assert saved == read(w.draft)
            with patch.object(state.store, "save", side_effect=fail_commit):
                state.attach(folder)
                wait_for_failure()
            os.utime(path, ns=(0, 5))
            w.work_button.clicked()
            pump(0.12)
            assert state.store.jobs()[-1]["state"] == "failed"
            assert state.store.read(state.key)["text"] == saved and asr.call_count == 2
        job = state.attach(folder, recording=True)
        with patch.object(state.store, "state", side_effect=sqlite3.OperationalError("full")):
            state.captured(job, False)
            assert state.retry
        w.work_button.clicked()
        pump(0.10)
        assert state.store.jobs()[-1]["state"] == "saved" and not state.retry
        check_history(w, output, pump, save_window)
        w.close()
        pump(0.18)
    print("Verified one meeting owner, damaged database isolation, save retry and changed audio refusal.")
    from tests import retention_ui, setup_ui

    retention_ui.check(app, pump, output, save_window)
    setup_ui.check(app, pump, output, save_window)


def check_history(w, output, pump, save_window):
    state = w.meetings
    store = state.store
    key = state.key
    good = store.read(key)
    assert store.save(key, dict(good, memo="Will be damaged."), "Damaged entry")
    previous = store.history(key)
    with store.session() as db:
        db.execute("UPDATE revisions SET data=? WHERE id=?", (b"broken", previous[0]["id"]))
    assert not state.load(key)
    w.choose("Dictate")
    assert w.draft.get_editable()
    w.choose("Meeting")
    assert w.mode == "Meeting" and state.recovery
    assert not w.draft.get_editable() and not w.mic.get_sensitive()
    assert w.projects_button.get_sensitive() and not w.file_button.get_sensitive()
    assert store.history(key) == previous
    errors = []

    def pick():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Meeting projects":
                try:
                    pages = next(
                        c for c in dlg.get_content_area().get_children() if isinstance(c, Gtk.Notebook)
                    )
                    assert pages.get_current_page() == 4
                    save_window(dlg, output / "Recover-project.png")
                    pane = pages.get_nth_page(4).get_children()[0].get_children()[0]
                    scroll, restore = pane.get_children()
                    listing = scroll.get_child().get_child()
                    deadline = time.monotonic() + 3
                    while not listing.get_children() and time.monotonic() < deadline:
                        pump(0.05)
                    assert not restore.get_sensitive()
                    listing.select_row(listing.get_children()[1])
                    assert not restore.get_sensitive()
                    while not restore.get_sensitive() and time.monotonic() < deadline:
                        pump(0.05)
                    assert restore.get_sensitive()
                    restore.clicked()
                except Exception as exc:
                    errors.append(exc)
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False
        return True

    with patch.object(meeting_view, "confirm", return_value=True) as review:
        GLib.timeout_add(240, pick)
        w.projects_button.clicked()
        if errors:
            raise errors[0]
        review.assert_called_once()
    assert store.history(key)[1:] == previous and store.read(key) == good
    assert not state.recovery and read(w.draft) == good["text"] and w.draft.get_editable()
    assert w.mic.get_sensitive() and w.file_button.get_sensitive()
    pump(0.12)
    print("Verified explicit restoration of a readable revision while retaining damaged history.")
