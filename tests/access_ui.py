"""Keyboard-only checks against real GTK widgets, X11 and a private AT-SPI bus."""

import ctypes as c
import json
import os
import subprocess
import sys
import time
import wave
from unittest.mock import patch

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from codi_voice import audio, bridge, desktop, evidence, policy, preferences, settings, shared
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow


def accessible(pump):
    with subprocess.Popen(
        [sys.executable, "-m", "tests.access_probe", str(os.getpid())], stdout=subprocess.PIPE, text=True
    ) as probe:
        deadline = time.monotonic() + 8
        while probe.poll() is None and time.monotonic() < deadline:
            pump(0.02)
        if probe.poll() is None:
            probe.kill()
        out, _ = probe.communicate()
        assert not probe.returncode
        return json.loads(out)


def send_keys(keys, hold=None):
    assert os.environ.get("DISPLAY") not in (None, ":0", ":0.0")
    assert os.environ["DISPLAY"] == os.getenv("CODI_TEST_DISPLAY") or os.getenv("CODI_QA") == "1"
    # Use only the requested keycodes. Some X11 wrappers inject Alt for F1.
    x11 = c.CDLL("libX11.so.6")
    xt = c.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = c.c_void_p
    display = c.c_void_p(x11.XOpenDisplay(None))
    assert display.value
    try:
        modifiers = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L"}
        codes = [
            x11.XKeysymToKeycode(display, Gdk.keyval_from_name(modifiers.get(k, k)))
            for k in keys.split("+")
        ]
        assert min(codes) > 0
        for code in codes:
            xt.XTestFakeKeyEvent(display, code, 1, 0)
        if hold:
            x11.XSync(display, 0)
            hold()
        for code in reversed(codes):
            xt.XTestFakeKeyEvent(display, code, 0, 0)
        x11.XSync(display, 0)
    finally:
        x11.XCloseDisplay(display)


def check(app, output, pump, save, activate):
    assert os.environ["DISPLAY"] == os.environ["CODI_TEST_DISPLAY"]
    assert os.environ["DISPLAY"] not in (":0", ":0.0")

    def press(keys):
        send_keys(keys)
        pump(0.12)

    def dialog(keys, title, name):
        visits = []

        def close():
            for dlg in Gtk.Window.list_toplevels():
                if isinstance(dlg, Gtk.Dialog) and dlg.get_visible() and dlg.get_title() == title:
                    visits.append(title)
                    save(dlg, output / f"{name}.png")
                    dlg.response(Gtk.ResponseType.CANCEL)
                    return False
            return True

        timer = GLib.timeout_add(220, close)
        press(keys)
        pump(0.28)
        if not visits:
            GLib.source_remove(timer)
        assert visits == [title], (keys, title)
        activate(w)

    w = VoiceWindow(app)
    activate(w)
    with patch.object(w, "toggle_mic") as toggle:
        send_keys("F8", lambda: pump(1.1))
        pump(0.2)
        assert toggle.call_count == 1, toggle.call_count
        press("F8")
        assert toggle.call_count == 2
        print("Held F8 triggered one microphone toggle, next press one more.")
    w.draft.grab_focus()
    press("Tab")
    assert w.get_focus() != w.draft and read(w.draft) == ""
    press("ctrl+2")
    assert w.mode == "Talk" and w.draft.is_focus()
    press("ctrl+3")
    assert w.mode == "Screen" and w.frame is None
    marker(w, press, pump, activate)
    press("ctrl+4")
    assert w.mode == "Meeting" and w.draft.is_focus()
    dialog("F1", "Keyboard shortcuts", "Keyboard")
    files = []
    for speaker, quote in (
        ("Morgan", "We agreed to use the studio."),
        ("David", "I will bring the cameras on Friday."),
    ):
        folder = audio.new_recording("Meeting")
        path = folder / "Microphone.wav"
        with wave.open(str(path), "wb") as clip:
            clip.setparams((1, 2, audio.RATE, 0, "NONE", ""))
            clip.writeframes(bytes(audio.RATE * 12))
        files.append(path)
        w.names.append(
            f"[00:02 · {speaker} (Speaker {len(files)}) · Microphone] {quote}", {audio.MIC: path}
        )
    rows = list(evidence.entries(read(w.draft), w.names.snapshot()))
    w.notes, w.meetings.evidence = evidence.reviewed(
        rows, {rows[0]["offset"]: "Decisions", rows[1]["offset"]: "Action items"}
    )
    w.refresh()
    w.meetings.flush("Keyboard test")
    w.meetings.store.rename(w.meetings.key, "Studio plans")
    w.meetings.title()
    w.draft.grab_focus()
    pump(0.2)
    original = read(w.draft)
    with patch.object(audio, "play") as play:
        press("F7")
        assert w.result.is_focus() and "studio" in w.selected_text(), (w.get_focus(), w.selected_text())
        press("F7")
        assert "cameras" in w.selected_text(), w.selected_text()
        save(w, output / "Focus.png")
        press("alt+Return")
        assert play.call_count == 1 and play.call_args.args[0] == files[1], play.call_args
        assert "cameras" in w.selected_text()
        press("shift+F7")
        assert "studio" in w.selected_text()
        press("Return")
        assert play.call_count == 2 and play.call_args.args[0] == files[0], play.call_args
        press("F9")
        assert w.draft.is_focus() and w.selected_text() == "00:02"
        press("F9")
        press("alt+Return")
        assert play.call_count == 3 and play.call_args.args[0] == files[1]
        dialog("alt+s", "Speaker names", "Keyboard-speaker")
        assert read(w.draft) == original
        assert play.call_count == 3 and not w.recording
    press("F6")
    press("shift+F6")
    assert w.draft.is_focus()
    if os.getenv("CODI_TEST_ATSPI"):
        exposed = accessible(pump)
        names = {name for role, name in exposed}
        for field in (
            "Meeting transcript",
            "Meeting notes and evidence",
            "Keyboard shortcuts, F1",
            "Number of speakers",
            "Record meeting",
        ):
            assert field in names, (field, exposed[:54])
        print("AT-SPI verified meeting fields, microphone action, help and speaker count.")
    press("ctrl+1")
    assert w.mode == "Dictate"
    with patch.object(preferences, "devices", return_value={}):
        dialog("ctrl+comma", "Codi Voice settings", "Keyboard-settings")
    put(w.draft, "Example draft")
    w.draft.grab_focus()
    press("Tab")
    assert read(w.draft) == "Example draft"
    press("ctrl+4")
    assert read(w.draft) == original
    styles(w, output, pump, save, press, activate)
    w.close()
    pump(0.2)
    print(
        "Keyboard navigation, focus, matching timestamps, speaker review and exact evidence playback passed."
    )
    config = policy.parse('{"version":1,"profile":"managed"}')
    with patch.object(policy, "current", config):
        w = VoiceWindow(app)
        activate(w)
        press("ctrl+3")
        assert w.mode == "Meeting"
        press("ctrl+5")
        assert w.mode == "Meeting" and not w.recording
        w.close()
        pump(0.1)
    print("Disabled modes cannot be entered from the keyboard.")
    practice(app, pump, save, output, activate)


def marker(w, press, pump, activate):
    image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 480, 320)
    image.fill(0x00758DFF)
    frame = desktop.Frame(desktop.Target(123, "45", "Mock window", (0, 0, 480, 320)), image)
    w.frame = frame
    w.refresh()
    pump(0.13)
    w.draft.grab_focus()
    press("F6")
    assert w.preview.is_focus()
    with patch.object(w, "show_other") as action, patch.object(desktop, "reviewed_click") as click:
        press("Right")
        press("shift+Up")
        assert (w.point.x, w.point.y) == (525, 499) and w.point.can_confirm, w.point
        w.point = bridge.Point("Move first", 0, 300)
        w.refresh()
        press("Left")
        assert not w.point.can_confirm
        errors, visits = [], []

        def review():
            for dlg in Gtk.Window.list_toplevels():
                if (
                    not isinstance(dlg, Gtk.Dialog)
                    or not dlg.get_visible()
                    or dlg.get_title() != "Review one click"
                ):
                    continue
                visits.append(dlg)
                try:
                    button = dlg.get_widget_for_response(Gtk.ResponseType.OK)
                    assert not button.is_sensitive()
                    press("shift+Right")
                    assert (w.point.x, w.point.y) == (1, 300) and button.is_sensitive()
                    assert not action.called and not click.called
                    fits(dlg)
                    answers = []
                    dlg.connect("response", lambda d, answer, results=answers: results.append(answer))
                    press("Escape")
                    assert answers and Gtk.ResponseType.OK not in answers
                except Exception as exc:
                    errors.append(exc)
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False
            return True

        timer = GLib.timeout_add(250, review)
        press("Return")
        pump(0.28)
        if not visits:
            GLib.source_remove(timer)
        if errors:
            raise errors[0]
        assert (
            visits
            and not visits[0].get_visible()
            and not action.called
            and not click.called
            and w.frame is frame
        )
        activate(w)
    print("Keyboard marker placement, clamping and cancellation sent no click.")


def children(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from children(child)


def fits(widget):
    width, height = widget.get_size()
    root = Gdk.get_default_root_window()
    assert width <= root.get_width() and height + 36 <= root.get_height(), (
        widget.get_title(),
        width,
        height,
    )


def styles(w, output, pump, save, press, activate):
    paths = []

    def font():
        return w.draft.get_style_context().get_property("font", Gtk.StateFlags.NORMAL).get_size()

    normal = font()
    press("ctrl+equal")
    assert w.appearance.value == "125" and font() > normal
    press("ctrl+minus")
    assert w.appearance.value == "100"
    press("ctrl+equal")

    def configure(save_choice):
        problems = []

        def set_controls():
            for dlg in Gtk.Window.list_toplevels():
                if (
                    isinstance(dlg, Gtk.Dialog)
                    and dlg.get_visible()
                    and dlg.get_title() == "Codi Voice settings"
                ):
                    response = Gtk.ResponseType.CANCEL
                    try:
                        pages = next(k for k in children(dlg) if isinstance(k, Gtk.Notebook))
                        pages.set_current_page(-1)
                        page = pages.get_nth_page(pages.get_current_page())
                        assert pages.get_tab_label(page).get_text() == "Reading"
                        values = list(children(page))
                        size = next(k for k in values if isinstance(k, Gtk.ComboBoxText))
                        size.set_active_id("200")
                        for field in ("High contrast", "Reduce motion"):
                            next(
                                k
                                for k in values
                                if isinstance(k, Gtk.CheckButton) and k.get_label() == field
                            ).set_active(True)
                        pump(0.2)
                        assert w.appearance.value == "200" and w.appearance.reduced
                        assert font() >= normal * 1.8, (font(), normal)
                        fits(dlg)
                        save(dlg, output / "Reading.png")
                        if save_choice:
                            response = Gtk.ResponseType.OK
                    except Exception as e:
                        problems.append(e)
                    finally:
                        dlg.response(response)
                    return False
            return True

        GLib.timeout_add(240, set_controls)
        with patch.object(preferences, "devices", return_value={}):
            w.preferences()
        if problems:
            raise problems[0]
        activate(w)

    configure(False)
    assert w.appearance.value == "125" and not w.appearance.contrast
    configure(True)
    assert w.appearance.value == "200" and w.appearance.contrast
    assert w.options["reduce_motion"] and settings.Settings().values["reading"] == "200"
    press("ctrl+minus")
    assert w.appearance.value == "175"
    press("ctrl+0")
    assert w.appearance.value == "200"
    for mode in ("Dictate", "Talk", "Screen", "Meeting", "Chats"):
        with patch.object(w.chat, "enter"):
            w.choose(mode)
            if mode == "Chats":
                w.chat.sync()
            w.refresh()
            pump(0.24)
            fits(w)
            paths.append(mode)
            save(w, output / ("Large-" + mode + ".png"))
            if mode == "Meeting":
                old = read(w.draft)
                before = w.get_size()
                press("F11")
                assert w.reader.active and not w.draft.get_editable()
                assert w.result.get_mapped() and not w.draft.get_mapped()
                assert w.result.get_allocated_height() >= 365
                fits(w)
                save(w, output / "Reader-notes.png")
                press("F9")
                assert w.draft.get_mapped() and w.draft.is_focus()
                with patch.object(audio, "play") as play:
                    press("alt+Return")
                    assert play.call_count == 1 and w.reader.active and not w.draft.get_editable()
                press("F7")
                assert w.result.get_mapped() and w.result.is_focus()
                w.reader.first.clicked()
                w.reader.smaller.clicked()
                pump(0.14)
                assert w.appearance.value == "175" and w.draft.get_mapped()
                with patch.object(w.speaker, "speak") as say:
                    w.reader.speak.clicked()
                    pump(0.25)
                    assert say.call_count == 1 and say.call_args.args[0] == old, say.call_args
                    assert w.reader.active and not w.busy and not w.draft.get_editable()
                save(w, output / "Reader-transcript.png")
                press("ctrl+0")
                press("Escape")
                assert w.get_size() == before, (before, w.get_size())
                assert w.draft.get_editable() and read(w.draft) == old and not w.reader.active
                assert w.result.get_mapped() and w.draft.get_mapped() and w.top_box.get_visible()
                w.reader.expand.clicked()
                pump(0.14)
                assert w.reader.active and w.reader.done.get_mapped()
                w.reader.done.clicked()
                pump(0.14)
                assert w.get_size() == before, (before, w.get_size())
                assert w.draft.get_editable() and not w.reader.active
    assert len(paths) == 5 and not w.busy
    print("Text zoom to 200%, contrast, motion preference, save, cancel and five desktop modes passed.")


def practice(app, pump, save, output, activate):
    with (
        patch.object(policy, "current", policy.Policy().temporary()),
        patch.object(settings, "Settings", side_effect=AssertionError),
    ):
        pad = shared.Shared(app)
        activate(pad)
        original = pad.get_size()

        def stable():
            fits(pad)
            assert pad.get_size() == original, (original, pad.get_size(), pad.prompt.get_text())
            assert pad.listen.get_allocated_width() >= original.width * 0.39

        pad.large.clicked()
        pad.contrast.clicked()
        pump(0.25)
        assert pad.appearance.value == "125" and pad.appearance.contrast
        for index in range(len(shared.IDEAS)):
            pad.other.clicked()
            pump(0.09)
            stable()
            if index == 1:
                save(pad, output / "Shared-contrast.png")
        with patch.object(pad, "toggle") as toggle:
            send_keys("F8", lambda: pump(1.1))
            pump(0.2)
            assert toggle.call_count == 1, toggle.call_count
        for n, prompts in enumerate((shared.TRIOS, shared.RIDDLES), 1):
            pad.text.set_text("Previous turn")
            pad.choices[n].clicked()
            assert not pad.text.get_text() and pad.game == n
            for index, idea in enumerate(prompts):
                pump(0.085)
                stable()
                assert pad.prompt.get_text() == (idea if n == 1 else idea[0])
                assert pad.reveal.get_visible() == (n == 2)
                if index == 0:
                    save(pad, output / ("Shared-words.png" if n == 1 else "Shared-riddle.png"))
                if n == 2:
                    pad.reveal.clicked()
                    pump(0.085)
                    stable()
                    assert pad.prompt.get_text() == idea[1] and pad.revealed
                pad.other.clicked()
                assert not pad.revealed
        with patch.object(pad.speaker, "speak") as speak:
            pad.text.set_text("A guess")
            pad.reveal.clicked()
            pad.say.clicked()
            pump(0.2)
            assert speak.call_count == 1 and speak.call_args.args[0] == shared.RIDDLES[0][1]
            pad.reveal.clicked()
            pad.say.clicked()
            pump(0.18)
            assert speak.call_args.args[0] == "A guess"
        pad.choices[0].clicked()
        assert not pad.text.get_text()
        pad.close()
        pump(0.1)
        fresh = shared.Shared(app)
        activate(fresh)
        assert fresh.appearance.value == "100" and not fresh.appearance.contrast
        fresh.close()
        pump(0.13)
    print("All Shared prompts fit in large text. A fresh session loaded no personal settings.")
