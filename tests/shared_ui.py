"""Short-turn privacy and touchscreen behavior on the scratch display."""

from unittest.mock import patch

from gi.repository import Gdk

from codi_voice import audio, engine, policy, shared


def check(w, output, pump, save_window, activate):
    def finish(finish, stop, meter, ready):
        meter("00:01", {audio.MIC: 0.48})
        while not finish.wait(0.02):
            engine.check(stop)
        engine.check(stop)
        ready()
        return "On a rainy afternoon, the little robot found a very small door."

    with (
        patch.object(policy, "current", policy.current.temporary()),
        patch.object(audio, "short_take", side_effect=finish) as capture,
        patch.object(shared, "CLEAR_AFTER", 1),
    ):
        pad = shared.Shared(w.get_application())
        activate(pad)
        assert pad.is_active() and not pad.operation and not capture.called
        save_window(pad, output / "Shared.png")
        pad.listen.clicked()
        pump(0.16)
        assert capture.call_count == 1 and pad.operation == "record"
        pad.listen.clicked()
        pump(0.33)
        assert not pad.operation and "robot" in pad.text.get_text()
        assert not pad.text.get_selectable() and not hasattr(pad, "chat")
        assert pad.get_size().height < Gdk.get_default_root_window().get_height()
        save_window(pad, output / "Shared-reading.png")
        before = pad.prompt.get_text()
        pad.other.clicked()
        assert not pad.text.get_text() and pad.prompt.get_text() != before
        pad.toggle()
        pump(0.11)
        activate(w)
        pump(0.16)
        assert not pad.token and not pad.operation and not pad.text.get_text()
        activate(pad)
        pad.toggle()
        pump(0.16)
        pad.toggle()
        pump(0.21)
        assert pad.text.get_text()
        pump(1.93)
        assert not pad.text.get_text() and not pad.operation
        pad.close()
        pump(0.15)
        assert capture.call_count == 3
        policy.current = policy.Policy("shared", frozenset(), (), ())
        muted = shared.Shared(w.get_application())
        activate(muted)
        muted.toggle()
        muted.choices[2].clicked()
        muted.reveal.clicked()
        assert muted.prompt.get_text() == shared.RIDDLES[0][1]
        muted.other.clicked()
        assert muted.prompt.get_text() == shared.RIDDLES[1][0] and not muted.revealed
        assert not muted.listen.get_visible() and capture.call_count == 3
        muted.close()
        activate(w)
        print(
            "Shared practice passed audio controls, focus loss, timer, next person and disabled microphone"
        )


def managed(w, output, pump, save_window, activate):
    """Check hidden controls and direct callbacks on the same synthetic desktop."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from codi_voice import bridge, desktop, paths
    from codi_voice.window import VoiceWindow

    config = policy.parse('{"version":1,"profile":"managed","recording_days":7}')
    with (
        TemporaryDirectory() as home,
        patch.object(paths, "DATA", Path(home)),
        patch.object(paths, "RECORDINGS", paths.private(Path(home) / "recordings")),
        patch.object(policy, "current", config),
        patch.object(bridge, "connect") as connect,
        patch.object(audio, "inputs") as mic,
    ):
        view = VoiceWindow(w.get_application())
        activate(view)
        assert view.options["meeting_days"] == view.options["other_days"] == 7
        assert not view.mic.get_mapped()
        assert not view.spellings.get_visible() and not view.words.projects
        view.options["push_to_talk"] = True
        view.push.configure()
        assert view.push.binding is None
        assert not view.primary.get_visible() and not view.save_button.get_visible()
        assert not view.external.get_visible()
        assert not view.tabs["Chats"].get_visible() and not view.tabs["Screen"].get_visible()
        view.choose("Screen")
        view.choose("Chats")
        assert view.mode == "Dictate"
        view.external_dialog()
        view.toggle_mic()
        view.paste_back()
        view.save()
        view.capture_window()
        assert not view.busy and not view.recording
        for command in (
            lambda: desktop.capture(),
            lambda: desktop.windows(None),
            lambda: desktop.paste(None, "text"),
            lambda: desktop.reviewed_click(None, None),
        ):
            try:
                command()
                raise AssertionError("control should be blocked")
            except PermissionError:
                pass
        view.choose("Meeting")
        assert view.mode == "Meeting"
        assert not view.file_button.get_visible() and not view.system_audio.get_visible()
        view.choose("Talk")
        assert not view.hands.get_visible()
        pump(0.3)
        save_window(view, output / "Managed.png")
        assert view.get_size().width <= Gdk.get_default_root_window().get_width()
        mic.assert_not_called()
        connect.assert_not_called()
        view.close()
        pump(0.25)

    history = policy.parse('{"version":1,"profile":"managed","providers":["Codex"]}')
    with (
        patch.object(policy, "current", history),
        patch.object(bridge, "connect", side_effect=RuntimeError("Offline fixture.")) as connect,
    ):
        view = VoiceWindow(w.get_application())
        activate(view)
        view.choose("Chats")
        pump(0.48)
        p = view.chat
        assert p.product == "Codex" and list(p.choices) == ["Codex"]
        assert connect.call_count == 1 and connect.call_args.args[0] == "Codex"
        assert not p.primary.get_visible() and not p.switcher.get_visible()
        assert not p.compose.get_visible() and not p.mic.get_visible() and not view.chat_new.get_visible()
        assert not view.activity_button.get_visible()
        p.work()
        p.switch("QCodex")
        p.terminals.open()
        p.review()
        assert not p.terminals.enabled and connect.call_count == 1
        view.close()
        pump(0.18)
    activate(w)
    print(
        "Managed desktop denied capture, agent writes, paste, click, file actions and disallowed accounts"
    )
