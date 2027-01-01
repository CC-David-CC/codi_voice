"""X11 integration checks on the disposable GTK desktop."""

from __future__ import annotations

import ctypes as c
import os
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice.ui_parts import put, read


def drag(widget, pump, start, finish):
    """Exercise the pointer path that a touch-compatibility driver uses."""
    parent = widget.get_toplevel()
    _, left, top = parent.get_window().get_origin()
    ox, oy = widget.translate_coordinates(parent, 0, 0)
    width, height = widget.get_allocated_width(), widget.get_allocated_height()
    x11 = c.CDLL("libX11.so.6")
    xt = c.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = c.c_void_p
    display = c.c_void_p(x11.XOpenDisplay(None))
    assert display.value

    def step(n):
        x, y = (a + (b - a) * n / 12 for a, b in zip(start, finish, strict=True))
        xt.XTestFakeMotionEvent(display, -1, round(left + ox + x * width), round(top + oy + y * height), 0)
        x11.XSync(display, 0)
        pump(0.018)

    try:
        step(0)
        xt.XTestFakeButtonEvent(display, 1, 1, 0)
        x11.XSync(display, 0)
        pump(0.08)
        for i in range(1, 13):
            step(i)
    finally:
        xt.XTestFakeButtonEvent(display, 1, 0, 0)
        x11.XSync(display, 0)
        x11.XCloseDisplay(display)
    pump(0.22)


def touch(w, pump):
    view = w.draft
    put(view, "\n".join(f"Line {i}    This is a swipable paragraph of test text." for i in range(120)))
    pump()
    adj = view.get_vadjustment()
    adj.set_value(0)
    assert not w.select_text.get_active()
    drag(view, pump, (0.45, 0.84), (0.39, 0.22))
    assert adj.get_value() > 65 and not view.get_buffer().get_has_selection(), adj.get_value()
    pump(0.55)
    w.select_text.clicked()
    pump()
    assert w.select_text.get_active()
    drag(view, pump, (0.07, 0.32), (0.62, 0.59))
    assert view.get_buffer().get_has_selection()
    with patch("codi_voice.window.desktop.copy") as copy:
        w.copy()
        assert copy.call_args.args == (w.selected_text(),) and 0 < len(w.selected_text()) < len(read(view))
    w.select_text.clicked()
    assert not view.get_buffer().get_has_selection()
    put(view, "")
    pump()
    print("Swipe scrolled without selection, explicit selection and return to scrolling passed")


def choose_window(w, test, output, pump, save_window):
    w.choose("Screen")
    pump()
    name = "Choose a window"

    def pick():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == name:
                save_window(dlg, output / "Windows.png")
                dlg.response(Gtk.ResponseType.OK)
                return False
        return True

    GLib.timeout_add(220, pick)
    put(w.draft, "What is the build number?")
    with patch.object(w.backend, "chat", return_value="The build number is 34.") as chat:
        w.primary.clicked()
        for _ in range(60):
            pump(0.08)
            if not w.busy:
                break
        assert w.frame and w.frame.target.xid == test.get_window().get_xid(), w.status.get_text()
        assert chat.call_count == 1 and chat.call_args.args[-1] == w.frame.png()
        assert "34" in read(w.result)
        assert not w.busy and not w.pending_capture
    print("Window picker captured the selected app and sent the image with the local question")
    if root := os.getenv("CODI_TEST_LOCAL_MODEL"):
        from codi_voice import paths

        v = Path(root)
        with (
            patch.object(paths, "LLAMA", v / "engines/llama/llama-server"),
            patch.object(paths, "MODEL", v / "models" / paths.MODEL.name),
            patch.object(paths, "PROJECTOR", v / "models" / paths.PROJECTOR.name),
        ):
            w.clear()
            GLib.timeout_add(180, pick)
            put(w.draft, "Read the owner and build number in this image. Give me just the name and number.")
            w.primary.clicked()
            for _ in range(700):
                pump(0.1)
                if not w.busy:
                    break
            assert w.frame and not w.busy and len(w.dialogue["Screen"]) == 1, w.status.get_text()
            assert "34" in w.last_reply() and "morgan" in w.last_reply().casefold(), w.last_reply()[:80]
            print("Installed vision model answered the real GTK window with build 34 and Morgan")
            save_window(w, output / "Screen-answer.png")
            w.backend.interrupt()
    w.choose("Dictate")
    pump()


def spelling(w, output, pump, save_window):
    from gi.repository import Gdk

    from codi_voice import vocabulary

    sizes = []

    def children(widget):
        yield widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from children(child)

    def edit():
        for d in Gtk.Window.list_toplevels():
            if not isinstance(d, Gtk.Dialog) or d.get_title() != "Dictation dictionary":
                continue
            view = next(x for x in children(d) if isinstance(x, Gtk.TextView))
            scope = next(x for x in children(d) if isinstance(x, Gtk.ComboBoxText))
            put(view, "Bluefin = blue fin")
            scope.set_active(1)

            def submitted(d=d):
                save_window(d, output / "Dictionary.png")
                sizes.append(d.get_size().height)
                d.response(Gtk.ResponseType.OK)
                return False

            GLib.timeout_add(170, submitted)
            return False
        return True

    w.choose("Dictate")
    GLib.timeout_add(160, edit)
    w.spellings.clicked()
    assert w.words.active == "Development" and not w.words.learn
    assert vocabulary.Vocabulary.load() == w.words
    assert sizes and sizes[0] < Gdk.get_default_root_window().get_height()
    w.received("Open blue fin and solid craft.")
    assert read(w.draft) == "Open Bluefin and SolidCraft.", read(w.draft)
    w.received("Codi, replace Bluefin with Aurora.")
    assert read(w.draft) == "Open Aurora and SolidCraft."
    w.undo_voice.clicked()
    assert read(w.draft) == "Open Bluefin and SolidCraft."
    w.clear()
    w.style.set_active_id("file")
    w.received("Meeting Notes dot PDF.")
    assert read(w.draft) == "meeting_notes.pdf"
    assert w.raw_button.get_sensitive()

    def original():
        for d in Gtk.Window.list_toplevels():
            if isinstance(d, Gtk.Dialog) and d.get_title() == "Original recognition":
                v = next(x for x in children(d) if isinstance(x, Gtk.TextView))
                put(v, "file.pdf")
                d.response(Gtk.ResponseType.OK)
                return False
        return True

    GLib.timeout_add(150, original)
    w.raw_button.clicked()
    assert read(w.draft) == "file.pdf"
    w.undo_voice.clicked()
    assert not read(w.draft)
    w.clear()
    w.style.set_active_id("natural")
    w.words = vocabulary.Vocabulary()
    w.words.save()
    w.refresh()
    pump()
    print("Dictation, project hints, aliases, formatting, correction, original and undo passed")
