"""Entry point for the Codi Voice desktop app and local installation checks."""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import sys
import threading

from . import __version__, paths


def doctor(probe=False):
    success = True
    for p in (
        paths.WHISPER,
        paths.NEMO,
        paths.NEMOTRON,
        paths.LLAMA,
        paths.OCR,
        paths.MODEL,
        paths.PROJECTOR,
        paths.VOICE,
        paths.SEGMENTATION,
        paths.EMBEDDING,
        paths.MODELS / "en_US-ljspeech-medium.onnx.json",
        paths.MODELS / "ggml-small.en-q5_1.bin",
        paths.MODELS / "ggml-base.en-q5_1.bin",
    ):
        ok = p.is_file() and p.stat().st_size > 0
        success &= ok
        print("Ready  " if ok else "Missing", p.name)
    for cmd in ("parec", "paplay", "pactl", "xprop"):
        ok = bool(shutil.which(cmd))
        success &= ok
        print("Ready  " if ok else "Missing", cmd)
    for module in ("piper_tts", "numpy", "sherpa_onnx", "websockets", "gi", "cairo"):
        ok = importlib.util.find_spec(module) is not None
        success &= ok
        print("Ready  " if ok else "Missing", module)
    if probe:
        from . import bridge

        for name in bridge.PROVIDERS:
            try:
                with bridge.connect(name, threading.Event()) as conn:
                    model = conn.start(True)
                    print(f"{name} ready for an isolated request with {model}")
            except Exception as e:  # noqa: BLE001 - report both unavailable providers
                print(name, "unavailable", str(e)[:150])
                success = False
    return 0 if success else 1


def gui():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk

    from . import desktop, ui_parts
    from .recording_view import recordings
    from .window import VoiceWindow

    class Codi(Gtk.Application):
        def __init__(self):
            super().__init__(
                application_id="io.github.ccdavidcc.CodiVoice",
                flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
            )
            self.window = None

        def do_startup(self):
            Gtk.Application.do_startup(self)
            ui_parts.setup_styles()

        def do_command_line(self, invocation):
            args = invocation.get_arguments()[1:]
            if "--stop" in args:
                if self.window:
                    self.window.abort()
                return 0
            if self.window and self.window.busy:
                if "--dictate" in args and self.window.mode == "Dictate" and self.window.recording:
                    self.window.toggle_mic()
                elif not self.window.pending_capture:
                    self.window.present()
                return 0
            try:
                previous = desktop.active()
            except RuntimeError, OSError:
                previous = None
            if not self.window:
                self.window = VoiceWindow(self, previous)
            elif previous:
                self.window.original = previous
            w = self.window
            for option, mode in (
                ("--screen", "Screen"),
                ("--talk", "Talk"),
                ("--dictate", "Dictate"),
                ("--notes", "Meeting"),
                ("--chats", "Chats"),
            ):
                if option in args:
                    w.choose(mode)
                    break
            w.refresh()
            w.present()
            if "--dictate" in args:
                GLib.idle_add(w.toggle_mic)
            elif "--recordings" in args:
                GLib.idle_add(recordings, w)
            return 0

    GLib.set_application_name("Codi Voice")
    GLib.set_prgname("codi-voice")
    Gdk.set_program_class("CodiVoice")
    return Codi().run(["codi-voice", *sys.argv[1:]])


def main():
    parser = argparse.ArgumentParser(prog="codi-voice")
    parser.add_argument("--version", action="version", version=__version__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dictate", action="store_true", help="start or finish a dictation")
    group.add_argument("--screen", action="store_true", help="open Screen without taking a picture")
    group.add_argument("--notes", action="store_true", help="open Meeting without recording")
    group.add_argument("--talk", action="store_true", help="open Talk")
    group.add_argument("--chats", action="store_true", help="browse saved QCodex and Codex chats")
    group.add_argument("--recordings", action="store_true", help="browse saved local audio")
    group.add_argument("--stop", action="store_true", help="cancel a running operation")
    group.add_argument(
        "--doctor", action="store_true", help="check local files without using the microphone"
    )
    group.add_argument(
        "--probe-assistants",
        action="store_true",
        help="open empty temporary sessions without submitting prompts",
    )
    opts = parser.parse_args()
    os.umask(0o077)
    paths.prepare()
    if opts.doctor or opts.probe_assistants:
        return doctor(opts.probe_assistants)
    return gui()


if __name__ == "__main__":
    sys.exit(main())
