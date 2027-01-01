"""Conversation touch checks. Use the real worker with isolated mock devices."""

import time
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk

from codi_voice import audio, engine, paths, talk, talk_history
from codi_voice.ui_parts import put, read


def check(w, other, output, activate, pump, save):
    def wait(predicate):
        deadline = time.monotonic() + 4
        while not predicate():
            assert time.monotonic() < deadline, w.status.get_text()
            pump(0.04)

    def answer(question, history, stop, cpu, *, on_text):
        assert question == "When are we meeting?"
        on_text("We meet at noon. ")
        on_text("Bring your notes.")
        return "We meet at noon. Bring your notes."

    def speak(text, token, *, on_audio, device):
        on_audio(b"\0" * 6400)
        for _ in range(160):
            token.wait(0.05)
            engine.check(token)
        raise AssertionError("The interrupt did not reach speech output.")

    memory = w.talk.memory
    assert not memory.active
    memory.active = True
    with (
        patch.object(w.backend, "chat", side_effect=answer),
        patch.object(w.speaker, "speak", side_effect=speak),
        patch.object(audio, "output_name", return_value="test"),
        patch.object(audio, "capture") as mic,
    ):
        put(w.draft, "When are we meeting?")
        w.primary.clicked()
        wait(lambda: w.talk.speaking)
        assert "Bring your notes" in read(w.result)
        assert w.mic.get_label() == "Interrupt" and w.mic.get_sensitive()
        assert not w.recording
        w.mic.clicked()
        wait(lambda: not w.busy)
        assert len(w.dialogue["Talk"]) == 1 and not read(w.draft)
        assert talk_history.Memory(True).restore() == w.dialogue["Talk"]
        w.clear()
        assert not talk_history.Memory(True).restore()
        assert not read(w.result)
        memory.active = False

        with patch.object(paths, "VAD", Path(__file__)):
            w.hands.set_active(True)
            w.talk.overlap.set_active(True)
            assert w.talk.overlap.get_visible()

            def input_start(listener):
                listener.emit("listening", True)

            with (
                patch.object(talk.speech_gate, "Detector"),
                patch.object(talk.Listener, "start", input_start),
            ):
                put(w.draft, "When are we meeting?")
                w.primary.clicked()
                wait(lambda: w.recording and w.talk.speaking)
                assert "Mic on" in w.status.get_text()
                assert w.mic.get_label() == "Interrupt"
                assert w.cancel.get_visible()
                pump(0.14)
                window = w.get_window()
                root = Gdk.get_default_root_window()
                assert window.get_origin().y + window.get_height() <= root.get_height()
                save(w, output / "Interrupt.png")
                activate(other)
                wait(lambda: not w.busy)
                assert not w.recording and not w.hands.get_active() and not w.talk.overlap.get_active()
                assert "Bring your notes" in read(w.result)
                assert not talk_history.Memory(True).restore()
                activate(w)
        mic.assert_not_called()
    w.clear()
    print("Streaming reply, tap interruption, opt-in history, microphone notice and focus loss passed")
