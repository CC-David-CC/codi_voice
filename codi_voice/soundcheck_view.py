"""Meeting confirmation and an optional, non-recording sound check."""

from __future__ import annotations

import threading
from dataclasses import replace

from gi.repository import GLib, Gtk

from . import archive, audio, engine, preferences, presence, soundcheck
from .ui_parts import add, button, column, dialog, label, pad, row


def explain(box, text, style="meta"):
    item = add(box, label(text, style, wrap=True))
    item.set_max_width_chars(64)
    return item


class Check:
    def __init__(self, w, computer):
        soundcheck.authorize(computer)
        self.computer = computer
        self.guard = presence.Guard()
        self.closed = False
        self.token = None
        self.sources = None
        self.choosing = False
        self.initial = soundcheck.Selection(
            w.options["microphone"], w.options["output"] if computer else ""
        )
        self.dlg, body, self.start = dialog(
            w, "Record meeting?", "Start recording", width=885, height=550 if w.compact else 650
        )
        if w.compact:
            self.dlg.get_style_context().add_class("compact")
        body.set_spacing(10)
        body.set_border_width(15)
        scroller = add(body, Gtk.ScrolledWindow(), True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = pad(column(9), 6)
        scroller.add(box)
        explain(box, "Get everyone’s permission before testing or recording.", "check-title")
        saved = (
            "Codi saves the microphone and all computer sound in separate WAVs."
            if computer
            else "Codi saves the microphone as a WAV."
        )
        days = w.options["meeting_days"]
        kept = f"for {archive.RETENTION[days]}" if days else "until you delete it"
        names = " Codi groups voices for this meeting only." if w.label_speakers.get_active() else ""
        explain(box, f"{saved}{names} Even if you stop, audio stays in Recordings {kept}.")
        self.capacity = explain(box, "Checking recording space…", "recorded")
        self.buttons = add(box, row())
        add(self.buttons, label("Devices for this take"), True)
        self.scan = add(self.buttons, button("Refresh devices", self.refresh, "view-refresh-symbolic"))
        self.combos = {}
        self.meters = {}
        for key, title in ((audio.MIC, "Microphone"), (audio.PLAYBACK, "Call output")):
            if key == audio.PLAYBACK and not computer:
                break
            combo = preferences.choice(box, title, {}, "")
            self.combos[key] = combo
            combo.connect("changed", self.changed)
            line = add(box, row(8))
            bar = add(line, Gtk.ProgressBar(), True)
            bar.set_name("test-level")
            bar.set_valign(Gtk.Align.CENTER)
            bar.get_accessible().set_name(title + " signal")
            outcome = add(line, label("Off", "meta"))
            outcome.set_width_chars(15)
            self.meters[key] = (bar, outcome)
        controls = add(box, row(12))
        self.test = add(controls, button("Test levels", self.toggle, "audio-input-microphone-symbolic"))
        hint = "Speak and play call audio." if computer else "Ask the quietest person to speak."
        note = explain(controls, hint + " Codi checks for 8 seconds and discards the test audio.")
        note.set_max_width_chars(44)
        self.notice = explain(body, "", "notice")
        self.dlg.connect("destroy", self.close)
        self.sync()
        self.refresh()

    def close(self, *_):
        self.closed = True
        if self.token:
            self.token.set()

    def cancel(self):
        if not self.closed:
            if self.token:
                self.token.set()
            self.dlg.response(Gtk.ResponseType.CANCEL)

    def info(self, text):
        self.notice.set_text(text)
        self.notice.get_accessible().set_description(text)

    def selected(self):
        return soundcheck.Selection(
            self.combos[audio.MIC].get_active_id() or "",
            (self.combos[audio.PLAYBACK].get_active_id() or "") if self.computer else "",
        )

    def reset(self):
        for meter, outcome in self.meters.values():
            meter.set_fraction(0)
            meter.get_style_context().remove_class("clipped")
            outcome.set_text("Off")

    def sync(self):
        valid = self.sources and self.sources.valid and not self.guard.expired()
        available = bool(valid and not self.token)
        self.start.set_sensitive(bool(available and self.sources.seconds > 0))
        for combo in self.combos.values():
            combo.set_sensitive(bool(self.sources and not self.token))
        self.test.set_sensitive(available)
        self.scan.set_sensitive(not self.token and not self.guard.expired())

    def changed(self, *_):
        if self.choosing or self.closed or self.token or not self.sources:
            return
        self.sources = replace(self.sources, selected=self.selected())
        self.initial = self.sources.selected
        self.reset()
        self.sync()
        self.info(
            "Levels are off. Start when ready." if self.sources.valid else "Choose an available device."
        )

    def refresh(self):
        if self.closed or self.token:
            return
        selection = self.selected() if self.sources else self.initial
        self.token = token = threading.Event()
        self.reset()
        self.sync()
        self.info("Checking devices. No audio is being captured.")

        def done(result):
            if self.closed or self.token is not token:
                return False
            self.token = None
            self.sources = result
            if not result:
                self.capacity.set_text("Could not check recording space or audio devices.")
                self.info("Check audio settings and refresh devices.")
                self.sync()
                return False
            self.choosing = True
            try:
                for name, combo in self.combos.items():
                    mic = name == audio.MIC
                    target = result.selected.mic if mic else result.selected.output
                    combo.remove_all()
                    choices = result.mics if mic else result.outputs
                    if target and target not in choices:
                        combo.append(target, "Unavailable · " + target)
                    for key, description in choices.items():
                        combo.append(key, description)
                    combo.set_active_id(target)
            finally:
                self.choosing = False
            if result.seconds >= audio.MEETING_LIMIT:
                self.capacity.set_text("Space for a full 4-hour recording.")
            elif result.seconds:
                self.capacity.set_text(f"Estimated recording time left   {audio.stamp(result.seconds)}")
            else:
                self.capacity.set_text("Free space on the recordings drive before starting.")
            self.changed()
            return False

        def work():
            try:
                result = soundcheck.inspect(selection, self.computer)
            except Exception:
                result = None
            GLib.idle_add(done, result)

        threading.Thread(target=work, name="meeting-devices", daemon=True).start()

    def toggle(self):
        if self.closed:
            return
        if self.token:
            self.token.set()
            self.test.set_sensitive(False)
            return
        if not self.sources or not self.sources.valid or self.guard.expired():
            return
        self.token = token = threading.Event()
        chosen = self.sources.selected
        self.sync()
        self.test.set_sensitive(True)
        self.test.set_label("Stop test")
        self.info("Opening the selected devices for a level check…")

        def display(left, values):
            if not self.closed and self.token is token and not token.is_set():
                for name, (level, text) in values.items():
                    meter, outcome = self.meters[name]
                    meter.set_fraction(level)
                    if text == "Clipping":
                        meter.get_style_context().add_class("clipped")
                    outcome.set_text(text)
                self.info(f"Checking levels · {left}s left · No file is saved")
            return False

        def finish(result, error):
            if self.closed or self.token is not token:
                return False
            self.token = None
            self.test.set_label("Test levels")
            self.reset()
            for name, value in result.items():
                self.meters[name][1].set_text(value)
            missing = any(value in ("Disconnected", "No data") for value in result.values())
            if missing or error:
                self.sources = None
            self.sync()
            if self.guard.expired():
                self.info("The session changed. Close and reopen the recording dialog.")
            elif token.is_set():
                self.info("Test stopped. Audio discarded.")
            elif missing or error:
                self.info("Check the selected devices and refresh before recording.")
            elif "Clipping" in result.values():
                self.info("Clipping detected. Lower the input level and test again.")
            elif "Little sound" in result.values():
                self.info("Little sound detected. Check mute, position and device choice.")
            else:
                self.info("Sound detected. Check that you can hear everyone clearly.")
            return False

        def work():
            try:
                result = soundcheck.measure(
                    chosen, token, lambda *v: GLib.idle_add(display, *v), self.guard
                )
            except engine.Cancelled:
                GLib.idle_add(finish, {}, False)
            except Exception:
                GLib.idle_add(finish, {}, True)
            else:
                GLib.idle_add(finish, result, False)

        threading.Thread(target=work, name="meeting-sound-check", daemon=False).start()

    def run(self):
        self.dlg.show_all()
        try:
            if (
                self.dlg.run() == Gtk.ResponseType.OK
                and self.start.get_sensitive()
                and not self.guard.expired()
            ):
                return self.sources.selected
        finally:
            self.dlg.destroy()
        return None


def choose(owner, computer):
    owner.input_check = check = Check(owner, computer)
    try:
        return check.run()
    finally:
        owner.input_check = None
