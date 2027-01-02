"""Re-run a two-track take and keep the corrected original independently usable."""

import json
import os
import shutil
import threading
import time
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import (
    archive,
    audio,
    bookmark_names,
    cohere_asr,
    paths,
    projects,
    recording_view,
    research,
    research_view,
)
from codi_voice.ui_parts import read
from codi_voice.window import VoiceWindow
from tests.access_ui import children, fits
from tests.test_backup import populate


def check(app, output, pump, activate, save):
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    state = w.meetings
    store = state.store
    key, doc = populate(store)
    assert state.load(key)
    history = store.history(key)
    folder = Path(doc["links"][0]["path"]).parent
    bookmark_names.rename(folder, bookmark_names.read(folder)[0][0], "Research notes")
    errors = []
    seen = []
    started = threading.Event()
    release = threading.Event()

    def until(done):
        deadline = time.monotonic() + 6
        while not done() and time.monotonic() < deadline:
            pump(0.04)
        assert done(), "Expected review did not complete."

    def process(tracks, token, *_, **options):
        assert options["meeting_engine"] == "cohere"
        assert set(tracks) == {audio.MIC, audio.PLAYBACK}
        assert options["speaker_count"] == 2 and options["label_speakers"]
        assert tracks[audio.MIC].parent == folder
        started.set()
        assert release.wait(4)
        options["report"]("Cohere Transcribe 2 GPU")
        return (
            "[00:01 · Speaker 1 · Microphone] A new reading.\n[00:02 · Speaker 2 · Computer] Another line."
        )

    def drive(title, run):
        def visit():
            for dlg in Gtk.Window.list_toplevels():
                if isinstance(dlg, Gtk.Dialog) and dlg.get_visible() and dlg.get_title() == title:
                    try:
                        fits(dlg)
                        run(dlg)
                    except Exception as exc:
                        errors.append(exc)
                        dlg.response(Gtk.ResponseType.CANCEL)
                    return False
            return True

        GLib.timeout_add(240, visit)

    def select_model(dlg, accept):
        seen.append(bool(accept))
        name = next(t for t in children(dlg) if isinstance(t, Gtk.Entry))
        model, count = [t for t in children(dlg) if isinstance(t, Gtk.ComboBoxText)]
        assert model.set_active_id("cohere")
        assert "Cohere" in name.get_text()
        count.set_active(2)
        name.set_text("New reading · neural networks")
        model.set_active_id("small")
        model.set_active_id("cohere")
        assert name.get_text() == "New reading · neural networks"
        pump(0.15)
        fits(dlg)
        save(dlg, output / "New-transcript.png")
        dlg.response(Gtk.ResponseType.OK if accept else Gtk.ResponseType.CANCEL)

    def library(dlg):
        listing = next(x for x in children(dlg) if isinstance(x, Gtk.ListBox))
        item = next(r for r in listing.get_children() if r.directory == folder)
        listing.select_row(item)
        drive("New transcript", lambda d: select_model(d, False))
        GLib.timeout_add(800, lambda: dlg.response(Gtk.ResponseType.CANCEL))
        dlg.response(101)

    def browser(dlg):
        ui = next(x for x in children(dlg) if isinstance(x, Gtk.ListBox))
        until(lambda: bool(ui.get_selected_row()))
        r = ui.get_selected_row()
        assert r.key.mark.label == "Research notes"
        drive("New transcript", lambda d: select_model(d, True))
        dlg.response(101)

    with (
        patch.object(cohere_asr, "installed", return_value=True),
        patch.object(audio, "recognize", side_effect=process) as worker,
    ):
        drive("Recordings", library)
        recording_view.recordings(w)
        if errors:
            raise errors[0]
        assert not worker.called and len(list(store.list())) == 1 and store.active() == key
        drive("Find passage", browser)
        research_view.find(w, "Research notes")
        if errors:
            raise errors[0]
        until(started.is_set)
        new = state.key
        assert key != new and not read(w.draft) and store.title(new) == "New reading · neural networks"
        assert store.read(key) == doc and store.history(key) == history
        assert w.options["meeting_engine"] == "auto"
        release.set()
        until(lambda: not state.job)
        assert worker.call_count == 1
    assert seen == [False, True]
    [job] = store.jobs(new)
    assert job["state"] == "done" and json.loads(job["options"])["meeting_engine"] == "cohere"
    updated = store.read(new)
    assert updated == state.current() and "new reading" in updated["text"] and not updated["memo"]
    assert {p["path"] for p in updated["links"]} == {p["path"] for p in doc["links"][:2]}
    assert not {p["id"] for p in updated["links"]}.intersection(p["id"] for p in doc["links"])
    assert state.load(key) and state.current() == doc and store.history(key) == history
    assert projects.resolve_link(doc["links"][0]) and projects.resolve_link(updated["links"][0])
    print(
        "Verified reviewed model selection, cancellation, untouched corrections, two clocks, identical sources and independent text."
    )
    if qa := os.getenv("CODI_TEST_COHERE_FIXTURES"):
        real_worker(
            w, Path(qa), Path(os.environ["CODI_TEST_LOCAL_MODEL"]), drive, errors, pump, save, output
        )
    w.close()
    pump()


def real_worker(w, qa, install, drive, errors, pump, save, output):
    """Only known synthetic lab fixtures. No user capture or real history."""

    def until(done):
        deadline = time.monotonic() + 75
        while not done() and time.monotonic() < deadline:
            pump(0.05)
        assert done(), "Timed out in live transcription check."

    status = w.meetings
    store = status.store
    original = store.new("Desktop test")
    folder = audio.new_recording("Meeting")
    devices = {audio.MIC: "classroom.wav", audio.PLAYBACK: "conference.wav"}
    with archive.capturing(folder, devices):
        for k, name in devices.items():
            shutil.copyfile(qa / name, folder / (k + ".wav"))
        paths.write_private(
            folder / "bookmarks.json", json.dumps([{audio.MIC: 24.75, audio.PLAYBACK: 21.25}])
        )
    store.attach(original, folder, {}, state="done")
    bookmark_names.rename(folder, bookmark_names.read(folder)[0][0], "Two clocks")
    doc = dict(projects.blank(), memo="Keep these corrections", text="Reviewed manually")
    store.save(original, doc)
    assert status.load(original)

    def accept(dlg):
        model, count = [t for t in children(dlg) if isinstance(t, Gtk.ComboBoxText)]
        assert model.set_active_id("cohere")
        count.set_active(0)
        next(
            t for t in children(dlg) if isinstance(t, Gtk.CheckButton) and t.get_label() == "Label speakers"
        ).set_active(True)
        dlg.response(Gtk.ResponseType.OK)

    def pick(dlg):
        listing = next(t for t in children(dlg) if isinstance(t, Gtk.ListBox))
        item = next(r for r in listing.get_children() if r.directory == folder)
        listing.select_row(item)
        drive("New transcript", accept)
        dlg.response(101)

    start = threading.Event()
    original_command = cohere_asr.command

    def command(device):
        result = original_command(device)
        start.set()
        return result

    with (
        patch.object(paths, "TOOLS", install / "engines"),
        patch.object(paths, "MODELS", install / "models"),
        patch.object(paths, "NEMO", install / "engines/nemo/nemo-speech"),
        patch.object(paths, "NEMOTRON", install / "models" / paths.NEMOTRON.name),
        patch.object(cohere_asr, "command", side_effect=command) as launch,
    ):
        assert cohere_asr.available()
        w.choose("Dictate")
        drive("Recordings", pick)
        recording_view.recordings(w)
        if errors:
            raise errors[0]
        key = status.key
        assert key != original and w.mode == "Meeting" and key == store.active()
        until(start.is_set)
        pump(0.33)
        assert status.job
        w.work_button.clicked()
        until(lambda: not status.job)
        assert store.jobs(key)[0]["state"] == "paused"
        assert not store.read(key)["text"]
        assert store.read(original) == doc
        w.work_button.clicked()
        until(lambda: bool(status.job))
        until(lambda: not status.job)
        [job] = store.jobs(key)
        assert job["state"] == "done" and "Cohere Transcribe 2 GPU" in job["message"].split(" · "), job[
            "message"
        ]
        assert launch.call_count == 3
    updated = store.read(key)
    assert updated == status.current()
    tracks = projects.tracks_for(job)
    assert {x["source"] for x in updated["links"]} == set(devices)
    assert all(projects.resolve_link(x) == tracks[x["source"]] for x in updated["links"])
    assert store.read(original) == doc
    matches = research.search(store, "Two clocks", bookmarks_only=True).hits
    assert len(matches) == 4 and {hit.at for hit in matches} == {24.75, 21.25}
    pump(0.35)
    save(w, output / "Live-recognition.png")
    print(
        "Verified real Vulkan worker interruption, two-track recovery and",
        len(updated["links"]),
        "saved lines.",
        job["message"],
    )
