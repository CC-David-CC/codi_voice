"""Run only on a dedicated X11 test display with a window manager."""

import argparse
import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from codi_voice import bridge, desktop, paths, speakers
from codi_voice.ui_parts import put, read, setup_styles
from codi_voice.window import VoiceWindow
from tests import chat_ui, interaction_ui, recording_ui


def pump(seconds=0.27):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def save_window(w, filename):
    g = w.get_window()
    p = Gdk.pixbuf_get_from_window(g, 0, 0, g.get_width(), g.get_height())
    p.savev(str(filename), "png", [], [])


def park_pointer():
    Gdk.Display.get_default().get_default_seat().get_pointer().warp(Gdk.Screen.get_default(), 4, 4)


def activate(window):
    # Xfwm can still be publishing its active-window property on a busy machine.
    for _ in range(18):
        window.present()
        pump(0.18)
        try:
            current = desktop.active()
        except RuntimeError:
            continue
        if current.xid == window.get_window().get_xid() and window.is_active():
            return current
    raise AssertionError("Xfwm did not activate the test window.")


def meeting_names(w, output):
    def children(widget):
        if isinstance(widget, Gtk.Entry):
            yield widget
        elif isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from children(child)

    assert w.label_speakers.get_active() and not w.system_audio.get_active()
    assert not w.names_button.get_sensitive()
    w.clear()
    w.received(
        "[00:00 · Speaker 1 · Microphone] I’ll review the drawings on Monday.\n\n"
        "[00:05 · Speaker 2 · Computer] I can check the measurements on Tuesday.\n\n"
        "[00:09 · Speaker 1 · Microphone] Let’s send the design to the customer on Friday.",
        {"Microphone": paths.CACHE / "test-mic.wav", "Computer": paths.CACHE / "test-computer.wav"},
    )
    pump()
    assert w.speaker_options()["first_speaker"] == 3 and w.names_button.get_sensitive()
    save_window(w, output / "Meeting-labels.png")
    w.notes = "Stale notes"
    opened = []

    def enter_names():
        for diag in Gtk.Window.list_toplevels():
            if isinstance(diag, Gtk.Dialog) and diag.get_title() == "Speaker names":
                entries = list(children(diag))
                opened.append(len(entries))
                for entry, name in zip(entries, ("Morgan", "Alex"), strict=False):
                    entry.set_text(name)
                diag.response(Gtk.ResponseType.OK)
                return False
        return not opened

    pos = w.draft.get_buffer().get_iter_at_offset(12)
    assert pos.has_tag(w.names.tag)
    rect = w.draft.get_iter_location(pos)
    x, y = w.draft.buffer_to_window_coords(Gtk.TextWindowType.TEXT, rect.x + 2, rect.y + rect.height // 2)
    _, ox, oy = w.draft.get_window(Gtk.TextWindowType.TEXT).get_origin()
    frame = desktop.capture()
    left, top, width, height = frame.target.bounds
    point = bridge.Point(
        "Speaker 1", round((ox + x - left) * 1000 / width), round((oy + y - top) * 1000 / height), "user"
    )
    GLib.timeout_add(330, enter_names)
    desktop.reviewed_click(frame, point)
    pump(0.64)
    assert opened == [2], "tap on the speaker label should open the editor"
    park_pointer()
    pump()
    assert read(w.draft).count("Morgan (Speaker 1)") == 2 and "Alex (Speaker 2)" in read(w.draft)
    assert not w.notes and len(speakers.people(read(w.draft))) == 2
    save_window(w, output / "Meeting-named.png")
    recording_ui.find_in_meeting(w, output, pump, save_window)

    def cancel():
        for diag in Gtk.Window.list_toplevels():
            if isinstance(diag, Gtk.Dialog) and diag.get_title() == "Speaker names":
                size = diag.get_size()
                save_window(diag, output / "Names.png")
                opened.append(size.height)
                diag.response(Gtk.ResponseType.CANCEL)
                return False
        return True

    GLib.timeout_add(290, cancel)
    w.names_button.clicked()
    assert opened[-1] < Gdk.get_default_root_window().get_height()
    assert read(w.draft).count("Morgan (Speaker 1)") == 2

    def assign():
        for diag in Gtk.Window.list_toplevels():
            if not isinstance(diag, Gtk.Dialog) or diag.get_title() != "Speaker names":
                continue
            choices = []

            def collect(node, found=choices):
                if isinstance(node, Gtk.ComboBoxText):
                    found.append(node)
                elif isinstance(node, Gtk.Container):
                    for child in node.get_children():
                        collect(child)

            collect(diag)
            if choices:
                choices[0].set_active_id("3")
            diag.response(Gtk.ResponseType.OK)
            return False
        return True

    GLib.timeout_add(150, assign)
    w.names.edit(read(w.draft).index("[00:09"))
    assert "[00:09 · Speaker 3 · Microphone]" in read(w.draft)
    assert read(w.draft).count("Morgan (Speaker 1)") == 1
    uid = w.names.bindings()[read(w.draft).index("[00:09")]
    assert Path(w.names.sources[uid]["path"]) == paths.CACHE / "test-mic.wav"
    print("Single-line speaker correction passed")
    w.label_speakers.set_active(False)
    assert w.speaker_options() == {}
    print("Meeting labels, tap to name, grouped edits and cancel passed")


def long_example(w):
    if not os.getenv("CODI_TEST_PROFILE"):
        return recording_ui.long_transcript(w, pump)
    import cProfile
    import pstats

    profile = cProfile.Profile()
    profile.runcall(recording_ui.long_transcript, w, pump)
    pstats.Stats(profile).strip_dirs().sort_stats("tottime").print_stats(18)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get("CODI_TEST_DISPLAY") != os.environ.get("DISPLAY") or os.getenv("DISPLAY") in (
        ":0",
        ":0.0",
    ):
        parser.error("Use an isolated X11 display.")
    args.output.mkdir(exist_ok=True)
    if os.getenv("CODI_TEST_POINTER"):
        from tests import pointer_ui

        pointer_ui.check(pump)
        print("Desktop smoke passed for X11 target verification")
        return
    if os.getenv("CODI_TEST_SESSIONS"):
        from tests import session_ui

        session_ui.check(pump)
        print("Desktop smoke passed for session separation")
        return
    paths.prepare()
    a = Gtk.Application(application_id="io.github.ccdavidcc.UITest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    a.register(None)
    setup_styles()
    if os.getenv("CODI_TEST_QUICK"):
        from tests import quick_ui

        quick_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for Quick Dictation")
        return
    if os.getenv("CODI_TEST_NUMBERS"):
        from tests import number_ui

        number_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for numbered controls")
        return
    if os.getenv("CODI_TEST_QUOTATION"):
        from tests import quotation_ui

        quotation_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for quotations")
        return
    if os.getenv("CODI_TEST_REPROCESS"):
        from tests import reprocess_ui

        reprocess_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for new transcripts")
        return
    if os.getenv("CODI_TEST_RESEARCH"):
        from tests import research_ui

        research_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for passage search")
        return
    if os.getenv("CODI_TEST_EXPORT"):
        from tests import export_ui

        export_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for reviewed exports")
        return
    if os.getenv("CODI_TEST_NOTE_REVIEW"):
        from tests import note_ui

        note_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for meeting note recovery")
        return
    if os.getenv("CODI_TEST_POLICY_CHANGE"):
        from tests import policy_ui

        policy_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for deployment changes")
        return
    if os.getenv("CODI_TEST_LENGTH"):
        w = VoiceWindow(a)
        activate(w)
        w.choose("Meeting")
        pump()
        long_example(w)
        w.close()
        print("Desktop smoke passed for long transcripts")
        return
    if os.getenv("CODI_TEST_LIBRARY"):
        from tests import library_ui

        library_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for large meeting libraries")
        return
    if os.getenv("CODI_TEST_SOUNDCHECK"):
        from tests import soundcheck_ui

        soundcheck_ui.check(a, args.output, pump, activate, save_window)
        print("Desktop smoke passed for sound checks")
        return
    if os.getenv("CODI_TEST_PRESENCE"):
        from tests import presence_ui

        presence_ui.check(a, pump, activate)
        print("Desktop smoke passed for session changes")
        return
    if os.getenv("CODI_TEST_BACKUP"):
        from tests import backup_ui

        backup_ui.check(a, args.output, pump, save_window, activate)
        print("Desktop smoke passed for backups")
        return
    if os.getenv("CODI_TEST_ACCESS"):
        from tests import access_ui

        access_ui.check(a, args.output, pump, save_window, activate)
        print("Desktop smoke passed for keyboard access")
        return
    if os.getenv("CODI_TEST_STORAGE"):
        from tests import storage_ui

        w = VoiceWindow(a)
        activate(w)
        storage_ui.check(w, pump, args.output, save_window)
        w.close()
        print("Desktop smoke passed for storage")
        return
    if os.getenv("CODI_TEST_INPUT"):
        from tests import input_ui

        input_ui.run(a, args.output)
        print("Desktop smoke passed for dictation")
        return
    if os.getenv("CODI_TEST_WORK"):
        from tests import work_ui

        w = VoiceWindow(a)
        activate(w)
        work_ui.check(w, args.output, pump, save_window)
        w.close()
        print("Desktop smoke passed for Work")
        return
    test = Gtk.Window(title="Disposable text window")
    test.set_default_size(850, 440)
    test.set_position(Gtk.WindowPosition.CENTER)
    v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=38)
    v.set_border_width(60)
    test.add(v)
    v.add(Gtk.Label(label="Aurora  •  Build 34  •  Owner Morgan"))
    entry = Gtk.Entry()
    v.add(entry)
    control = Gtk.Button(label="Save draft")
    control.set_size_request(300, 80)
    v.add(control)
    clicked = []
    control.connect("clicked", lambda *_: clicked.append(True))
    test.show_all()
    test.present()
    pump(0.45)
    entry.grab_focus()
    pump()
    target = activate(test)
    assert target.xid == test.get_window().get_xid()
    desktop.paste(target, "Voice draft 34")
    pump()
    assert entry.get_text() == "Voice draft 34", "paste must reach exactly the original app"
    control.grab_focus()
    pump()
    frame = desktop.capture()
    assert frame.png().startswith(b"\x89PNG")
    (args.output / "test-window.png").write_bytes(frame.png())
    coords = control.translate_coordinates(test, 0, 0)
    bounds = [
        round(1000 * coords[0] / target.bounds[2]),
        round(1000 * coords[1] / target.bounds[3]),
        round(1000 * (coords[0] + control.get_allocated_width()) / target.bounds[2]),
        round(1000 * (coords[1] + control.get_allocated_height()) / target.bounds[3]),
    ]
    (args.output / "test-window.json").write_text(json.dumps({"save": bounds}))
    x = round(1000 * (coords[0] + control.get_allocated_width() / 2) / target.bounds[2])
    y = round(1000 * (coords[1] + control.get_allocated_height() / 2) / target.bounds[3])
    guess = bridge.Point("Save draft", x, y)
    try:
        desktop.reviewed_click(frame, guess)
        raise AssertionError("a raw model point was accepted")
    except RuntimeError:
        pass
    assert not clicked
    point = bridge.Point("Save draft", x, y, "user")
    print("Capture OK. Expected marker", point)
    desktop.reviewed_click(frame, point)
    pump()
    assert len(clicked) == 1, "only one click allowed"
    control.set_label("Something changed")
    pump()
    try:
        desktop.reviewed_click(frame, point)
        raise AssertionError("stale click accepted")
    except RuntimeError as e:
        print("Rejected stale screenshot", e)
    assert len(clicked) == 1
    park_pointer()
    w = VoiceWindow(a, target)
    w.present()
    pump(0.45)
    assert not w.recording and not w.busy
    with (
        patch("codi_voice.window.confirm", return_value=True),
        patch.object(w, "show_other", side_effect=lambda _, fn: fn()),
        patch.object(desktop, "paste") as paste,
    ):
        for expected in ("First message.", "Second message."):
            w.received(expected)
            w.paste_back()
            assert paste.call_args.args[1] == expected and not read(w.draft)
        w.received("Retry")
        paste.side_effect = RuntimeError("Focus changed")
        try:
            w.paste_back()
        except RuntimeError:
            pass
        assert read(w.draft) == "Retry"
        w.clear()
    print("Successive pastes start fresh and failed paste preserves draft")
    actions = []
    w.show_other(110, lambda: actions.append("canceled"))
    w.abort()
    w.show_other(275, lambda: actions.append("current"))
    pump(0.48)
    assert actions == ["current"] and not w.busy
    print("A canceled window action cannot run during the next request")
    interaction_ui.spelling(w, args.output, pump, save_window)
    interaction_ui.touch(w, pump)
    interaction_ui.choose_window(w, test, args.output, pump, save_window)
    park_pointer()

    def show_settings():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Codi Voice settings":
                pages = next(
                    c for c in dlg.get_content_area().get_children() if isinstance(c, Gtk.Notebook)
                )
                pages.set_current_page(1)
                assert dlg.get_size().height < Gdk.get_default_root_window().get_height()
                dlg.response(Gtk.ResponseType.OK)
                return False
        return True

    with patch("codi_voice.preferences.devices", return_value={"test": "Test device"}):
        GLib.timeout_add(180, show_settings)
        w.preferences()
    assert w.options["output"] == "" and w.options["nemotron"]
    print("Device preferences default and save passed")
    try:
        desktop.paste(target, "wrong target")
        raise AssertionError("paste accepted on changed focus")
    except RuntimeError:
        pass
    for name in ("Dictate", "Talk", "Screen", "Meeting"):
        w.choose(name)
        pump()
        if name == "Screen":
            w.frame = frame
            w.dialogue["Screen"].append(("Find Save draft", "Codi", "Below the entry."))
            w.refresh()
            assert w.pin_button.get_sensitive() and w.current_question() == "Find Save draft"
            w.point = point
            w.refresh()
            put(w.draft, "Where should I save the draft?")
            assert not w.point and w.current_question() == "Where should I save the draft?"
            w.point = point
            w.refresh()
            pump()
        if name == "Meeting":
            assert w.frame is None and w.point is None
        wind = w.get_window()
        size = wind.get_width(), wind.get_height()
        root = Gdk.get_default_root_window()
        assert size[0] <= root.get_width() and wind.get_origin().y + size[1] <= root.get_height(), size
        print(name, size, "mic", w.mic.get_allocated_width(), w.mic.get_allocated_height())
        save_window(w, args.output / (name + ".png"))
    put(w.draft, "Meet Friday")
    w.notes = "Friday"
    w.refresh()
    w.choose("Talk")
    w.choose("Meeting")
    assert w.last_reply() == "Friday"
    put(w.draft, "Meet Thursday")
    assert not w.last_reply() and not read(w.result)
    meeting_names(w, args.output)
    recording_ui.check(w, args.output, pump, save_window)
    if os.getenv("CODI_TEST_LONG"):
        long_example(w)
    activate(w)
    assert w.is_active()
    w.choose("Talk")
    w.hands.set_active(True)
    activate(test)
    assert not w.hands.get_active()
    activate(w)
    from tests import talk_ui

    talk_ui.check(w, test, args.output, activate, pump, save_window)
    put(w.draft, "Example")

    def dismiss():
        for item in Gtk.Window.list_toplevels():
            if isinstance(item, Gtk.Dialog):
                item.response(Gtk.ResponseType.CANCEL)
                return False
        return True

    GLib.timeout_add(130, dismiss)
    w.external_dialog()
    assert read(w.draft) == "Example" and not w.busy
    w.clear()
    assert not read(w.draft)
    chat_ui.check(w, args.output, pump, save_window)
    from tests import shared_ui, work_ui

    work_ui.check(w, args.output, pump, save_window)
    shared_ui.check(w, args.output, pump, save_window, activate)
    shared_ui.managed(w, args.output, pump, save_window, activate)
    from tests import storage_ui

    storage_ui.check(w, pump, args.output, save_window)
    w.close()
    test.destroy()
    print("Desktop smoke passed")


if __name__ == "__main__":
    main()
