"""Find and replay an untranscribed class, then a different archived lecture."""

import json
import threading
import time
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import archive, audio, bookmark_names, paths, projects, research_view
from codi_voice.ui_parts import read
from codi_voice.window import VoiceWindow
from tests.access_ui import children, fits
from tests.test_backup import take


def check(app, output, pump, activate, save):
    def until(done):
        deadline = time.monotonic() + 6
        while not done() and time.monotonic() < deadline:
            pump(0.035)
        assert done(), "Timed out in passage search."

    def find_dialog(title):
        return next(
            (
                x
                for x in Gtk.Window.list_toplevels()
                if isinstance(x, Gtk.Dialog) and x.get_title() == title and x.get_visible()
            ),
            None,
        )

    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    store = w.meetings.store
    old = store.new("Machine learning · Lecture 3")
    old_tracks = take(store, old, {audio.MIC: b"\x05\x07"}, seconds=45)
    old_dir = old_tracks[audio.MIC].parent
    timestamp = time.time() - 28 * 86400
    archive.write(old_dir, dict(archive.metadata(old_dir), created=timestamp))
    paths.write_private(old_dir / "bookmarks.json", "[24.7]")
    bookmark_names.rename(old_dir, bookmark_names.read(old_dir)[0][0], "Neural networks")
    text = "\n".join(f"Reading {i}." for i in range(5000))
    text += "\n[00:23 · Professor (Speaker 1) · Microphone] Neural networks learn by adjusting weights during training."
    text += "\n" + "\n".join(f"Reminder {i}." for i in range(1368))
    doc = projects.append_transcript(projects.blank(), text, old_tracks)
    doc["memo"] = "Private notebook"
    store.save(old, doc)
    recent = store.new("Lab discussion")
    tracks = take(store, recent, {audio.MIC: b"\x05\x07", audio.PLAYBACK: b"\x0c\x03"}, seconds=40)
    folder = tracks[audio.MIC].parent
    paths.write_private(folder / "bookmarks.json", json.dumps([{"Microphone": 22.5, "Computer": 19.75}]))
    job = store.jobs(recent)[0]
    store.state(job["id"], "failed", "Test failure")
    assert w.meetings.load(recent)
    w.close()
    pump()
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    assert w.meetings.key == recent and not read(w.draft)
    failures = []
    calls = []
    ended = threading.Event()

    def listen(path, start, stop, progress, *, seconds, device, expected):
        assert expected == projects.fingerprint(path)
        calls.append((path, start))
        if stop.wait(5):
            ended.set()

    def library():
        dlg = find_dialog("Meeting projects")
        if not dlg:
            return True
        try:
            fits(dlg)
            save(dlg, output / "Passage-entry.png")
            next(
                b for b in children(dlg) if isinstance(b, Gtk.Button) and b.get_label() == "Find passage"
            ).clicked()
        except Exception as e:
            failures.append(e)
            dlg.response(Gtk.ResponseType.CANCEL)
        return False

    def name():
        dlg = find_dialog("Name bookmark")
        if not dlg:
            return True
        try:
            fits(dlg)
            next(x for x in children(dlg) if isinstance(x, Gtk.Entry)).set_text("Neural networks · lab")
            pump(0.08)
            save(dlg, output / "Bookmark-name.png")
            dlg.response(Gtk.ResponseType.OK)
        except Exception as e:
            failures.append(e)
            dlg.response(Gtk.ResponseType.CANCEL)
        return False

    old_open = research_view.Browser.open

    def opening(ui):
        def drive():
            try:
                until(lambda: len(ui.pages.items) == 3 and ui.hit)
                ui.listing.select_row(ui.listing.get_children()[1])
                assert ui.hit.source == audio.PLAYBACK and not ui.hit.quote and ui.hit.at == 19.75
                assert ui.edit.get_visible()
                ui.here.clicked()
                until(lambda: len(calls) == 1)
                assert calls[0] == (tracks[audio.PLAYBACK], 19.75)
                ui.listing.select_row(ui.listing.get_children()[0])
                until(ended.is_set)
                ended.clear()
                GLib.timeout_add(160, name)
                ui.edit.clicked()
                until(lambda: ui.hit and ui.hit.mark.label == "Neural networks · lab")
                assert ui.hit.at == 22.5
                pump(0.13)
                fits(ui.dlg)
                save(ui.dlg, output / "Audio-only.png")
                ui.query.set_text("neural networks")
                assert not ui.hit and not ui.ok.is_sensitive()
                until(lambda: len(ui.pages.items) == 4)
                ui.only.set_active(True)
                until(lambda: len(ui.pages.items) == 3)
                ui.listing.select_row(ui.listing.get_children()[2])
                assert ui.hit.project == old and ui.hit.at == 24.7 and "weights" in read(ui.preview)
                assert "Private notebook" not in read(ui.preview)
                ui.context.clicked()
                until(lambda: len(calls) == 2)
                assert calls[1] == (old_tracks[audio.MIC], 18.7)
                pump(0.12)
                fits(ui.dlg)
                save(ui.dlg, output / "Find-passage.png")
                ui.query.set_text("missing-statement")
                until(ended.is_set)
                until(lambda: not ui.lookup.current)
                assert not ui.hit and not ui.ok.get_sensitive()
                ui.only.set_active(False)
                ui.query.set_text("training")
                until(lambda: len(ui.pages.items) == 2)
                ui.listing.select_row(ui.listing.get_children()[-1])
                assert not ui.hit.mark and ui.hit.position == "00:23" and ui.hit.project == old
                ui.dlg.response(Gtk.ResponseType.OK)
            except Exception as exc:
                failures.append(exc)
                ui.dlg.response(Gtk.ResponseType.CANCEL)
            return False

        GLib.timeout_add(190, drive)
        return old_open(ui)

    with (
        patch.object(research_view.Browser, "open", opening),
        patch.object(audio, "play", side_effect=listen),
    ):
        GLib.timeout_add(240, library)
        w.projects_button.clicked()
    if failures:
        raise failures[0]
    assert w.meetings.key == old and w.finder.revealed
    assert w.meetings.current() == doc
    pump(0.57)
    buf = w.draft.get_buffer()
    cursor = buf.get_iter_at_mark(buf.get_insert())
    assert not buf.get_has_selection() and cursor.get_offset() == doc["links"][0]["offset"]
    location = w.draft.get_iter_location(cursor)
    area = w.draft.get_visible_rect()
    save(w, output / "Open-passage.png")
    assert area.y <= location.y <= area.y + area.height, (area.y, location.y, area.height)
    print(
        "Verified two bookmark clocks after failed transcription, naming, exact audio, search, Stop and reopening a lecture four weeks later."
    )
    w.close()
    pump()
