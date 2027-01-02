"""Exercise Stop, restart, late save failure and review of combined notes."""

import json
import sqlite3
import threading
import time
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import engine, evidence, projects
from codi_voice.ui_parts import read
from codi_voice.window import VoiceWindow
from tests.access_ui import children, fits


def check(app, output, pump, activate, save):
    def until(done):
        deadline = time.monotonic() + 6
        while not done() and time.monotonic() < deadline:
            pump(0.04)
        assert done(), "Expected note review did not complete."

    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    body = "[00:02 · David (Speaker 1) · Microphone] I will bring the cameras on Friday. We voted against rescheduling."
    body += "\n[00:05 · Morgan (Speaker 2) · Microphone] Who will collect the votes?"
    # Exercise separate batches without using a real audio file.
    text = body + "\n" + "\n".join(["An observation about the next class schedule."] * 280)
    store = w.meetings.store
    current = store.new("Friday planning")
    doc = projects.append_transcript(projects.blank(), text, {"Microphone": store.root / "Microphone.wav"})
    doc["memo"] = "Private observations"
    rows = list(evidence.passages(text, doc["links"]))
    doc["notes"], doc["evidence"] = evidence.reviewed(rows, {evidence.key(rows[0]): "Key points"})
    assert evidence.verified(doc)
    store.save(current, doc)
    assert w.meetings.load(current)
    chunks = len(list(evidence.batches(rows)))
    assert chunks >= 2
    gate = threading.Event()
    events = []

    def local(*args, **kwargs):
        events.append("call")
        if len(events) == 2:
            gate.set()
            if args[1].wait(5):
                raise engine.Cancelled()
        return json.dumps({"items": []})

    with patch.object(w.backend, "complete", side_effect=local):
        w.primary.clicked()
        until(gate.is_set)
        assert w.busy and store.note_status(current) == 1
        w.abort()
        until(lambda: not w.busy)
    assert (
        store.read(current) == doc and w.meetings.notes_pending and w.primary.get_label() == "Resume notes"
    )
    w.close()
    pump()
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    state = w.meetings
    store = state.store
    assert state.key == current and state.notes_pending and w.primary.get_label() == "Resume notes"
    assert read(w.result) == doc["notes"]
    pump()
    save(w, output / "Resume-notes.png")

    def decide(action):
        failures = []
        shown = []

        def visit():
            for dlg in Gtk.Window.list_toplevels():
                if not isinstance(dlg, Gtk.Dialog) or dlg.get_title() != "Review new notes":
                    continue
                shown.append(True)
                try:
                    ok = dlg.get_widget_for_response(Gtk.ResponseType.OK)
                    replace = next(x for x in children(dlg) if x.get_name() == "replace-notes")
                    tabs = next(x for x in children(dlg) if isinstance(x, Gtk.Notebook))
                    assert not replace.get_active()
                    preview, old = [
                        next(x for x in children(tabs.get_nth_page(n)) if isinstance(x, Gtk.TextView))
                        for n in range(2)
                    ]
                    assert read(old) == read(w.result) and "Key points" in read(old)
                    if action in ("replace", "cancel"):
                        assert not ok.get_sensitive()
                    else:
                        assert "Who will collect" in read(preview) and "cameras" not in read(preview)
                        assert ok.get_sensitive()
                    pump(0.11)
                    fits(dlg)
                    if action == "add":
                        save(dlg, output / "Note-additions.png")
                    tabs.set_current_page(1)
                    replace.set_active(True)
                    pump(0.12)
                    assert tabs.get_current_page() == 0 and "Action items" in read(preview)
                    assert ok.get_label() == "Replace notes" and ok.get_sensitive()
                    fits(dlg)
                    if action == "replace":
                        save(dlg, output / "Note-replace.png")
                    elif action == "add":
                        replace.set_active(False)
                    dlg.response(Gtk.ResponseType.CANCEL if action == "cancel" else Gtk.ResponseType.OK)
                except Exception as exc:
                    failures.append(exc)
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False
            return True

        timer = GLib.timeout_add(180, visit)
        w.primary.clicked()
        try:
            until(lambda: not w.busy and not state.open_dialog)
        finally:
            if not shown:
                GLib.source_remove(timer)
        if failures:
            raise failures[0]
        assert shown
        pump(0.12)

    original = store.save

    def full(*args, **kwargs):
        if kwargs.get("note_revision"):
            raise sqlite3.OperationalError("synthetic storage error")
        return original(*args, **kwargs)

    with (
        patch.object(w.backend, "complete", side_effect=local),
        patch.object(store, "save", side_effect=full),
    ):
        decide("add")
    assert len(events) == chunks + 1 and w.primary.get_label() == "Resume notes"
    assert store.read(current) == doc == state.current()
    assert store.note_status(current) == chunks
    with patch.object(w.backend, "complete") as model:
        decide("add")
        model.assert_not_called()
    updated = store.read(current)
    assert len(store.history(current)) == 2 and updated == state.current() and evidence.verified(updated)
    assert updated["memo"] == doc["memo"] and len(updated["evidence"]) == 3
    assert "Key points" in updated["notes"] and "Action items" not in updated["notes"]
    assert (
        not state.notes_pending and not store.note_status(current) and w.primary.get_label() == "Make notes"
    )
    assert updated["evidence"][0]["uid"] == updated["evidence"][1]["uid"]
    print("Verified Stop, reopen, retry without duplicate inference and additive quotation review.")
    with patch.object(w.backend, "complete", side_effect=local):
        decide("cancel")
        assert state.current() == updated and len(store.history(current)) == 2 and not state.notes_pending
        decide("replace")
    changed = store.read(current)
    assert len(store.history(current)) == 3 and evidence.verified(changed)
    assert "Action items" in read(w.result) and "Key points" not in changed["notes"]
    assert changed["memo"] == doc["memo"] and changed["links"] == doc["links"]
    assert store.read(current, store.history(current)[1]["id"]) == updated
    print("Verified explicit note replacement, Cancel and earlier manual categories in history.")
    w.close()
    pump()
