"""Touch-friendly device and recording policy controls."""

from __future__ import annotations

import subprocess
import threading

from gi.repository import GLib, Gtk, Pango

from . import archive, audio, cohere_asr, engine, meeting_asr, policy, voices
from .ui_parts import add, button, column, dialog, label, pad, row


def devices(kind):
    try:
        return audio.device_choices(kind)
    except OSError, ValueError, subprocess.SubprocessError, TypeError, KeyError:
        return {}


def explain(body, text):
    note = add(body, label(text, "meta", wrap=True))
    note.set_max_width_chars(52)
    return note


def choice(body, title, choices, current):
    line = add(body, row(12))
    add(line, label(title))
    items = add(line, Gtk.ComboBoxText(), True)
    items.get_accessible().set_name(title)
    for key, value in choices.items():
        items.append(str(key), value)
    for cell in items.get_cells():
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        cell.set_property("max-width-chars", 35)
    items.set_active_id(str(current))
    return items


def settings(owner):
    from .health_view import Setup
    from .settings import SIZES

    dlg, body, submit = dialog(
        owner, "Codi Voice settings", "Save settings", width=810, height=510 if owner.compact else 620
    )
    if owner.compact:
        dlg.get_style_context().add_class("compact")
    if owner.settings.warning:
        warning = add(body, label(owner.settings.warning, "notice", wrap=True))
        warning.set_max_width_chars(50)
        if owner.settings.document.blocked:
            submit.set_sensitive(False)
        else:
            submit.set_label("Keep original and save")
    tabs = add(body, Gtk.Notebook(), True)

    def page(name):
        content = pad(column(12), 16)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(content)
        tabs.append_page(scroll, label(name))
        return content

    speech = page("General")
    add(speech, button("Check setup", lambda: Setup(dlg).open(), "dialog-information-symbolic"))
    if owner.settings.document.repair:
        explain(
            speech,
            "Saved settings could not be read. Review these defaults. Saving keeps a private copy of the damaged file in the settings folder. Existing recordings keep their limits.",
        )
    if policy.current.managed:
        explain(
            speech,
            "Managed on this computer. Permitted assistants include "
            + (", ".join(policy.current.providers) or "none")
            + ".",
        )
    options = owner.options
    fields = {}
    for key, text in (
        ("quick", "Faster dictation with Whisper Base"),
        ("nemotron", "Use Nemotron for up to 8 speakers"),
        ("cpu", "Use CPU only for local models"),
        ("say", "Read Talk replies aloud"),
        ("chat_say", "Read my new chat replies aloud while I’m here"),
    ):
        if key == "chat_say" and not policy.current.providers:
            continue
        field = add(speech, Gtk.CheckButton(label=text))
        field.set_active(options[key])
        fields[key] = field.get_active
    explain(
        speech,
        "Whisper handles English voice input. Qwen runs locally. For phone audio or a wrong speaker count, select the count in Meeting. WeSpeaker handles count corrections and groups over eight.",
    )
    if policy.allowed("talk_history"):
        history = add(speech, Gtk.CheckButton(label="Remember my last 12 local Talk exchanges"))
        history.set_active(options["talk_history"])
        fields["talk_history"] = history.get_active
        explain(
            speech,
            "Saves new questions and complete Codi replies as unencrypted text on this device. Turning this off or using Clear in Talk deletes the saved text. Audio has separate settings.",
        )
    engines = meeting_asr.CHOICES.copy()
    if not cohere_asr.installed() and options["meeting_engine"] != "cohere":
        engines.pop("cohere")
    models = choice(speech, "Meeting speech", engines, options["meeting_engine"])
    fields["meeting_engine"] = models.get_active_id
    explain(
        speech,
        "Automatic uses Parakeet when installed, with Whisper Small as fallback. "
        + ("Cohere is an optional English pass for difficult recordings. " if "cohere" in engines else "")
        + "Check speaker labels and overlapping speech against the audio.",
    )
    sound = page("Audio")
    routes = Routes(sound, fields, options)
    explain(
        sound,
        "Output selects Codi’s speakers or headset. For computer sound, select the output used by Teams. If a device goes away, its stream stops. Reconnect it and refresh the list before trying again.",
    )
    voice = choice(sound, "Voice", voices.choices(), options["voice"])
    fields["voice"] = voice.get_active_id
    rate = choice(sound, "Speed", voices.SPEEDS, options["speed"])
    fields["speed"] = rate.get_active_id
    preview = VoiceTest(sound, fields)
    if not voices.ready():
        explain(sound, "For more voices, install the LibriTTS pack with tools/setup.py --speech-only.")
    storage = page("Recordings")
    explain(
        storage,
        "All enabled recording modes save unencrypted audio locally, including stopped takes and unsent messages. "
        + (
            "Your administrator sets the lifetime of new recordings."
            if policy.current.recording_days is not None
            else "Choose how long to keep new recordings."
        ),
    )
    for key, title in (("meeting_days", "Meetings"), ("other_days", "Other modes")):
        field = choice(storage, title, archive.RETENTION, options[key])
        field.set_sensitive(policy.current.recording_days is None)
        fields[key] = lambda field=field: int(field.get_active_id())
    explain(
        storage,
        "After the chosen period Codi moves expired recordings to Trash the next time it opens. Earlier recordings keep their original policy. Removing meeting audio stops replay of its evidence. Text stays in the project.",
    )
    if policy.allowed("microphone"):
        writing = page("Dictation")
        if policy.allowed("global_shortcut"):
            ptt = add(writing, Gtk.CheckButton(label="Hold Ctrl+Shift+F8 to dictate from other apps"))
            ptt.set_active(options["push_to_talk"])
            fields["push_to_talk"] = ptt.get_active
            explain(
                writing,
                "Works while Codi is open on X11. Wait for Listening, then speak. Release F8 to finish. Codi opens a draft for review.",
            )
        for key, text in (
            ("partial", "Show live words in Dictate and Talk"),
            ("corrections", "Recognize spoken corrections in Dictate"),
        ):
            field = add(writing, Gtk.CheckButton(label=text))
            field.set_active(options[key])
            fields[key] = field.get_active
        explain(
            writing,
            "Preview uses a short rolling window and Whisper Base. Finish uses the full take and your preferred model. Only the finished draft can be copied or pasted.",
        )
        explain(
            writing,
            "In a separate take say “Codi, replace blue with green”, “Codi, new line”, “Codi, new paragraph” or “Codi, scratch that”. Changes stay in the draft. You can undo the last speech edit.",
        )
        if policy.allowed("dictionary"):
            explain(
                writing,
                "Open Dictionary in Dictate to select a word list for Dictate and Chats. Your microphone audio follows your recording settings.",
            )
    appearance = page("Reading")
    zoom = choice(appearance, "Text size", SIZES, options["reading"])
    fields["reading"] = zoom.get_active_id
    explain(
        appearance,
        "Applies to drafts, answers, chats and meeting text. Native terminal zoom stops at 150%. Use Ctrl with plus or minus for a temporary change.",
    )
    contrast = add(appearance, Gtk.CheckButton(label="High contrast"))
    contrast.set_active(options["contrast"])
    fields["contrast"] = contrast.get_active
    reduced = add(appearance, Gtk.CheckButton(label="Reduce motion"))
    reduced.set_active(options["reduce_motion"])
    fields["reduce_motion"] = reduced.get_active
    explain(
        appearance,
        "Reduce motion stops scrolling when you lift your finger and keeps the waveform still. Recording meters stay live.",
    )
    sample = add(appearance, label("Friday’s meeting starts at ten.", "sample-words", wrap=True))
    sample.set_max_width_chars(32)

    def preview_style(*_):
        values = {k: fields[k]() for k in ("reading", "contrast", "reduce_motion")}
        owner.appearance.apply(values)

    for control, event in [(zoom, "changed"), (contrast, "toggled"), (reduced, "toggled")]:
        control.connect(event, preview_style)
    prior = owner.appearance.value
    saved = False
    dlg.show_all()
    routes.refresh()
    try:
        if dlg.run() == Gtk.ResponseType.OK:
            new = {**options, **{key: value() for key, value in fields.items()}}
            try:
                owner.settings.save(new)
            except ValueError as exc:
                owner.info(str(exc))
                return
            except OSError:
                owner.info("Could not save settings on this device.")
                return
            memory = owner.talk.memory
            warning = memory.clear() if memory.active and not new["talk_history"] else ""
            memory.active = new["talk_history"]
            owner.options = owner.settings.values
            owner.appearance.apply(owner.options)
            saved = True
            owner.speaker.configure(owner.options)
            owner.refresh()
            owner.info(warning or "Saved settings on this device.")
            if hasattr(owner, "push"):
                owner.push.configure()
    finally:
        if not saved:
            owner.appearance.apply(dict(owner.options, reading=prior))
        preview.close()
        routes.closed = True
        dlg.destroy()


class Routes:
    """Device lookup must never block the desktop or replace a missing choice."""

    def __init__(self, sound, fields, options):
        self.items = {}
        self.closed = False
        self.running = False
        for kind, key, title in (("sources", "microphone", "Microphone"), ("sinks", "output", "Output")):
            if key == "microphone" and not policy.allowed("microphone"):
                continue
            current = options[key]
            presets = {"@default": "System default"}
            if current:
                presets[current] = current
            combo = choice(sound, title, presets, current or "@default")
            self.items[kind] = combo
            fields[key] = lambda combo=combo: (
                "" if combo.get_active_id() == "@default" else combo.get_active_id()
            )
        self.button = add(sound, button("Refresh devices", self.refresh, "view-refresh-symbolic"))

    def refresh(self):
        if self.running or self.closed:
            return
        self.running = True
        self.button.set_sensitive(False)
        self.button.set_label("Checking devices…")

        def populate(rows):
            if self.closed:
                return False
            for kind, combo in self.items.items():
                keep = combo.get_active_id() or "@default"
                available = rows[kind]
                combo.remove_all()
                combo.append("@default", "System default")
                for key, text in available.items():
                    combo.append(key, text)
                if keep != "@default" and keep not in available:
                    combo.append(keep, "Unavailable · " + keep)
                combo.set_active_id(keep)
            self.running = False
            self.button.set_sensitive(True)
            self.button.set_label("Refresh devices")
            return False

        def lookup():
            rows = {kind: devices(kind) for kind in self.items}
            GLib.idle_add(populate, rows)

        threading.Thread(target=lookup, daemon=True, name="audio-devices").start()


class VoiceTest:
    def __init__(self, parent, fields):
        self.fields = fields
        self.stop = None
        self.test = add(parent, button("Preview voice", self.toggle, "audio-volume-high-symbolic"))

    def close(self):
        if self.stop:
            self.stop.set()
            self.stop = None

    def toggle(self):
        if self.stop:
            self.stop.set()
            self.test.set_sensitive(False)
            return
        token = self.stop = threading.Event()
        self.test.set_label("Stop preview")
        speaker = engine.Speaker()
        speaker.configure({key: self.fields[key]() for key in ("voice", "speed", "output")})

        def finish(error):
            if self.stop is token:
                self.stop = None
                self.test.set_label("Check output and try again" if error else "Preview voice")
                self.test.set_sensitive(True)
            return False

        def play():
            try:
                if speaker.device and speaker.device not in audio.device_choices("sinks"):
                    raise RuntimeError("Output unavailable")
                speaker.speak("Hi. This is how I sound when I read your notes.", token)
            except engine.Cancelled:
                pass
            except Exception:
                GLib.idle_add(finish, True)
                return
            GLib.idle_add(finish, False)

        threading.Thread(target=play, name="voice-test", daemon=False).start()
