"""End-to-end local speech and XTest checks on a private display and sound server."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gtk

from codi_voice import archive, cli_keys, desktop, engine, paths, presence, quick_view, settings
from codi_voice.ui_parts import put, read
from tests.device_check import streams
from tests.pointer_ui import isolated


def check(app, out, pump, activate, save_window):
    isolated()
    assert str(paths.HOME).startswith("/tmp/codi-x11.")
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    root = Path(os.environ["CODI_TEST_VOICE_ROOT"])
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    subprocess.run(["pactl", "set-default-source", "qa_speech"], check=True)
    paths.MODELS.symlink_to(root / "models")
    paths.TOOLS.symlink_to(root / "engines")
    app.window = None
    sample = paths.CACHE / "sample.wav"
    engine.Speaker().synthesize("This is a short test of the new microphone button.", sample)
    saved = settings.Settings()
    saved.save(dict(saved.values, microphone="qa_speech", cpu=True, other_days=7))

    def until(check, why, limit=8):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            pump(0.06)
            if check():
                return
        raise AssertionError(why)

    def opened(target):
        q = quick_view.Quick(app, target)
        q.open()
        until(lambda: q.primary.get_sensitive(), "No microphone")
        assert not read(q.draft) and q.phase == "listening"
        assert streams("source-outputs")
        return q

    def hear(q):
        player = subprocess.Popen(["paplay", "-d", "qa_input", str(sample)])
        until(lambda: player.poll() is not None, "No synthetic audio")
        assert player.wait() == 0
        pump(0.5)
        q.finish()
        q.finish()
        until(lambda: not q.busy, "Recognition failed", 55)
        assert q.phase == "review", q.message.get_text()
        assert not q.primary.get_sensitive()
        assert "microphone" in read(q.draft).casefold(), read(q.draft)
        assert not streams("source-outputs")
        until(lambda: q.primary.get_sensitive(), "Cannot paste")

    def review(q, text):
        q.finish()
        until(lambda: not q.busy, "Recognition did not finish")
        assert q.phase == "review", q.message.get_text()
        put(q.draft, text)
        until(lambda: q.primary.get_sensitive(), "No editable draft")

    doc = Gtk.Window(title="Test document")
    doc.set_wmclass("quick-document", "TestDocument")
    field = Gtk.Entry()
    doc.set_default_size(500, 180)
    doc.add(field)
    doc.show_all()
    field.grab_focus()
    target = activate(doc)
    assert not target.terminal
    q = opened(target)
    hear(q)
    save_window(q, out / "quick-review.png")
    assert not field.get_text() and not q.session
    put(q.draft, "Revised passage")
    q.primary.clicked()
    until(lambda: q.phase == "closed", "Document paste failed")
    assert field.get_text() == "Revised passage" and not q.keys
    data = list(paths.RECORDINGS.iterdir())
    assert len(data) == 1 and archive.metadata(data[0])["days"] == 7
    with patch("codi_voice.audio.recognize", return_value="A new take."):
        q = opened(activate(doc))
        q.cancel()
        assert q.busy and q.phase == "stopping" and not q.get_visible()
        q.finish()
        until(lambda: not q.busy and not streams("source-outputs"), "A cancelled microphone stayed open")
        assert q.phase == "closed"
        assert len(list(paths.RECORDINGS.iterdir())) == 2 and field.get_text() == "Revised passage"
        q = opened(activate(doc))
        review(q, "Must not paste")
        q.primary.clicked()
        other = Gtk.Window(title="Switched destination")
        second = Gtk.Entry()
        other.add(second)
        other.show_all()
        other.present()
        until(lambda: q.phase == "review", "A changed destination was accepted")
        assert not second.get_text() and field.get_text() == "Revised passage"
        assert read(q.draft) == "Must not paste"
        q.cancel()
        other.destroy()
        q = opened(activate(doc))
        review(q, "Locked draft")
        q.primary.clicked()
        presence.current.invalidate(False)
        until(lambda: q.phase == "closed", "Lock did not cancel a queued paste")
        assert field.get_text() == "Revised passage"
    print("Verified real speech, saved audio, editable text, fresh drafts, Cancel, focus loss and lock.")

    # Inert raw-mode input logger in the disposable HOME. No real assistant,
    # account, shell interpretation or provider connection is involved.
    stub = paths.HOME / ".local/share/codex/versions/fixture/bin/codex"
    stub.parent.mkdir(parents=True)
    shutil.copy2(Path(sys.executable).resolve(), stub)
    program = paths.HOME / "observe.py"
    received = paths.HOME / "received"
    program.write_text(
        "import os, sys, tty\n"
        "tty.setraw(0)\n"
        "with open(sys.argv[1], 'wb', buffering=0) as out:\n"
        "    while block := os.read(0, 2048):\n"
        "        out.write(block)\n"
        "        if b'\\x03' in block: break\n"
    )

    def activate_command_target(dest):
        desktop.bring_forward(dest)
        until(lambda: desktop.active() == dest, "Could not activate the test destination")
        return dest

    terminal = subprocess.Popen(
        [
            "xfce4-terminal",
            "--disable-server",
            "--maximize",
            "--execute",
            str(stub),
            "-I",
            "-S",
            str(program),
            str(received),
        ]
    )
    try:
        until(received.exists, "No test terminal")
        pump(0.35)
        term = desktop.active()
        assert term.terminal and cli_keys.foreground(term).product == "Codex"

        def latest():
            return received.read_bytes().removeprefix(b"Unsent draft")

        with patch("codi_voice.audio.recognize", return_value="CLI draft."):
            # A focus change after paste must disarm both shortcuts.
            q = opened(term)
            review(q, "Unsent draft")
            q.primary.clicked()
            until(lambda: q.keys is not None, "Missing terminal controls")
            assert received.read_bytes() == b"Unsent draft"
            abandoned = q.keys
            activate_command_target(target)
            abandoned.send("Enter")
            until(lambda: q.phase == "closed", "Stale terminal controls survived a focus change")
            assert received.read_bytes() == b"Unsent draft"
            term = activate_command_target(term)
            q = opened(term)
            review(q, "One\r\n  line\twith\x1b controls")
            q.primary.clicked()
            until(lambda: q.keys is not None, "Missing touch keys")
            assert latest() == b"One line with controls", latest()
            save_window(q.keys, out / "quick-keys.png")
            assert desktop.active() == term
            keys = q.keys
            keys.enter.clicked()
            keys.enter.clicked()
            pump(0.25)
            assert latest() == b"One line with controls\r"
            keys.interrupt.clicked()
            until(lambda: terminal.poll() is not None, "No received interrupt")
            assert latest() == b"One line with controls\r\x03"
            assert q.phase == "closed" and not q.keys
    finally:
        if terminal.poll() is None:
            terminal.terminate()
        terminal.wait(timeout=5)
        doc.destroy()
    print("Verified foreground CLI, one-line paste, one explicit Enter and one Ctrl+C on a raw test TTY.")
