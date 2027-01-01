"""Real cross-process editing checks in a disposable X11 session only."""

from __future__ import annotations

import ctypes as c
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from codi_voice import desktop, insertion, shortcut
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow
from tests.desktop_check import pump, save_window

INSERT = "Voice draft ✓"


def helper():
    window = Gtk.Window(title="Writing test")
    window.set_default_size(700, 280)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    window.add(box)
    entry = Gtk.Entry()
    box.add(entry)
    entry.set_text("Before ")
    field = Gtk.Entry()
    box.add(field)
    secret = Gtk.Entry()
    secret.set_visibility(False)
    box.add(secret)
    output = Path(os.environ["GUI_TEST"]) / "field.txt"

    def command(*_):
        cmd = sys.stdin.readline().strip()
        if cmd == "edit":
            entry.set_text("Before " + "x" * len(INSERT))
            entry.set_position(-1)
        if cmd == "secret":
            secret.grab_focus()
        if cmd == "focus":
            field.grab_focus()
        return bool(cmd)

    GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, command)
    entry.connect("changed", lambda entry: output.write_text(entry.get_text()))
    window.show_all()
    window.present()
    entry.grab_focus()
    entry.set_position(-1)
    GLib.timeout_add_seconds(50, lambda: os._exit(0))
    Gtk.main()


def respond(prefix, action, save=None):
    deadline = time.monotonic() + 2

    def press():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_visible():
                if (dlg.get_title() or "").startswith(prefix):
                    if save:
                        save_window(dlg, save)
                    dlg.response(action)
                    return False
                if time.monotonic() > deadline:
                    dlg.response(Gtk.ResponseType.CANCEL)
                    return False
        return time.monotonic() < deadline

    GLib.timeout_add(160, press)


def chord(down):
    # On the disposable display only, hold Ctrl + Shift + F8.
    x11 = c.CDLL("libX11.so.6")
    xt = c.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = c.c_void_p
    display = c.c_void_p(x11.XOpenDisplay(None))
    assert display.value
    try:
        keys = (0xFFE3, 0xFFE1, Gdk.KEY_F8)
        for key in keys if down else reversed(keys):
            code = x11.XKeysymToKeycode(display, key)
            assert code > 0
            xt.XTestFakeKeyEvent(display, code, int(down), 0)
        x11.XSync(display, 0)
    finally:
        x11.XCloseDisplay(display)


def ptt(owner, target):
    owner.options["push_to_talk"] = True
    owner.push.configure()
    assert owner.push.binding, owner.status.get_text()
    try:
        competing = shortcut.Binding(lambda: None, lambda: None, lambda: None)
    except RuntimeError as exc:
        assert "in use" in str(exc)
    else:
        competing.close()
        raise AssertionError("the shortcut was registered twice")
    assert owner.push.binding
    seen = []

    def mic():
        seen.append(owner.recording)
        owner.recording = not owner.recording
        owner.busy = owner.recording

    with patch.object(owner, "toggle_mic", side_effect=mic):
        owner.hide()
        pump(0.5)
        assert desktop.active() == target
        try:
            chord(True)
            pump(1.35)
            assert seen == [False] and owner.push.foreground(), (seen, owner.status.get_text())
        finally:
            chord(False)
            pump(0.3)
        assert seen == [False, True], seen
        assert not owner.busy and not owner.recording
        assert owner.original == target
        owner.busy = True
        chord(True)
        pump(0.18)
        chord(False)
        pump(0.2)
        owner.busy = False
        assert seen == [False, True]
    owner.options["push_to_talk"] = False
    owner.push.configure()
    assert not owner.push.binding
    print("Push-to-talk from another app, key repeat, release, busy window and conflict tests passed")


def spoken(owner, root, output):
    from codi_voice import engine, paths, vocabulary

    assert os.getenv("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    with (
        patch.object(paths, "MODELS", root / "models"),
        patch.object(paths, "PCM", root / "engines" / "pulse" / "codi-pcm"),
        patch.object(paths, "WHISPER", root / "engines" / "whisper" / "whisper-cli"),
        patch.object(paths, "VOICE", root / "models" / paths.VOICE.name),
    ):
        before = set(paths.RECORDINGS.iterdir())
        owner.options.update(microphone="qa_speech", push_to_talk=True)
        owner.words = vocabulary.Vocabulary(active="Development")
        owner.push.configure()
        sample = paths.CACHE / "test.wav"
        engine.Speaker().synthesize(
            "The project is called Aurora. Morgan will review the design on Friday.", sample
        )
        owner.hide()
        pump(0.45)
        playback = None
        seen = False
        try:
            chord(True)
            for _ in range(55):
                pump(0.1)
                if owner.recording and owner.status.get_text().startswith("Listening"):
                    break
            assert owner.recording and owner.push.foreground(), owner.status.get_text()
            playback = subprocess.Popen(["paplay", "-d", "qa_input", sample])
            for _ in range(100):
                pump(0.1)
                if owner.live_text.get_text() and not seen:
                    assert not read(owner.draft)
                    seen = True
                    save_window(owner, output / "Preview.png")
                if playback.poll() is not None:
                    break
            assert playback.poll() == 0 and seen and owner.recording, owner.status.get_text()
            pump(0.45)
        finally:
            chord(False)
            engine.terminate(playback)
        for _ in range(105):
            pump(0.1)
            if not owner.busy and not owner.recording:
                break
        assert "friday" in read(owner.draft).lower(), (owner.status.get_text(), read(owner.draft))
        assert not owner.recording and not owner.busy and not owner.live_text.get_visible()
        new = set(paths.RECORDINGS.iterdir()) - before
        assert len(new) == 1 and (new.pop() / "Microphone.wav").stat().st_size > 80000
        assert owner.undo_voice.get_sensitive()
        owner.undo_voice.clicked()
        assert not read(owner.draft)
        owner.options.update(microphone="", push_to_talk=False)
        owner.push.configure()
        print(
            "Virtual speech via held shortcut, live preview, verified draft, single recording and undo passed"
        )


def run(app, output):
    insertion.interface()
    proc = subprocess.Popen([sys.executable, "-um", "tests.input_ui"], stdin=subprocess.PIPE, text=True)
    dest = output / "field.txt"
    try:
        pump(0.72)
        target = desktop.active()
        assert target.owner == str(proc.pid)
        owner = VoiceWindow(app, target)
        owner.present()
        pump()

        ptt(owner, target)
        if root := os.getenv("CODI_TEST_VOICE_ROOT"):
            spoken(owner, Path(root), output)

        def send():
            put(owner.draft, INSERT)
            respond("Review paste", Gtk.ResponseType.OK)
            owner.primary.clicked()
            pump(1.2)
            assert not read(owner.draft) and owner.last_paste.get_visible(), owner.status.get_text()
            assert dest.read_text() == "Before " + INSERT
            assert owner.undo_available, owner.status.get_text()

        def undo():
            respond("Last paste", Gtk.ResponseType.APPLY, output / "Undo.png")
            owner.last_paste.clicked()
            pump(0.9)

        send()
        undo()
        assert dest.read_text() == "Before " and read(owner.draft) == INSERT, owner.status.get_text()
        assert not owner.inserted
        send()
        proc.stdin.write("edit\n")
        proc.stdin.flush()
        pump(0.22)
        undo()
        assert dest.read_text() == "Before " + "x" * len(INSERT)
        assert not read(owner.draft) and not owner.undo_available and owner.inserted
        respond("Last paste", Gtk.ResponseType.OK)
        owner.last_paste.clicked()
        pump()
        assert read(owner.draft) == INSERT
        print("Verified paste, undo, rejection of an equal-length change and recovery passed")
        owner.hide()
        pump(0.4)
        proc.stdin.write("secret\n")
        proc.stdin.flush()
        pump()
        assert desktop.active() == target
        try:
            insertion.prepare(target, INSERT)
        except insertion.ProtectedField:
            pass
        else:
            raise AssertionError("Password field must block the paste")
        print("Password fields excluded from paste inspection")
        owner.present()
        pump()
        owner.leave()
        owner.destroy()
    finally:
        proc.terminate()
        proc.wait(timeout=3)


if __name__ == "__main__":
    if os.getenv("CODI_TEST_DISPLAY") != os.getenv("DISPLAY") or os.getenv("DISPLAY") in (
        None,
        ":0",
        ":0.0",
    ):
        raise RuntimeError("Use an isolated test session.")
    Gdk.set_program_class("TestWriter")
    helper()
