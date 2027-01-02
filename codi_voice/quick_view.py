"""Compact tap-to-record dictation and optional local CLI touch keys."""

from __future__ import annotations

import subprocess
import threading
import time

from gi.repository import Gdk, GLib, Gtk, Pango

from . import audio, cli_keys, desktop, engine, insertion, policy, presence, settings, vocabulary
from .quick import Take
from .ui_parts import ICON, add, button, column, editor, label, pad, put, read, row, style_button

INPUT_ERRORS = (RuntimeError, OSError, ValueError, GLib.Error, subprocess.SubprocessError)


def short(text, style):
    line = label(text, style)
    line.set_ellipsize(Pango.EllipsizeMode.END)
    return line


class Quick(Gtk.ApplicationWindow):
    """One take per dialog, including when the main application is open."""

    def __init__(self, app, target):
        super().__init__(application=app, title="Quick dictation")
        self.set_icon_from_file(str(ICON))
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(True)
        self.set_resizable(True)
        self.set_decorated(False)
        self.set_default_size(752, 345)
        self.get_style_context().add_class("quick")
        self.full = app.window
        self.target = target if target and target.owner else None
        self.session = cli_keys.foreground(self.target)
        self.keys = None
        self.phase = "opening"
        self.take = None
        self.busy = False
        self.warned = False
        self.connect("delete-event", self.cancel)
        self.connect("key-press-event", self.shortcut)
        self.connect("destroy", lambda *_: self.shutdown())
        body = pad(column(12), 20)
        self.add(body)
        head = add(body, row(12))
        add(head, label("Dictate", "title"))
        name = (
            self.session.product if self.session else self.target.label if self.target else "No destination"
        )
        self.destination = add(head, short(name, "badge"), True)
        self.timer = add(head, label("00:00", "status"))
        self.level = add(body, Gtk.ProgressBar())
        box, self.draft, self.note = editor("Speak, then tap Finish.", editable=True)
        add(body, box, True)
        self.draft.set_editable(False)
        self.draft.set_cursor_visible(False)
        self.draft.get_buffer().connect("changed", self.changed)
        self.message = add(body, label("Starting the microphone…", "status", wrap=True))
        self.message.set_max_width_chars(52)
        controls = add(body, row(12))
        self.cancel_button = add(controls, button("Cancel", self.cancel))
        self.copy_button = add(controls, button("Copy", self.copy))
        self.primary = add(controls, button("Finish", self.action, "media-playback-stop", "primary"), True)
        self.primary.set_sensitive(False)
        self.copy_button.set_no_show_all(True)
        self.paste_after = 0.0

    def open(self):
        self.show_all()
        self.present()
        if not self.full:
            self.watcher = presence.Watch(self, lambda *_: self.cancel())
        if self.phase != "opening" or presence.away():
            self.cancel()
            return
        prefs = self.full.settings if self.full else settings.Settings()
        if prefs.warning:
            self.failed(prefs.warning)
            return
        words = self.full.words if self.full else vocabulary.Vocabulary.load()
        self.take = Take(prefs.values, words)
        self.phase = "listening"
        self.busy = True
        self.get_application().hold()
        threading.Thread(target=self.record, args=(self.get_application(),), name="quick-dictation").start()

    def record(self, app):
        def dispatch(fn):
            def relay(*args):
                GLib.idle_add(fn, *args)

            return relay

        text, error = "", ""
        try:
            text = self.take.run(
                dispatch(self.meter),
                dispatch(self.preview),
                dispatch(self.transcribing),
                dispatch(self.warning),
            )
        except engine.Cancelled:
            error = "Recording stopped."
        except (RuntimeError, ValueError) as e:
            error = str(e)[:170] or "Could not transcribe."
        except Exception:  # Devices, storage and local engines can fail independently.
            error = "Check the microphone, storage and Codi Voice setup."
        GLib.idle_add(self.completed, app, text, error)

    def meter(self, elapsed, levels):
        if self.phase == "listening":
            self.timer.set_text(elapsed)
            self.level.set_fraction(levels.get(audio.MIC, 0.0))
            if not self.primary.get_sensitive():
                self.primary.set_sensitive(True)
                if not self.warned:
                    self.message.set_text("Listening · Audio is saved locally, even if you cancel.")

    def warning(self, message):
        if self.phase == "listening":
            self.warned = True
            self.message.set_text(message[:154])

    def preview(self, text):
        if self.phase == "listening":
            put(self.draft, text, end=True)

    def transcribing(self):
        if self.phase == "listening":
            self.phase = "transcribing"
            self.primary.set_sensitive(False)
            self.level.set_fraction(0)
            self.message.set_text("Transcribing on this device…")

    def finish(self):
        if self.phase == "listening":
            self.transcribing()
            self.take.finish.set()
        elif self.phase in ("review", "failed", "transcribing"):
            self.present()

    def failed(self, message):
        self.phase = "failed"
        put(self.draft, "")
        self.note.set_text("Open Codi Voice to check setup or saved audio.")
        self.message.set_text(message)
        self.primary.hide()
        self.cancel_button.set_label("Close")

    def completed(self, app, text, error):
        self.busy = False
        try:
            if self.phase == "closed":
                return
            if self.phase == "stopping" or self.take.stop.is_set() or self.take.guard.expired():
                self.destroy()
                return
            if error:
                self.failed(error)
                return
            self.phase = "review"
            self.draft.set_editable(True)
            self.draft.set_cursor_visible(True)
            self.note.set_text("No words heard. Type here or cancel and try again.")
            if self.target and self.target.terminal:
                text = desktop.single_line(text)
            put(self.draft, text, end=True)
            self.copy_button.show()
            style_button(self.primary, "Paste", "edit-paste")
            self.primary.set_visible(bool(self.target))
            self.message.set_text(
                "Check the draft. Paste inserts one line without pressing Enter."
                if self.target and self.target.terminal
                else "Review your draft before pasting."
                if self.target
                else "Choose a text field before starting next time. You can copy this draft."
            )
            # A second tap on Finish must never paste a fast result.
            self.paste_after = time.monotonic() + 0.45
            GLib.timeout_add(475, self.changed)
            self.changed()
        finally:
            app.release()

    def changed(self, *_):
        if self.phase == "review":
            valid = bool(read(self.draft).strip())
            self.copy_button.set_sensitive(valid)
            self.primary.set_sensitive(
                bool(self.target)
                and valid
                and policy.allowed("paste")
                and time.monotonic() >= self.paste_after
            )

    def copy(self):
        if self.phase == "review" and not self.take.guard.expired():
            text = read(self.draft)
            desktop.copy(desktop.single_line(text) if self.target and self.target.terminal else text)
            self.message.set_text("Copied. Paste where you want it, then close this draft.")
            self.cancel_button.set_label("Close")

    def action(self):
        if self.phase == "listening":
            self.finish()
        elif self.phase == "review" and self.primary.get_sensitive() and self.target:
            if self.take.guard.expired():
                self.cancel()
                return
            self.phase = "pasting"
            self.hide()
            GLib.timeout_add(240, self.paste, read(self.draft))

    def paste(self, text):
        if self.phase != "pasting" or self.take.guard.expired():
            self.cancel()
            return
        target = self.target
        try:
            if desktop.active() != target or cli_keys.foreground(target) != self.session:
                raise RuntimeError("Destination changed. Nothing pasted. You can copy the draft.")
            if not target.terminal:
                insertion.prepare(target, text)
            desktop.paste(target, text, session=self.session, guard=self.take.guard)
        except INPUT_ERRORS as exc:
            self.phase = "review"
            self.message.set_text(
                str(exc)[:170] if isinstance(exc, RuntimeError) else "Could not paste. Use Copy."
            )
            self.show()
            self.present()
            return
        self.phase = "pasted"
        # Let the target request its clipboard data before closing the owner.
        GLib.timeout_add(550, self.after_paste)

    def after_paste(self):
        if self.phase != "pasted":
            return
        if self.session and self.session.permitted("Enter") and self.current():
            self.keys = Keys(self)
        else:
            self.destroy()

    def current(self):
        try:
            return (
                self.phase == "pasted"
                and not self.take.guard.expired()
                and self.session is not None
                and desktop.active() == self.target
                and cli_keys.foreground(self.target) == self.session
            )
        except INPUT_ERRORS:
            return False

    def shortcut(self, _, event):
        if event.keyval == Gdk.KEY_Escape:
            self.cancel()
            return True
        return False

    def cancel(self, *_):
        if self.phase == "closed":
            return True
        if self.busy:
            # Keep the application slot until capture and recognition release
            # their resources. Another tap cannot open a second microphone.
            self.phase = "stopping"
            self.take.stop.set()
            self.take.finish.set()
            self.set_sensitive(False)
            self.hide()
            return True
        self.destroy()
        return True

    def shutdown(self):
        self.phase = "closed"
        if self.take:
            self.take.stop.set()
            self.take.finish.set()
        if self.keys:
            self.keys.destroy()
            self.keys = None
        return True


class Keys(Gtk.Window):
    """A touch strip that never takes keyboard focus away from the terminal."""

    def __init__(self, owner):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.owner = owner
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_title("Codi terminal keys")
        self.get_style_context().add_class("quick")
        controls = pad(row(10), 10)
        self.add(controls)
        add(controls, label(owner.session.product, "badge"))
        self.enter = add(controls, button("Enter", lambda: self.send("Enter"), "go-next", "primary"))
        self.interrupt = add(controls, button("Ctrl+C", lambda: self.send("Ctrl+C")))
        self.interrupt.set_sensitive(owner.session.permitted("Ctrl+C"))
        add(controls, button("Close", owner.cancel))
        self.deadline = time.monotonic() + 180
        self.timer = GLib.timeout_add(350, self.check)
        self.connect("destroy", self.disarm)
        self.show_all()
        x, y, width, _ = owner.target.bounds
        display = self.get_display()
        area = display.get_monitor_at_point(x + width // 2, y).get_workarea()
        size = self.get_preferred_size()[1]
        self.move(
            max(area.x, min(x + width - size.width - 16, area.x + area.width - size.width)),
            max(area.y, min(y + 12, area.y + area.height - size.height)),
        )

    def send(self, key):
        if not self.owner.current() or time.monotonic() >= self.deadline:
            self.owner.cancel()
            return
        b = self.enter if key == "Enter" else self.interrupt
        if not b.get_sensitive():
            return
        self.enter.set_sensitive(False)
        if key == "Ctrl+C":
            self.interrupt.set_sensitive(False)
        try:
            desktop.terminal_key(self.owner.target, self.owner.session, key, self.owner.take.guard)
        except INPUT_ERRORS:
            self.owner.cancel()
            return
        if key == "Ctrl+C":
            self.owner.cancel()
        else:
            style_button(self.enter, "Enter", "emblem-ok-symbolic")

    def check(self):
        if time.monotonic() >= self.deadline or not self.owner.current():
            self.timer = None
            self.owner.cancel()
            return False
        return True

    def disarm(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
