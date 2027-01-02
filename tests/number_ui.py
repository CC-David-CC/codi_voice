"""Select, cancel, change and confirm controls on a private X11 display."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

from codi_voice import desktop, engine, paths
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow
from tests.access_ui import send_keys
from tests.pointer_ui import isolated

Gtk = desktop.Gtk


def fixture(folder):
    isolated()
    GLib.set_prgname("Reading group")
    win = Gtk.Window(title="Reading group")
    win.set_position(Gtk.WindowPosition.CENTER)
    win.set_default_size(720, 344)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    body.set_border_width(18)
    win.add(body)
    heading = Gtk.Label(xalign=0)
    heading.set_markup("<big><b>Neural networks</b>  ·  Reading group</big>")
    body.pack_start(heading, False, False, 0)
    grid = Gtk.Grid(column_spacing=10, row_spacing=8, column_homogeneous=True, row_homogeneous=True)
    body.pack_start(grid, True, True, 0)
    buttons = []

    def hit(_, n):
        with (folder / "clicks").open("a") as file:
            print(n, file=file)

    for i, name in enumerate(
        (
            "Overview",
            "References",
            "Reading list",
            "Notes",
            "Reading list",
            "Experiments",
            "Shared files",
            "Slides",
            "Examples",
            "Exercises",
            "Archived",
            "Hidden",
        )
    ):
        b = Gtk.Button(label=name)
        b.connect("clicked", hit, i + 1)
        buttons.append(b)
        grid.attach(b, i % 3, i // 3, 1, 1)
    buttons[-2].set_sensitive(False)
    buttons[-1].set_no_show_all(True)
    entry = Gtk.Entry()
    entry.set_visibility(False)
    entry.set_placeholder_text("Enter a group code")
    entry.get_accessible().set_name("Excluded field")
    body.pack_start(entry, False, False, 0)
    win.show_all()
    buttons[0].grab_focus()
    win.present()

    def change():
        if (folder / "rename").exists():
            # The pixels, role and location stay identical.
            buttons[4].get_accessible().set_name("Changed reading list")
            (folder / "changed").touch()
            return False
        return True

    GLib.timeout_add(50, change)
    GLib.timeout_add(330, lambda: (folder / "ready").touch())
    Gtk.main()


def say(w, mic, phrase, pump, wait):
    root = Path(os.environ["CODI_TEST_VOICE_ROOT"])
    assert os.getenv("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    with (
        patch.object(paths, "MODELS", root / "models"),
        patch.object(paths, "PCM", root / "engines" / "pulse" / "codi-pcm"),
        patch.object(paths, "WHISPER", root / "engines" / "whisper" / "whisper-cli"),
        patch.object(paths, "VOICE", root / "models" / paths.VOICE.name),
        patch.dict(w.options, microphone="qa_speech", cpu=True),
        patch.object(w, "ask_local") as ask,
        patch.object(w, "received", wraps=w.received) as received,
    ):
        sample = paths.CACHE / "pick.wav"
        engine.Speaker().synthesize(phrase, sample)
        paths.private(paths.RECORDINGS)
        before = set(paths.RECORDINGS.iterdir())
        assert mic.get_mapped() and mic.get_sensitive()
        mic.clicked()
        wait(lambda: "Listening." in w.status.get_text())
        if w.numbers.active:
            assert w.numbers.meter.get_mapped() and not w.numbers.back.get_sensitive()
        with subprocess.Popen(["paplay", "-d", "qa_input", sample]) as proc:
            wait(lambda: proc.poll() is not None)
            assert proc.returncode == 0
        pump(0.56)
        mic.clicked()
        wait(lambda: not w.busy, 30)
        received.assert_called_once()
        print("Spoken command", phrase, "→", received.call_args.args[0])
        ask.assert_not_called()
        added = set(paths.RECORDINGS.iterdir()) - before
        assert len(added) == 1
        take = added.pop()
        assert take.name.endswith("Screen") and (take / "Microphone.wav").stat().st_size > 22000


def check(app, output, pump, activate, save):
    isolated()
    voice = bool(os.getenv("CODI_TEST_VOICE_ROOT"))
    with (
        tempfile.TemporaryDirectory() as tmp,
        subprocess.Popen([sys.executable, "-m", "tests.number_ui", tmp]) as child,
    ):
        folder = Path(tmp)
        hit = folder / "clicks"

        def wait(predicate, seconds=8):
            end = time.monotonic() + seconds
            while not predicate():
                assert child.poll() is None and time.monotonic() < end
                pump(0.05)
            pump(0.18)

        try:
            wait(lambda: (folder / "ready").is_file())
            desktop.Gdk.Display.get_default().get_default_seat().get_pointer().warp(
                desktop.Gdk.Screen.get_default(), 4, 4
            )
            pump(0.24)
            target = desktop.active()
            assert target.owner == str(child.pid)
            frame = desktop.capture(expected=target)
            w = VoiceWindow(app)
            activate(w)
            w.choose("Screen")
            w.frame = frame
            draft = "Where is the reading list?"
            put(w.draft, draft)
            w.refresh()
            pump()
            save(w, output / "screen.png")
            p = w.numbers
            if voice:
                say(w, w.mic, "Show numbers.", pump, wait)
            else:
                w.numbers_button.clicked()
            wait(lambda: not w.busy)
            assert p.valid() and p.picture.get_mapped(), w.status.get_text()
            assert len(p.items) == 10 and p.items[2].name == p.items[4].name == "Reading list", p.items
            assert read(w.draft) == draft and frame.png() == w.frame.png()
            assert not w.external.get_mapped()
            save(w, output / "numbers.png")
            assert len(p.picture.layout_badges()) == 8
            for i, (x, y) in enumerate(p.picture.layout_badges()):
                assert p.picture.hit(x, y) == i + 1
            send_keys("Page_Down")
            pump()
            assert p.page == 1 and len(p.buttons) == 2
            w.received("Previous page.")
            assert p.page == 0
            w.received("Number thirty.")
            assert "No click" in w.status.get_text()
            assert p.valid() and not hit.exists()

            def review(trigger, expected, confirm=False, rename=False):
                results = []

                def respond():
                    for dlg in Gtk.Window.list_toplevels():
                        if (
                            isinstance(dlg, Gtk.Dialog)
                            and dlg.get_visible()
                            and dlg.get_title() == "Review numbered control"
                        ):
                            results.append(
                                (
                                    dlg.get_widget_for_response(Gtk.ResponseType.OK)
                                    .get_accessible()
                                    .get_description()
                                    .startswith(f"One click on control {expected} in "),
                                    dlg.get_widget_for_response(Gtk.ResponseType.CANCEL).is_focus(),
                                )
                            )
                            save(dlg, output / f"review-{expected}.png")
                            if rename:
                                (folder / "rename").touch()
                                wait(lambda: (folder / "changed").is_file())
                            dlg.response(Gtk.ResponseType.OK if confirm else Gtk.ResponseType.CANCEL)
                            return False
                    return True

                timer = GLib.timeout_add(200, respond)
                try:
                    trigger()
                    wait(lambda: not w.busy)
                finally:
                    if not results:
                        GLib.source_remove(timer)
                assert results == [(True, True)], (expected, results, w.status.get_text())
                assert read(w.draft) == draft

            if voice:
                review(lambda: say(w, p.mic, "Number three.", pump, wait), 3)
            else:
                review(lambda: w.received("Number three."), 3)
            assert not hit.exists() and p.valid()

            def keyboard():
                send_keys("1")
                pump(0.1)
                send_keys("0")
                pump(0.1)
                send_keys("Return")
                pump(0.1)

            review(keyboard, 10)
            assert p.valid() and p.page == 1
            p.prev.clicked()
            pump()
            review(lambda: p.buttons[4].clicked(), 5, confirm=True, rename=True)
            assert not hit.exists() and not p.active and "Controls changed" in w.status.get_text(), (
                w.status.get_text()
            )
            w.numbers_button.clicked()
            wait(lambda: not w.busy)
            assert p.valid() and p.items[4].name == "Changed reading list", w.status.get_text()
            assert frame.png() == w.frame.png()
            review(lambda: p.buttons[4].clicked(), 5, confirm=True)
            assert hit.read_text().splitlines() == ["5"]
            assert not p.active and w.frame is None and read(w.draft) == draft and w.external.get_mapped()
            print(
                "Verified visible controls, touch targets, paging, default cancel, metadata-only change refusal and one confirmed click"
            )
            w.close()
            pump()
        finally:
            child.terminate()


if __name__ == "__main__":
    fixture(Path(sys.argv[1]))
