"""Check slow searches, paging and a failed commit on a private GTK display."""

import json
import threading
import time
import wave
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import audio, evidence, meeting_view, paths, projects
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow
from tests.access_ui import children, fits


def seed(store):
    key = store.new("Research planning")
    folder = audio.new_recording("Meeting")
    recording = folder / "Microphone.wav"
    with wave.open(str(recording), "wb") as wav:
        wav.setparams((1, 2, audio.RATE, 0, "NONE", ""))
        wav.writeframes(bytes(audio.RATE * 2 * 90))
    store.attach(key, folder, {}, state="done")
    second = audio.new_recording("Meeting")
    take = second / recording.name
    paths.write_private(second / "bookmarks.json", json.dumps(list(range(1, 73))))
    take.write_bytes(recording.read_bytes())
    store.attach(key, second, {}, state="done")
    lines = [f"[{audio.stamp(n % 89)} · Speaker 1 · Microphone] Please check page {n}." for n in range(242)]
    lines[120] = (
        lines[120][:-1] + " and confirm the final revisions before sending the approved copy for printing."
    )
    text = "\n\n".join(lines)
    doc = projects.append_transcript(projects.blank(), "\n\n".join(lines[:89]), {audio.MIC: recording})
    doc = projects.append_transcript(doc, "\n\n".join(lines[89:]), {audio.MIC: take})
    sample = projects.pack(
        projects.append_transcript(projects.blank(), "\n\n".join([text] * 7), {audio.MIC: recording})
    )
    with store.session() as db:
        for n in range(130):
            title = "Classroom " + str(n)
            token = f"sample{n}"
            db.execute("INSERT INTO projects VALUES (?,?,?,NULL)", (token, title, n))
            row = db.execute(
                "INSERT INTO revisions(project,created,reason,data) VALUES (?,?,?,?)",
                (token, n, "Class", sample),
            )
            db.execute("UPDATE projects SET latest=? WHERE id=?", (row.lastrowid, token))
        for n in range(86):
            db.execute(
                "INSERT INTO revisions(project,created,reason,data) VALUES (?,?,?,?)",
                (
                    key,
                    n,
                    "Correction",
                    projects.pack(dict(projects.blank(), memo="Earlier text " + str(n))),
                ),
            )
    store.save(key, doc, "Research session")
    return key, doc


def check(app, output, pump, activate, save):
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    state = w.meetings
    store = state.store
    current, original = seed(store)
    state.load(current)
    pump()
    search = store.list
    started = threading.Event()
    stopped = threading.Event()
    failures = []
    commits = []
    old_save = store.save
    heard = []
    ended = threading.Event()

    def listen(path, offset, stop, progress, *, expected, **kwargs):
        heard.append((path, offset, expected))
        if stop.wait(3):
            ended.set()

    def slow(query="", *, stop=None):
        assert threading.current_thread() is not threading.main_thread()
        if query == "delayed":
            started.set()
            if stop.wait(4):
                stopped.set()
            yield dict(title="Stale project", updated=1, id="old")
        elif query == "offline":
            raise OSError("Sample error")
        else:
            yield from search(query, stop=stop)

    def fault(*args, **kwargs):
        if kwargs.get("title"):
            commits.append(args)
            if len(commits) == 1:
                raise OSError("Simulated disk error")
        return old_save(*args, **kwargs)

    def until(condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            pump(0.03)
        assert condition(), "Browser did not reach expected state"

    def widget(parent, kind):
        return next(x for x in children(parent) if isinstance(x, kind))

    def page_next(page):
        bar = next(x for x in children(page) if x.get_name() == "page-buttons")
        forward = bar.get_children()[-1]
        assert forward.get_mapped() and forward.is_sensitive()
        forward.clicked()
        pump(0.13)

    def drive():
        dlg = next(
            d
            for d in Gtk.Window.list_toplevels()
            if isinstance(d, Gtk.Dialog) and d.get_title() == "Meeting projects"
        )
        try:
            pages = widget(dlg, Gtk.Notebook)
            ok = dlg.get_widget_for_response(Gtk.ResponseType.OK)
            projects_page, notes, review, tracks, history = [pages.get_nth_page(n) for n in range(5)]
            listing = widget(projects_page, Gtk.ListBox)
            query = widget(projects_page, Gtk.SearchEntry)
            delete = next(
                x
                for x in children(projects_page)
                if isinstance(x, Gtk.Button) and x.get_label() == "Delete"
            )
            until(lambda: len(listing.get_children()) == 48)
            pump(0.12)
            assert listing.get_selected_row().key == current
            assert not review.get_children()
            page_next(projects_page)
            assert listing.get_selected_row().key != current and len(listing.get_children()) == 48
            save(dlg, output / "Library.png")
            query.set_text("delayed")
            assert not ok.get_sensitive() and not delete.get_sensitive() and not listing.get_selected_row()
            until(started.is_set)
            query.set_text("Classroom 117")
            until(lambda: stopped.is_set() and len(listing.get_children()) == 1)
            assert listing.get_selected_row().key == "sample117" and delete.get_sensitive()
            query.set_text("offline")
            pump(0.4)
            assert not delete.get_sensitive() and not ok.get_sensitive()
            query.set_text("no such words")
            ticks = []
            timer = GLib.timeout_add(25, lambda: ticks.append(time.monotonic()) or True)
            pump(0.28)
            pages.set_current_page(1)
            pump(0.8)
            GLib.source_remove(timer)
            assert ok.get_sensitive() and len(ticks) > 15
            print(
                "Search canceled stale results and permitted page changes during 130 full transcript scans.",
                flush=True,
            )
            name = widget(notes, Gtk.Entry)
            memo = widget(notes, Gtk.TextView)
            name.set_text("Updated title")
            put(memo, "An important edit")
            pages.set_current_page(2)
            pump(0.24)
            table = widget(review, Gtk.TreeView)
            assert len(table.get_model()) == 120
            page_next(review)
            assert "page 120 " in table.get_model()[0][2]
            table.get_selection().select_path(0)

            def inspect():
                dialog = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == "Review quotation")
                try:
                    assert read(widget(dialog, Gtk.TextView)).endswith("copy for printing.")
                    target = original["links"][120]
                    assert target["time"] == original["links"][31]["time"]
                    assert target["path"] != original["links"][31]["path"]
                    assert any(
                        isinstance(x, Gtk.Label) and Path(target["path"]).parent.name in x.get_text()
                        for x in children(dialog)
                    )
                    fits(dialog)
                    save(dialog, output / "Quotation.png")
                    next(
                        b
                        for b in children(dialog)
                        if isinstance(b, Gtk.Button) and b.get_label() == "Play excerpt"
                    ).clicked()
                    until(lambda: bool(heard))
                    assert heard == [(Path(target["path"]), 29, target["file"])]
                except Exception as exc:
                    failures.append(exc)
                finally:
                    dialog.response(Gtk.ResponseType.CLOSE)
                return False

            GLib.timeout_add(220, inspect)
            with patch.object(audio, "play", side_effect=listen):
                next(
                    b
                    for b in children(review)
                    if isinstance(b, Gtk.Button) and b.get_label() == "View source"
                ).clicked()
                until(ended.is_set)
            assert not failures, failures
            assert read(memo) == "An important edit" and table.get_selection().count_selected_rows() == 1
            print(
                "Full quotation played the second of two matching timestamps and stopped on return.",
                flush=True,
            )
            widget(review, Gtk.ComboBoxText).set_active(2)
            next(
                b for b in children(review) if isinstance(b, Gtk.Button) and b.get_label() == "Apply"
            ).clicked()
            page_next(review)
            assert len(table.get_model()) == 2
            fits(dlg)
            pages.set_current_page(3)
            clips = widget(tracks, Gtk.ListBox)
            until(lambda: len(clips.get_children()) == 48)
            pump(0.08)
            page_next(tracks)
            assert len(clips.get_children()) == 26 and clips.get_children()[0].key[0]["bookmark"] == 48
            link, at, seconds = clips.get_children()[0].key
            assert link["path"] == original["links"][120]["path"] and at == 42 and seconds == 24
            with patch.object(audio, "play") as played:
                bad = dict(link, file=[0, 0, 0])
                meeting_view.finish_library(w, state, ["play", bad, at, seconds])
                played.assert_not_called()
            pages.set_current_page(4)
            revisions = widget(history, Gtk.ListBox)
            restore = next(
                b
                for b in children(history)
                if isinstance(b, Gtk.Button) and b.get_label() == "Restore revision"
            )
            preview = widget(history, Gtk.TextView)
            until(lambda: len(revisions.get_children()) == 48 and restore.get_sensitive())
            wait = threading.Event()
            ready = threading.Event()
            previous_read = store.read

            def delayed_read(key, revision):
                assert threading.current_thread() is not threading.main_thread()
                if not ready.is_set():
                    ready.set()
                    wait.wait(3)
                return previous_read(key, revision)

            with patch.object(store, "read", delayed_read):
                revisions.select_row(revisions.get_children()[1])
                until(ready.is_set)
                assert not restore.get_sensitive()
                revisions.select_row(revisions.get_children()[2])
                assert not restore.get_sensitive() and "Opening revision" in read(preview)
                wait.set()
                until(restore.get_sensitive)
                assert read(preview) == "Earlier text 84"
            page_next(history)
            until(restore.get_sensitive)
            assert "Earlier text 38" in read(preview)
            fits(dlg)
            pages.set_current_page(1)

            def retry():
                try:
                    assert len(commits) == 1 and name.get_text() == "Updated title"
                    assert read(memo) == "An important edit"
                    assert store.title(current) == "Research planning" and store.read(current) == original
                    assert state.current() == original
                    save(dlg, output / "Library-retry.png")
                    fits(dlg)
                    dlg.response(Gtk.ResponseType.OK)
                except Exception as exc:
                    failures.append(exc)
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False

            GLib.timeout_add(180, retry)
            dlg.response(Gtk.ResponseType.OK)
        except Exception as exc:
            failures.append(exc)
            dlg.response(Gtk.ResponseType.CANCEL)
        return False

    with patch.object(store, "list", slow), patch.object(store, "save", fault):
        GLib.timeout_add(240, drive)
        w.projects_button.clicked()
    if failures:
        raise failures[0]
    assert len(commits) == 2 and not state.open_dialog
    updated = store.read(current)
    assert store.title(current) == "Updated title"
    assert updated["memo"] == "An important edit" and "page 120 " in updated["notes"]
    assert evidence.verified(updated) and len(updated["evidence"]) == 1
    assert updated["evidence"][0]["uid"] == original["links"][120]["id"]
    assert len(store.history(current)) == 88
    print("Library paging, one failed save, retry and exact quotation link verified.", flush=True)
    w.close()
    pump()
