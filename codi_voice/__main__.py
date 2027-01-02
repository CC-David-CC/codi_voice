"""Entry point for the Codi Voice desktop app and local installation checks."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from . import __version__, paths, policy


def doctor(probe=False):
    from . import health

    success = True
    for _, name, ok in health.requirements():
        success &= ok
        print("Ready  " if ok else "Missing", name)
    if health.cohere_status() != "optional":
        from . import cohere_asr

        ok = cohere_asr.available()
        print("Ready  " if ok else "Invalid", cohere_asr.MODEL)
        success &= ok
    if paths.PARAKEET.exists():
        from . import meeting_asr

        ok = meeting_asr.available()
        print("Ready  " if ok else "Invalid", paths.PARAKEET.name)
        success &= ok
    if paths.MULTIVOICE.exists() or paths.MULTIVOICE.with_suffix(".onnx.json").exists():
        from . import voices

        ok = voices.ready()
        print("Ready  " if ok else "Invalid", paths.MULTIVOICE.name)
        success &= ok
    if paths.VAD.exists() or paths.VAD.is_symlink():
        from .speech_gate import Detector

        try:
            Detector()
            ok = True
        except Exception:
            ok = False
        print("Ready  " if ok else "Invalid", paths.VAD.name)
        success &= ok
    if probe:
        from . import bridge

        if not policy.current.providers:
            print("The current profile does not allow app-server connections.")
            return 2
        for name in policy.current.providers:
            try:
                with bridge.connect(name, threading.Event()) as conn:
                    if policy.allowed("agent_tasks"):
                        model = conn.start(policy.allowed("share_image"))
                        print(f"{name} ready for an isolated request with {model}")
                    else:
                        print(f"{name} connected for reading history.")
            except Exception as e:  # noqa: BLE001 - report both unavailable providers
                print(name, "unavailable", str(e)[:150])
                success = False
    return 0 if success else 1


def storage_error():
    """Tell a graphical user why the normal window could not start."""
    if not os.environ.get("DISPLAY"):
        return
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        if not Gtk.init_check(None)[0]:
            return
        dlg = Gtk.MessageDialog(
            title="Codi Voice",
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            text="Codi could not open its private folders.",
        )
        dlg.format_secondary_text(
            "Check the account’s folder access and free space. Codi did not start a recording. You can check the installation without opening a meeting or an assistant."
        )
        dlg.add_button("Close", Gtk.ResponseType.CLOSE)
        dlg.add_button("Check setup", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.CLOSE)
        try:
            if dlg.run() == Gtk.ResponseType.OK:
                from . import health_view, ui_parts

                ui_parts.setup_styles()
                health_view.Setup(dlg).open()
        finally:
            dlg.destroy()
    except ImportError, ValueError, RuntimeError, OSError:
        return


def gui():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk

    from . import policy_view, session_gate, ui_parts

    shared = policy.current.shared
    problem = session_gate.guard(shared)
    if problem:
        if "--stop" in sys.argv:
            return 0
        print(problem, file=sys.stderr)
        if Gtk.init_check(None)[0]:
            session_gate.explain(problem, shared)
        return 2
    if shared:
        from .shared import Shared
    else:
        from . import desktop, shortcut
        from .recording_view import recordings
        from .window import VoiceWindow

    class Codi(Gtk.Application):
        def __init__(self):
            super().__init__(
                application_id=session_gate.APP_ID
                + (".Managed" if paths.RELEASE else "")
                + (".Shared" if shared else ""),
                flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
            )
            self.window = None
            self.quick = None
            self.quick_guard = None
            self.starting = False
            self.guard = None

        def finished_quick(self, window):
            self.quick = self.quick_guard = None
            if self.window and not self.window.closing and policy.fresh():
                self.window.set_sensitive(True)
                self.window.push.configure()

        def start_quick(self, previous):
            from .quick_view import Quick

            quick = self.quick = Quick(self, previous)
            quick.connect("destroy", self.finished_quick)
            if self.window:
                self.window.push.close()
                self.window.set_sensitive(False)
            else:
                self.quick_guard = policy_view.Watch(quick)
            quick.open()

        def watch(self):
            self.guard = policy_view.Watch(self.window)

        def do_startup(self):
            Gtk.Application.do_startup(self)
            ui_parts.setup_styles()

        def do_command_line(self, invocation):
            args = invocation.get_arguments()[1:]
            if not policy.fresh(force=True):
                if self.guard:
                    self.guard.present()
                elif self.quick_guard:
                    self.quick_guard.present()
                invocation.printerr_literal(policy.CHANGED + "\n")
                return 2
            quick = "--quick-dictate" in args
            if quick and (shared or not policy.allowed("microphone")):
                return 2
            if self.quick:
                if "--stop" in args:
                    self.quick.cancel()
                    return 0
                if self.quick.keys:
                    self.quick.cancel()
                else:
                    if quick:
                        self.quick.finish()
                    elif self.quick.get_visible():
                        self.quick.present()
                    return 0
            if self.window is None:
                if "--stop" in args:
                    return 0
                if self.starting:
                    return 2
                self.starting = True
                try:
                    problem = (
                        session_gate.BUSY
                        if session_gate.other_session(self.get_dbus_connection(), shared)
                        else ""
                    )
                except GLib.Error:
                    problem = session_gate.UNAVAILABLE
                if problem:
                    print(problem, file=sys.stderr)
                    session_gate.explain(problem, shared)
                    return 2
                if not shared:
                    try:
                        paths.prepare()
                    except OSError, RuntimeError:
                        storage_error()
                        return 1
                self.starting = False
            if shared:
                if "--stop" in args:
                    if self.window:
                        self.window.clear()
                    return 0
                if not self.window:
                    self.window = Shared(self)
                    self.watch()
                self.window.present()
                return 0
            if "--stop" in args:
                if self.window:
                    self.window.abort()
                return 0
            if self.window and shortcut.modal():
                return 2
            if self.window and self.window.busy:
                if "--dictate" in args and self.window.mode == "Dictate" and self.window.recording:
                    self.window.toggle_mic()
                elif not self.window.pending_capture:
                    self.window.present()
                return 0
            if (
                ("--screen" in args and not policy.allowed("screen"))
                or ("--chats" in args and not policy.current.providers)
                or ("--dictate" in args and not policy.allowed("microphone"))
            ):
                return 2
            previous = None
            if policy.allowed("paste"):
                try:
                    previous = desktop.active()
                except RuntimeError, OSError, subprocess.SubprocessError:
                    pass
            if quick:
                self.start_quick(previous)
                return 0
            if not self.window:
                self.window = VoiceWindow(self, previous)
                self.watch()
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

    GLib.set_application_name("Codi Voice • Shared" if shared else "Codi Voice")
    GLib.set_prgname("codi-voice")
    Gdk.set_program_class("CodiVoiceShared" if shared else "CodiVoice")
    policy.audit("app_open")
    try:
        return Codi().run(["codi-voice", *sys.argv[1:]])
    finally:
        policy.audit("app_close")


def main():
    parser = argparse.ArgumentParser(prog="codi-voice")
    parser.add_argument("--version", action="version", version=__version__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--shared", action="store_true", help="open a temporary local speaking session")
    group.add_argument("--policy", action="store_true", help="print the effective deployment controls")
    group.add_argument(
        "--check-policy",
        type=Path,
        metavar="FILE",
        help="validate a candidate policy without installing it",
    )
    group.add_argument(
        "--quick-dictate", action="store_true", help="tap to record or finish a compact local draft"
    )
    group.add_argument("--dictate", action="store_true", help="start or finish a dictation")
    group.add_argument("--screen", action="store_true", help="open Screen without taking a picture")
    group.add_argument("--notes", action="store_true", help="open Meeting without recording")
    group.add_argument("--talk", action="store_true", help="open Talk")
    group.add_argument("--chats", action="store_true", help="browse saved QCodex and Codex chats")
    group.add_argument("--recordings", action="store_true", help="browse saved local audio")
    group.add_argument("--stop", action="store_true", help="cancel a running operation")
    group.add_argument(
        "--support", action="store_true", help="print a local setup report without paths or account details"
    )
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
    try:
        if opts.check_policy:
            with opts.check_policy.open("rb") as cfg:
                result = policy.parse(cfg.read(policy.MAX_POLICY + 1))
            print(json.dumps(result.summary(), indent=2))
            return 0
        system = policy.initialize(opts.shared)
    except policy.Invalid as exc:
        print(f"Codi Voice policy error. {exc}", file=sys.stderr)
        return 2
    except OSError:
        print(
            "Codi Voice could not load a trusted policy. Check the file and permissions.", file=sys.stderr
        )
        return 2
    if opts.policy:
        print(json.dumps(policy.current.summary(), indent=2))
        return 0
    if policy.current.shared and any(
        (
            opts.chats,
            opts.screen,
            opts.notes,
            opts.dictate,
            opts.quick_dictate,
            opts.recordings,
            opts.talk,
            opts.probe_assistants,
            opts.support,
        )
    ):
        print("Only Shared is available in this profile.", file=sys.stderr)
        return 2
    if (
        (opts.screen and not policy.allowed("screen"))
        or ((opts.chats or opts.probe_assistants) and not policy.current.providers)
        or ((opts.dictate or opts.quick_dictate) and not policy.allowed("microphone"))
    ):
        print("This action is unavailable in the current profile.", file=sys.stderr)
        return 2
    if opts.support:
        from . import health

        report = health.inspect()
        print(report.text(), end="")
        return 0 if report.passed else 1
    if opts.probe_assistants:
        from . import session_gate

        try:
            fd = session_gate.acquire(False)
        except OSError:
            print(
                "Exit Shared and check the login's runtime directory before probing assistants.",
                file=sys.stderr,
            )
            return 2
        try:
            paths.prepare()
            policy.observe(system)
            return doctor(True)
        except OSError, RuntimeError:
            print("Could not check the assistants. Check setup and local storage.", file=sys.stderr)
            return 1
        finally:
            os.close(fd)
    if opts.doctor:
        return doctor()
    policy.observe(system)
    return gui()


if __name__ == "__main__":
    sys.exit(main())
