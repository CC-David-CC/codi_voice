"""Run only on a dedicated X11 test display with a window manager."""

import argparse
import json
import os
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from codi_voice import bridge, desktop, paths
from codi_voice.ui_parts import put, read, setup_styles
from codi_voice.window import VoiceWindow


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
    paths.prepare()
    a = Gtk.Application(application_id="io.github.ccdavidcc.UITest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    a.register(None)
    setup_styles()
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
    target = desktop.active()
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
    w = VoiceWindow(a, target)
    w.present()
    pump(0.45)
    assert not w.recording and not w.busy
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
        assert size[0] <= root.get_width() and size[1] <= root.get_height(), size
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
    w.choose("Talk")
    w.hands.set_active(True)
    test.present()
    pump()
    assert not w.hands.get_active()
    w.present()
    pump()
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
    w.close()
    test.destroy()
    print("Desktop smoke passed")


if __name__ == "__main__":
    main()
