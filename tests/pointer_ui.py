"""Exercise X11 target identity using only inert controls on a disposable display."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from gi.repository import GLib

from codi_voice import desktop
from codi_voice.bridge import Point
from tests.access_ui import send_keys

Gdk = desktop.Gdk
Gtk = desktop.Gtk


def isolated():
    assert os.environ.get("DISPLAY") not in (None, ":0", ":0.0")
    assert os.environ.get("CODI_TEST_DISPLAY") == os.environ["DISPLAY"]


def fixture(out):
    isolated()
    root = Gdk.get_default_root_window()
    win = Gtk.Window(title="Inert target")
    win.set_default_size(min(740, root.get_width() - 100), min(420, root.get_height() - 120))
    win.set_position(Gtk.WindowPosition.CENTER)
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, homogeneous=True)
    panel.set_border_width(10)
    win.add(panel)

    def record(name):
        with (out / "hits").open("a") as log:
            print(name, file=log)

    for n in range(5):
        b = Gtk.Button(label=f"Choice {n + 1}")
        b.connect("clicked", lambda _, key=str(n + 1): record(key))
        panel.pack_start(b, True, True, 0)
    win.show_all()
    win.present()
    popup = Gtk.Window(type=Gtk.WindowType.POPUP)
    popup.set_accept_focus(False)
    popup.set_focus_on_map(False)
    cover = Gtk.Button(label="Unrelated popup")
    cover.connect("clicked", lambda *_: record("popup"))
    popup.add(cover)

    def setup():
        points = []
        for choice in panel.get_children():
            x, y = choice.translate_coordinates(win, 0, 0)
            points.append([x + choice.get_allocated_width() // 2, y + choice.get_allocated_height() // 2])
        (out / "points.tmp").write_text(json.dumps([win.get_window().get_xid(), points]))
        (out / "points.tmp").rename(out / "ready")

        def update():
            if (out / "cover").is_file():
                _, x, y = win.get_window().get_origin()
                cx, cy = points[-1]
                popup.set_default_size(280, 48)
                popup.move(x + cx - 140, y + cy - 24)
                popup.show_all()
                (out / "visible").touch()
                return False
            return True

        GLib.timeout_add(60, update)
        return False

    GLib.timeout_add(320, setup)
    Gtk.main()


def check(pump):
    isolated()
    with (
        tempfile.TemporaryDirectory() as tmp,
        subprocess.Popen([sys.executable, "-m", "tests.pointer_ui", tmp]) as child,
    ):
        out = Path(tmp)

        def wait(file):
            limit = time.monotonic() + 6
            while not (out / file).exists():
                assert child.poll() is None and time.monotonic() < limit, file
                pump(0.04)
            pump(0.3)

        def hits():
            return (out / "hits").read_text().splitlines() if (out / "hits").is_file() else []

        try:
            wait("ready")
            xid, positions = json.loads((out / "ready").read_text())
            target = desktop.active()
            assert target.owner == str(child.pid) and target.xid == xid
            scale = target.scale
            assert scale == Gdk.get_default_root_window().get_scale_factor()
            left, top, width, height = target.bounds
            assert desktop._location(target, Point("End", 1000, 1000, "user")) == (
                (left + width) * scale - 1,
                (top + height) * scale - 1,
            )
            expected = []
            for index, (x, y) in enumerate(positions, 1):
                point = Point(f"Choice {index}", round(1000 * x / width), round(1000 * y / height), "user")
                if index == 2 and scale == 2:
                    # Force a half-unit GDK position to catch integer pointer rounding.
                    point = next(
                        replace(point, x=n)
                        for n in range(420, 580)
                        if desktop._location(target, replace(point, x=n))[0] % 2
                    )
                frame = desktop.capture(expected=target)
                if index == 1:
                    before = desktop._pointer_state()
                    blocked = []

                    def held(f=frame, p=point, result=blocked):
                        try:
                            desktop.reviewed_click(f, p)
                        except RuntimeError as exc:
                            result.append(str(exc))

                    send_keys("shift", hold=held)
                    assert blocked and "modifier" in blocked[0], blocked
                    assert not hits() and before == desktop._pointer_state()
                    try:
                        desktop.reviewed_click(
                            replace(frame, target=replace(target, scale=scale + 1)), point
                        )
                        raise AssertionError("Accepted changed scaling")
                    except RuntimeError as exc:
                        assert "changed" in str(exc)
                desktop.reviewed_click(frame, point)
                pump(0.32)
                expected.append(str(index))
                assert hits() == expected, (hits(), expected)
            print(
                f"Verified five intended buttons on a separate process at {scale}×. Rejected changed scale and held input."
            )
            (out / "cover").touch()
            wait("visible")
            assert desktop.active() == target
            frame = desktop.capture(expected=target)
            try:
                desktop.reviewed_click(frame, point)
                raise AssertionError("Popup could intercept a click")
            except RuntimeError as exc:
                assert "blocked" in str(exc), exc
            pump(0.25)
            assert hits() == expected, hits()
            print(
                f"Verified no click through a popup that left keyboard focus on the intended window at {scale}×."
            )
        finally:
            child.terminate()


if __name__ == "__main__":
    fixture(Path(sys.argv[1]))
