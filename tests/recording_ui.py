"""Exercise archive and recovery controls with generated WAVs on the QA display."""

from __future__ import annotations

import threading
import time
import wave
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import audio, bridge, desktop, engine, evidence, meeting_view, paths, projects, speakers
from codi_voice.recording_view import Player
from codi_voice.ui_parts import read


def find_in_meeting(w, output, pump, save_window):
    original = read(w.draft)
    finder = w.finder
    assert w.find_button.get_sensitive() and not finder.active()
    w.find_button.clicked()
    finder.entry.set_text("MoRGan")
    pump()
    assert finder.active() and finder.count.get_text() == "1 of 2"
    finder.previous.clicked()
    assert finder.count.get_text() == "2 of 2"
    buf = w.draft.get_buffer()
    i = buf.get_iter_at_offset(original.rindex("Morgan"))
    assert i.has_tag(finder.tag) and i.has_tag(w.names.tag) and not buf.get_has_selection()
    assert not w.notes
    pump()
    save_window(w, output / "Find.png")
    finder.next.clicked()
    assert finder.count.get_text() == "1 of 2" and not i.has_tag(finder.tag)
    finder.entry.set_text(".*")
    pump()
    assert finder.count.get_text() == "No matches" and not finder.next.get_sensitive()
    finder.entry.set_text("Friday")
    assert w.keypress(w, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
    assert not finder.active() and not finder.matches and not finder.pending
    assert w.keypress(w, SimpleNamespace(keyval=Gdk.KEY_f, state=Gdk.ModifierType.CONTROL_MASK))
    assert not finder.entry.get_text()
    finder.entry.set_text("alex (speaker 2)")
    pump()
    assert finder.count.get_text() == "1 of 1"
    finder.close()
    assert read(w.draft) == original
    # Only structured uncertain labels qualify. The same words in a normal
    # utterance should never be mistaken for a warning.
    extra = "\n\n[00:11 · Overlap · Recording] Overlap.\n\n[00:17 · Unlabeled · Recording] Unknown."
    buf.insert(buf.get_end_iter(), extra)
    finder.open()
    finder.unclear.clicked()
    pump()
    assert len(finder.matches) == 2 + len(
        [m for m in speakers.HEADER.finditer(original) if not m["number"]]
    )
    finder.previous.clicked()
    assert finder.matches[finder.index][0] == len(original) + extra.index("Unlabeled")
    assert w.get_size().width <= Gdk.get_default_root_window().get_width()
    save_window(w, output / "Check-speakers.png")
    finder.close()
    buf.delete(buf.get_iter_at_offset(len(original)), buf.get_end_iter())
    assert not finder.unclear.get_active() and finder.entry.get_sensitive() and read(w.draft) == original
    print("Transcript find, wrap, clear and keyboard access passed")


def check(w, output, pump, save_window):
    assert w.mode == "Meeting"
    w.clear()
    w.label_speakers.set_active(True)
    w.speaker_count.set_active(7)
    assert w.speaker_options()["speaker_count"] == 7
    w.set_busy(True)
    w.recording = True
    w.refresh()
    w.info("Listening. Saving audio in Recordings. Tap Finish when you’re done.")
    w.timer.set_text(audio.stamp(9163))
    w.level.set_fraction(0.34)
    pump()
    assert not w.library.get_sensitive()
    assert w.mic.get_label() == "Finish"
    total = w.get_window()
    root = Gdk.get_default_root_window()
    print("Recording size", total.get_width(), total.get_height(), "origin", total.get_origin())
    assert total.get_origin().y + total.get_height() <= root.get_height()
    save_window(w, output / "Recording.png")
    w.recording = False
    w.set_busy(False)
    w.system_audio.set_active(True)
    w.refresh()
    w.info("Microphone audio is saved locally in Recordings.")
    pump()
    assert w.kicker.get_text() == "MIC + COMPUTER"
    save_window(w, output / "Meeting-hybrid.png")
    assert total.get_origin().y + total.get_height() <= root.get_height()
    w.recording = True
    w.set_busy(True)
    w.refresh()
    w.info("Listening. Saving audio in Recordings. Tap Finish when you’re done.")
    w.computer_level.set_fraction(0.76)
    pump()
    assert w.computer_level.get_mapped() and w.level.get_mapped()
    assert total.get_origin().y + total.get_height() <= root.get_height()
    save_window(w, output / "Recording-dual.png")
    w.recording = False
    w.set_busy(False)
    w.system_audio.set_active(False)
    assert w.kicker.get_text() == "MICROPHONE ONLY"
    assert w.library.get_sensitive()
    assert not list(paths.RECORDINGS.iterdir())

    def write(directory, label):
        with wave.open(str(directory / (label + ".wav")), "wb") as file:
            file.setparams((1, 2, audio.RATE, 0, "NONE", "PCM"))
            file.writeframes(b"\x02\x04" * audio.RATE * 4)

    for mode in ("Chats", "Screen", "Talk", "Dictate", "Meeting"):
        folder = audio.new_recording(mode)
        write(folder, audio.MIC)
        if mode == "Meeting":
            write(folder, audio.PLAYBACK)
            (folder / "bookmarks.json").write_text(
                '[1.5,{"Microphone":2.25,"Computer":3.25},{"Computer":3.5}]'
            )
    observed = []

    def open_test():
        for diag in Gtk.Window.list_toplevels():
            if isinstance(diag, Gtk.Dialog) and diag.get_title() == "Recordings":

                def find(widget, kind):
                    if isinstance(widget, kind):
                        return widget
                    if isinstance(widget, Gtk.Container):
                        for child in widget.get_children():
                            if item := find(child, kind):
                                return item
                    return None

                listing = find(diag, Gtk.ListBox)
                observed.append(len(listing.get_children()))
                item = next(row for row in listing.get_children() if row.directory == folder)
                listing.select_row(item)
                GLib.timeout_add(150, apply, diag, find(diag, Player))
                return False
        return True

    def apply(diag, player):
        save_window(diag, output / "Recordings.png")
        for index in [0, 1]:
            player.source.set_active(index)
            menu = player.marks.get_popup().get_children()
            mic = player.source.get_active_text() == audio.MIC
            assert len(menu) == (2 if mic else 3)
            menu[1].activate()
            assert player.slider.get_value() == (2.25 if mic else 3.25)
        player.source.set_active(1)
        assert player.marks.get_visible()
        player.marks.get_popup().get_children()[0].activate()
        assert player.slider.get_value() == 1.5
        player.slider.set_value(2)
        player.play.clicked()
        GLib.timeout_add(180, finish, diag, player)
        return False

    def finish(diag, player):
        observed.append(player.play.get_label())
        player.play.clicked()
        observed.append(player.token)
        diag.response(Gtk.ResponseType.OK)
        return False

    played = []
    files = []

    def listen(path, start, stop, progress, seconds=None, device="", expected=None):
        files.append(path)
        played.append((path.name, start, seconds))
        if seconds is None:
            stop.wait(2)

    with (
        patch.object(audio, "play", side_effect=listen),
        patch.object(
            audio, "recognize", return_value="[00:01 · Speaker 1 · Microphone] Second pass."
        ) as recognize,
    ):
        GLib.timeout_add(260, open_test)
        w.library.clicked()
        pump()
        assert observed == [5, "Pause", None]
        assert played == [("Computer.wav", 2, None)]
        assert not w.busy and w.mode == "Meeting" and "Second pass." in read(w.draft)
        assert recognize.call_args.args[0] == audio.recording_tracks(folder)
        assert recognize.call_args.kwargs["speaker_count"] == 7
        assert len(recognize.call_args.args[0]) == 2
        assert w.draft.get_buffer().get_iter_at_offset(2).has_tag(w.names.time_tag)
        identity = w.names.bindings()[0]
        w.names.preview(identity)
        pump()
        assert played[-1] == ("Microphone.wav", 1, 8)
        duplicate = "[00:01 · Speaker 1 · Microphone] Another clip."
        extra = audio.new_recording("Meeting")
        write(extra, audio.MIC)
        w.received(duplicate, {audio.MIC: extra / "Microphone.wav"})
        w.choose("Talk")
        w.choose("Meeting")
        pump()
        second = w.names.bindings()[read(w.draft).index(duplicate)]
        assert second != identity
        w.names.preview(second)
        pump()
        assert files[-1] == extra / "Microphone.wav" and played[-1] == ("Microphone.wav", 1, 8)
        w.names.preview(identity)
        pump()
        assert played[-1] == ("Microphone.wav", 1, 8)
        assert files[-1] == folder / "Microphone.wav"
        buf = w.draft.get_buffer()
        buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(read(w.draft).index(duplicate)))
        assert w.names.bindings() == {0: second}
        w.clear()
        w.received(
            "[00:01 · David (Speaker 1) · Microphone] I will bring the cameras on Friday.\n\n[00:02 · Morgan (Speaker 2) · Microphone] We agreed to use the studio.",
            {audio.MIC: folder / "Microphone.wav"},
        )
        w.meetings.flush()
        key = w.meetings.key
        w.meetings.store.rename(key, "Studio plans")
        with patch.object(
            w.backend,
            "complete",
            return_value='{"items":[{"line":1,"category":"Action items"},{"line":2,"category":"Decisions"}]}',
        ):
            w.primary_action()
            pump()
        assert len(w.meetings.evidence) == 2
        old = w.meetings.evidence[-1]["uid"]
        w.meetings.memo = "Book a larger space for the next rehearsal."
        w.meetings.flush()
        w.clear()
        assert not w.notes
        w.meetings.load(key)
        pump()
        assert w.meetings.evidence[-1]["uid"] == old and "Friday" in read(w.result)
        assert "larger" in w.meetings.memo
        w.speaker_count.set_active(0)
        w.info("Tap an underlined item to hear its source. Review categories and wording.")
        pump(0.1)
        save_window(w, output / "Meeting-evidence.png")
        item = w.meetings.evidence[-1]
        pos = w.result.get_buffer().get_iter_at_offset(item["start"] + 1)
        assert pos.has_tag(w.evidence_tag)
        w.result.scroll_to_iter(pos, 0.1, True, 0, 0.4)
        pump()
        rect = w.result.get_iter_location(pos)
        x, y = w.result.buffer_to_window_coords(
            Gtk.TextWindowType.TEXT, rect.x + 1, rect.y + rect.height // 2
        )
        _, ox, oy = w.result.get_window(Gtk.TextWindowType.TEXT).get_origin()
        frame = desktop.capture()
        left, top, width, height = frame.target.bounds
        click = bridge.Point(
            "Audio evidence",
            round((ox + x - left) * 1000 / width),
            round((oy + y - top) * 1000 / height),
            "user",
        )
        count = len(played)
        desktop.reviewed_click(frame, click)
        pump()
        assert len(played) == count + 1 and files[-1] == folder / "Microphone.wav"
        assert played[-1][1] == 0
        assert len(w.meetings.store.history(key)) >= 3
        print("Reopened meeting and played the action item's supporting clip")

        def fix_category(dlg, page):
            try:
                save_window(dlg, output / "Review.png")
                _, scroll, controls = page.get_children()
                table = scroll.get_child()
                table.get_selection().select_path(0)
                select, apply = controls.get_children()[:2]
                select.set_active(0)
                apply.clicked()
            finally:
                dlg.response(Gtk.ResponseType.OK)
            return False

        def check_library():
            for dlg in Gtk.Window.list_toplevels():
                if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Meeting projects":
                    pages = next(
                        c for c in dlg.get_content_area().get_children() if isinstance(c, Gtk.Notebook)
                    )
                    assert [
                        pages.get_tab_label(pages.get_nth_page(i)).get_text()
                        for i in range(pages.get_n_pages())
                    ] == ["Projects", "Notes", "Review", "Audio", "History", "Backups"]
                    save_window(dlg, output / "Projects.png")
                    pages.set_current_page(2)
                    GLib.timeout_add(180, fix_category, dlg, pages.get_nth_page(2))
                    assert dlg.get_size().height < Gdk.get_default_root_window().get_height()
                    return False
            return True

        GLib.timeout_add(260, check_library)
        w.projects_button.clicked()
        doc = projects.Store().read(key)
        assert "Key points" in doc["notes"] and "Action items" not in doc["notes"]
        assert doc["evidence"][0]["uid"] == old
        buf.insert(buf.get_iter_at_offset(read(w.draft).index("cameras")), "new ")
        w.meetings.flush()
        assert "new cameras" in w.notes and w.meetings.evidence[0]["uid"] == old
        buf.insert(buf.get_end_iter(), " Who will sign?")
        w.meetings.flush()
        assert "Who will sign" not in w.notes
        done = []

        def filtered_choice(dlg, page):
            try:
                search, scroll, controls = page.get_children()
                table = scroll.get_child()
                assert len(table.get_model()) == 1
                assert "Who will sign" in table.get_model()[0][2]
                table.get_selection().select_path(0)
                select, apply = controls.get_children()[:2]
                select.set_active(3)
                apply.clicked()
                done.append(True)
            finally:
                dlg.response(Gtk.ResponseType.OK)
            return False

        def filtered_review():
            for dlg in Gtk.Window.list_toplevels():
                if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Meeting projects":
                    pages = next(
                        c for c in dlg.get_content_area().get_children() if isinstance(c, Gtk.Notebook)
                    )
                    pages.set_current_page(2)
                    page = pages.get_nth_page(2)
                    page.get_children()[0].set_text("who will sign")
                    GLib.timeout_add(340, filtered_choice, dlg, page)
                    return False
            return True

        GLib.timeout_add(130, filtered_review)
        w.projects_button.clicked()
        before = projects.Store().read(key)
        assert done and "Open questions" in w.notes and evidence.verified(before)
        assert len(before["evidence"]) == 3
        assert before["evidence"][1]["uid"] == before["evidence"][2]["uid"]
        assert before["evidence"][1]["span"] != before["evidence"][2]["span"]

        def reply_dialog(answer):
            for dlg in Gtk.Window.list_toplevels():
                if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "QCodex reply":
                    dlg.response(answer)
                    return False
            return True

        for answer in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.OK):
            GLib.timeout_add(115, reply_dialog, answer)
            meeting_view.assistant_reply(w, "QCodex", "Synthetic suggestion.")
            now = projects.Store().read(key)
            assert w.notes == before["notes"] == now["notes"]
            assert w.meetings.evidence == before["evidence"] == now["evidence"]
            assert ("Synthetic suggestion." in now["memo"]) == (answer == Gtk.ResponseType.OK)
        print("Filtered sentence review and separate assistant reply passed")
        test_background(w, folder, pump, key)
    w.speaker_count.set_active(0)
    w.clear()
    assert not w.names.sources
    assert len(list(paths.RECORDINGS.iterdir())) == 6
    print("Recordings browser and two-track transcription passed")


def test_background(w, folder, pump, key):
    permit = threading.Event()

    def process(tracks, token, progress, **kwargs):
        progress("Testing in background")
        if not permit.wait(3) or token.is_set():
            raise engine.Cancelled()
        return "[00:00 · Speaker 1 · Microphone] Background phrase."

    with patch.object(audio, "recognize", side_effect=process):
        w.meetings.attach(folder)
        pump(0.10)
        assert not w.busy and w.work_button.get_label() == "Pause job"
        w.work_button.clicked()
        permit.set()
        pump()
        assert w.work_button.get_label() == "Resume meeting"
        permit.clear()
        w.work_button.clicked()
        buf = w.draft.get_buffer()
        buf.insert(buf.get_end_iter(), " Another correction.")
        w.choose("Dictate")
        draft = read(w.draft)
        permit.set()
        pump()
        assert w.mode == "Dictate" and read(w.draft) == draft and w.meetings.job is None
        w.choose("Meeting")
        pump()
        assert "Another correction." in read(w.draft)
        assert read(w.draft).count("Background phrase.") == 1
        assert "new cameras" in w.notes and projects.Store().active() == key
        store = w.meetings.store
        original_save = store.save

        def too_large(*args, **kwargs):
            if kwargs.get("job"):
                raise ValueError("This meeting record is too large.")
            return original_save(*args, **kwargs)

        with patch.object(store, "save", side_effect=too_large):
            failed = w.meetings.attach(folder)
            pump()
        assert w.meetings.job is None and not w.meetings.retry
        assert any(j["id"] == failed and j["state"] == "failed" for j in store.jobs(key))
        assert read(w.draft).count("Background phrase.") == 1
        assert w.work_button.get_label() == "Resume meeting"
        w.work_button.clicked()
        pump()
        assert read(w.draft).count("Background phrase.") == 2
        assert w.meetings.job is None and all(j["state"] == "done" for j in store.jobs(key))
    print("Reviewed categories, concurrent edits and paused background transcription passed")


def long_transcript(w, pump):
    # Include thousands of editable links and hour-scale timestamps without
    # loading any of the signed-in user's recordings.
    start = time.monotonic()
    script = speakers.render(
        [
            speakers.Line(
                n * 3, audio.MIC, n % 7, "We can check the schedule and the classroom again on Friday."
            )
            for n in range(3600)
        ]
    )
    w.received(script, {audio.MIC: paths.RECORDINGS / "unused-test.wav"})
    pump(0.4)
    assert len(w.names.sources) == 3600 and w.names_button.get_sensitive()
    assert w.names.pending is None
    assert w.draft.get_buffer().get_iter_at_offset(2).has_tag(w.names.time_tag)
    assert len(speakers.people(script)) == 7 and "02:59:57" in script
    w.find_button.clicked()
    finder = w.finder
    finder.entry.set_text("friday")
    pump()
    assert finder.count.get_text() == "1 of 3600"
    finder.previous.clicked()
    pump(0.5)
    assert finder.count.get_text() == "3600 of 3600"
    buf = w.draft.get_buffer()
    target = buf.get_iter_at_offset(script.rindex("Friday"))
    assert target.has_tag(finder.tag)
    rect = w.draft.get_iter_location(target)
    area = w.draft.get_visible_rect()
    assert area.y <= rect.y < area.y + area.height
    finder.entry.set_text("02:59:57")
    pump()
    assert finder.count.get_text() == "1 of 1"
    assert read(w.draft) == script
    w.clear()
    assert not finder.active() and not finder.matches
    pump()
    print("Long transcript with 3600 timestamps passed in", round(time.monotonic() - start, 2), "seconds")
