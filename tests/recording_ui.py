"""Exercise archive and recovery controls with generated WAVs on the QA display."""

from __future__ import annotations

import time
import wave
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import audio, paths, speakers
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
            (folder / "bookmarks.json").write_text("[1.5]")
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

    def listen(path, start, stop, progress, seconds=None, device=""):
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
        w.received(duplicate, {audio.MIC: paths.CACHE / "other.wav"})
        w.choose("Talk")
        w.choose("Meeting")
        pump()
        second = w.names.bindings()[read(w.draft).index(duplicate)]
        assert second != identity
        w.names.preview(second)
        pump()
        assert played[-1] == ("other.wav", 1, 8)
        w.names.preview(identity)
        pump()
        assert played[-1] == ("Microphone.wav", 1, 8)
        buf = w.draft.get_buffer()
        buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(read(w.draft).index(duplicate)))
        assert w.names.bindings() == {0: second}
    w.speaker_count.set_active(0)
    w.clear()
    assert not w.names.sources
    assert len(list(paths.RECORDINGS.iterdir())) == 5
    print("Recordings browser and two-track transcription passed")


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
