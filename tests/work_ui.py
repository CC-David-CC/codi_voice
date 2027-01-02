"""Real touch controls over a disposable, bounded app-server fixture."""

import os
import subprocess
import threading
import time
import wave
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import activity, bridge, engine, paths, work_view
from codi_voice.ui_parts import put, read
from tests.test_activity import Server


def hear_status(dialog, pump, ready):
    """Check the actual reply on an isolated sink with a disposable synthetic job."""
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-sink"], text=True).strip() == "qa_output"
    raw, wav = paths.CACHE / "reply.raw", paths.CACHE / "reply.wav"
    with (
        patch.object(dialog.owner, "speaker", engine.Speaker()),
        raw.open("wb") as output,
        subprocess.Popen(
            [
                "parec",
                "--device=qa_output.monitor",
                "--raw",
                "--rate=16000",
                "--format=s16le",
                "--channels=1",
                "--latency-msec=40",
            ],
            stdout=output,
        ) as monitor,
    ):
        try:
            pump(0.25)
            assert monitor.poll() is None
            dialog.ask_button.clicked()
            ready()
            pump(0.45)
        finally:
            engine.terminate(monitor)
    assert dialog.request and dialog.request.read and dialog.report, (
        dialog.entry.get_text(),
        dialog.status.get_text(),
    )
    assert dialog.report.head.chat.nickname == "Astra" and not dialog.action
    pcm = raw.read_bytes()
    assert len(pcm) > 32000
    with wave.open(str(wav), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "pcm"))
        stream.writeframes(pcm)
    text = engine.transcribe(wav, threading.Event(), cpu=True)
    assert "latest build" in text.casefold(), text
    print("Verified spoken answer on private output", text)


def voice(dialog, root, pump, ready, question, kind):
    assert os.getenv("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    with (
        patch.object(paths, "MODELS", root / "models"),
        patch.object(paths, "PCM", root / "engines" / "pulse" / "codi-pcm"),
        patch.object(paths, "WHISPER", root / "engines" / "whisper" / "whisper-cli"),
        patch.object(paths, "VOICE", root / "models" / paths.VOICE.name),
        patch.dict(dialog.owner.options, microphone="qa_speech"),
    ):
        sample = paths.CACHE / "ask.wav"
        engine.Speaker().synthesize(question, sample)
        dialog.select("all")
        before_calls = dialog.board
        paths.private(paths.RECORDINGS)
        before = set(paths.RECORDINGS.iterdir())
        dialog.mic.clicked()
        playback = None
        try:
            for _ in range(58):
                pump(0.1)
                if "Listening." in dialog.status.get_text():
                    break
            assert "Listening." in dialog.status.get_text(), dialog.status.get_text()
            assert not dialog.ask_button.get_sensitive()
            playback = subprocess.Popen(["paplay", "-d", "qa_input", sample])
            for _ in range(100):
                pump(0.1)
                if playback.poll() is not None:
                    break
            assert playback.poll() == 0
            pump(0.55)
        finally:
            dialog.mic.clicked()
            engine.terminate(playback)
        for _ in range(200):
            pump(0.1)
            if not dialog.busy:
                break
        assert dialog.board is before_calls
        assert dialog.entry.get_text().strip(), (
            dialog.entry.get_text(),
            dialog.status.get_text(),
        )
        assert dialog.filter == "all" and not dialog.request
        print("Spoken Work transcript", dialog.entry.get_text())
        if kind == "spoken":
            hear_status(dialog, pump, ready)
        else:
            dialog.ask_button.clicked()
            ready()
        if kind in ("Astra", "spoken"):
            assert dialog.report and dialog.report.head.chat.nickname == "Astra", (
                dialog.entry.get_text(),
                dialog.status.get_text(),
            )
        else:
            assert dialog.filter == kind and dialog.board is not before_calls, (
                kind,
                dialog.entry.get_text(),
                dialog.status.get_text(),
            )
        assert not dialog.action
        new = set(paths.RECORDINGS.iterdir()) - before
        assert len(new) == 1
        folder = new.pop()
        assert folder.name.endswith("Chats") and (folder / "Microphone.wav").stat().st_size > 50000
        print(
            f"Spoken Work question ({kind}), local recognition, review before Ask and one saved Chats take passed"
        )


def check(w, output, pump, save):
    server = Server()
    answers = []
    pane = w.chat

    @contextmanager
    def connect(product, token, **kwargs):
        assert product == server.product
        yield server

    def wait():
        limit = time.monotonic() + 4
        while w.busy:
            assert time.monotonic() < limit
            pump(0.04)
        pump(0.12)

    def inspect():
        dialog = work_view.Work(pane)
        dialog.dlg.show_all()
        dialog.sync()
        dialog.reload()

        def ready():
            end = time.monotonic() + 25
            while dialog.busy:
                assert time.monotonic() < end
                pump(0.06)
            pump(0.14)

        def ask(question):
            dialog.entry.set_text(question)
            dialog.ask_button.clicked()
            ready()

        try:
            ready()
            assert dialog.board and dialog.board.live
            assert len(dialog.rows.get_children()) == 3
            assert dialog.dlg.get_size().width <= Gdk.get_default_root_window().get_width()
            with (
                patch.object(w.settings.document, "repair", True),
                patch.object(work_view.audio, "inputs") as inputs,
                patch.object(dialog, "run") as run,
            ):
                assert dialog.dlg.is_active()
                dialog.mic.clicked()
                assert "Settings" in dialog.status.get_text()
                inputs.assert_not_called()
                run.assert_not_called()
                assert not dialog.busy
            if os.getenv("CODI_TEST_VOICE_ROOT") and os.getenv("CODI_TEST_WORK"):
                for question, kind in (
                    ("Which projects are waiting on me?", "waiting"),
                    ("What is Astra working on?", "Astra"),
                    ("Which GPU workers are waiting for instructions?", "gpu_waiting"),
                    ("Tell me what Astra is working on.", "spoken"),
                ):
                    voice(dialog, Path(os.environ["CODI_TEST_VOICE_ROOT"]), pump, ready, question, kind)
            ask("Which projects are waiting on me?")
            assert len(dialog.rows.get_children()) == 1
            assert "Waiting" in dialog.filters["waiting"].get_label()
            before_calls = len([x for x, _ in server.calls if x == "thread/list"])
            ask("Which GPU workers are waiting for instructions?")
            assert len([x for x, _ in server.calls if x == "thread/list"]) > before_calls
            assert dialog.filter == "gpu_waiting" and dialog.filters["gpu"].get_active()
            assert len(dialog.buttons) == 1 and next(iter(dialog.buttons))[-1] == "2"
            assert "Hardware availability is unknown" in read(dialog.text)
            assert "Needs approval" in read(dialog.text)
            assert dialog.dlg.get_size().width <= Gdk.get_default_root_window().get_width()
            save(dialog.dlg, output / "Work-gpu.png")
            dialog.refresh.clicked()
            ready()
            assert dialog.filter == "gpu_waiting" and len(dialog.buttons) == 1
            dialog.filters["gpu"].clicked()
            assert dialog.filter == "gpu" and dialog.filters["gpu"].get_active()
            ask("While his Astra working on,")
            assert dialog.report.head.chat.nickname == "Astra"
            assert not dialog.request.read and not dialog.action
            ask("What is Astra working on?")
            assert dialog.report.head.chat.nickname == "Astra"
            assert dialog.buttons[dialog.report.head.chat.key].get_active()
            assert len(dialog.rows.get_children()) == 3
            assert "latest build" in read(dialog.text)
            dialog.filters["all"].clicked()
            ask("Read me the last three failed tests")
            assert "test_voice" in read(dialog.text)
            assert answers and "test_build" in answers[-1]
            assert "private-argument" not in answers[-1]
            dialog.modes["changes"].clicked()
            ready()
            assert "panel.py" in read(dialog.text)
            assert dialog.dlg.get_size().height < Gdk.get_default_root_window().get_height()
            save(dialog.dlg, output / "Work.png")
            dialog.follow.clicked()
            assert pane.follows.has(dialog.report.head)
            assert dialog.following.get_visible()
            assert "1" in dialog.following.get_label()
            dialog.follow.clicked()
            assert not pane.follows.pending and not dialog.following.get_visible()
            dialog.follow.clicked()
            current = dialog.report.head
            pane.follows.failures[pane.follows.key(current)] = 2

            def descend(root):
                yield root
                if isinstance(root, Gtk.Container):
                    for child in root.get_children():
                        yield from descend(child)

            removed = []

            def unfollow():
                dlg = next(
                    (
                        d
                        for d in Gtk.Window.list_toplevels()
                        if d.get_visible() and d.get_title() == "Following"
                    ),
                    None,
                )
                if dlg is None:
                    return True
                try:
                    labels = [d.get_text() for d in descend(dlg) if isinstance(d, Gtk.Label)]
                    assert any("Retrying" in t for t in labels) and any("Astra" in t for t in labels)
                    assert dlg.get_size().height < Gdk.get_default_root_window().get_height()
                    save(dlg, output / "Work-following.png")
                    next(
                        d for d in descend(dlg) if isinstance(d, Gtk.Button) and d.get_label() == "Unfollow"
                    ).clicked()
                    removed.append(True)
                finally:
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False

            GLib.timeout_add(240, unfollow)
            dialog.following.clicked()
            pump(0.16)
            assert removed and not pane.follows.pending and not pane.follows.failures
            assert not dialog.following.get_visible()
            with patch.object(work_view, "confirm", return_value=False):
                dialog.interrupt.clicked()
                assert not dialog.action
            ask("Tell the 4090 worker to continue the benchmark.")
            assert dialog.accept.get_label() == "Use draft" and "continue the benchmark" in read(
                dialog.text
            )
            dialog.rows.get_children()[1].clicked()
            ready()
            assert not dialog.request and "continue the benchmark" not in read(dialog.text)
            ask("Tell Astra to run a test")
            dialog.entry.set_text("Tell Astra to run another test")
            assert not dialog.request and not dialog.accept.get_sensitive()
            ask("Tell Aurora to inspect the logs")
            assert dialog.pending and len(dialog.rows.get_children()) == 3
            dialog.rows.get_children()[1].clicked()
            ready()
            assert dialog.request and dialog.report.head.chat.nickname == "Astra"
            dialog.rows.get_children()[2].clicked()
            ready()
            assert not dialog.request and not dialog.pending
            dialog.select("waiting")
            ask("Read me the results when the job finishes.")
            assert dialog.pending and len(dialog.rows.get_children()) == 3
            ask("Tell a missing worker to go home")
            assert dialog.report is None and not dialog.accept.get_sensitive()
        finally:
            dialog.close()
            dialog.dlg.destroy()
            pump(0.15)

    with (
        patch.object(bridge, "connect", connect),
        patch.object(w.speaker, "speak", side_effect=lambda text, _: answers.append(text)),
    ):
        w.choose("Chats")
        wait()
        assert w.activity_button.get_visible()
        inspect()
        assert not any(
            method in ("turn/interrupt", "turn/start", "turn/steer") for method, _ in server.calls
        )
        put(pane.draft, "keep this unsent draft")
        cls = work_view.Work

        def scenario(p):
            dlg = cls(p)

            def ask():
                if not dlg.board:
                    return True
                dlg.entry.set_text("Tell Astra to check the next build.")
                dlg.ask()

                def accept():
                    if dlg.busy:
                        return True
                    dlg.dlg.response(Gtk.ResponseType.OK)
                    return False

                GLib.timeout_add(100, accept)
                return False

            GLib.timeout_add(100, ask)
            return dlg

        with patch.object(work_view, "Work", side_effect=scenario):
            w.activity_button.clicked()
        wait()
        assert read(pane.draft) == "check the next build", (
            read(pane.draft),
            w.status.get_text(),
            pane.view and pane.view.chat.title,
            pane.reviewing,
        )
        assert pane.view.chat.nickname == "Astra"
        assert not any(m in ("turn/start", "turn/steer") for m, _ in server.calls)
        head = activity.head(server, pane.view.chat)
        pane.follows.toggle(head)

        def check_now():
            if pane.follows.timer:
                GLib.source_remove(pane.follows.timer)
            pane.follows.tick()
            end = time.monotonic() + 4
            while pane.follows.worker:
                assert time.monotonic() < end
                pump(0.04)
            wait()

        pane.cancel_watch()
        calls_before = len(server.calls)
        count_before = len(answers)
        with patch.object(bridge, "connect", side_effect=ConnectionError("temporary disconnect")):
            for _ in range(5):
                pane.follows.retry()
                check_now()
                assert pane.follows.has(head) and pane.follows.retry_at
        assert len(answers) == count_before
        # A new turn started during the outage. Only the original may be read.
        server.current = "newer"
        original = server.call

        def recovered(method, *args):
            result = original(method, *args)
            if method == "thread/turns/list":
                result["data"][1].update(id=head.turn)
            return result

        with patch.object(server, "call", side_effect=recovered):
            pane.follows.retry()
            check_now()
        assert (
            len(answers) == count_before + 1
            and "Previously completed." in answers[-1]
            and not pane.follows.pending
        )
        assert not any(m.startswith("turn/") for m, _ in server.calls[calls_before:])
        print(
            "Work reconnect recovered one earlier reply after five missed checks without replaying a request"
        )
        assert pane.follows.knows(head.chat, head.turn)
        pane.new()
        assert read(pane.draft) == "keep this unsent draft"
        w.choose("Dictate")
        assert not w.activity_button.get_visible()
        print(
            "Work filters, spoken tests, edits, review cancellation, follow once and isolated drafts passed"
        )
