"""A short, local practice session. No project store, assistant, archive or desktop control."""

from __future__ import annotations

import subprocess
import threading

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

from . import audio, engine, policy, presence, reading
from .ui_parts import ICON, MicrophoneKey, add, button, column, label, pad, row, style_button

IDEAS = (
    "A tiny robot found a door in a tree. What happened next?",
    "Invent a sport you could play on the moon. How do you score?",
    "A suitcase started singing. What was inside?",
    "Describe an animal without saying its name. Can a friend guess?",
    "A whale wants to learn to fly. What could you build together?",
    "Imagine a library under the sea. What’s on the first shelf?",
    "A garden grows a new color every day. What does it look like today?",
    "Tell a story using three words. Cloud, pancake and bicycle.",
)
CLEAR_AFTER = 60

TRIOS = (
    "Lantern, turtle, backpack",
    "Blue, trumpet, jellybean",
    "Donut, skateboard, cloud",
    "Mittens, desert, rocket",
    "Kitten, museum, whisper",
    "Lighthouse, banana, snow",
    "Rainbow, boots, dinosaur",
    "Castle, toast, hiccups",
    "Peacock, pencil, river",
    "Cookie, comet, drum",
    "Moon, puppet, bicycle",
    "Octopus, paint, trumpet",
)

RIDDLES = (
    ("I look like you and copy every move. What am I?", "Your reflection in a mirror."),
    ("I have hands but no fingers. I help you tell time.", "A clock with hands."),
    ("I get smaller as I help you fix pencil marks.", "An eraser."),
    ("My pages are full of roads, but no cars can drive on them.", "An atlas or a book of maps."),
    ("I make a rainbow when sun shines through my raindrops.", "A rain shower."),
    ("I can grow tall without leaves. A warm day makes me melt.", "A snowman."),
    ("I have a face and lots of numbers. Roll me in a game.", "A die."),
    ("I carry my house and leave a shiny trail.", "A snail."),
    ("You put me on your feet. I have a tongue but cannot talk.", "A shoe."),
    ("I have black and white keys. Press them to make music.", "A piano."),
    ("Turn me upside down and sand starts counting the time.", "An hourglass."),
    ("I land on your nose in winter. I have six sides.", "A snowflake."),
)
ACTIVITIES = ("Stories", "Three words", "Riddles")


class Shared(Gtk.ApplicationWindow):
    def __init__(self, app):
        if not policy.current.shared:
            raise PermissionError("Open a shared session first.")
        super().__init__(application=app, title="Codi Voice • Shared")
        self.set_icon_from_file(str(ICON))
        self.get_style_context().add_class("codi")
        self.get_style_context().add_class("practice")
        self.appearance = reading.Appearance(self)
        monitor = Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(
            0
        )
        area = monitor.get_workarea()
        self.compact = area.width < 1250 or area.height < 840
        if self.compact:
            self.get_style_context().add_class("compact")
        self.set_default_size(min(1100, area.width - 48), min(705, area.height - 122))
        self.set_position(Gtk.WindowPosition.CENTER)
        self.speaker = engine.Speaker()
        self.idea = 0
        self.game = 0
        self.revealed = False
        self.updating = False
        self.operation = ""
        self.token = None
        self.timer = None
        self.closing = False
        self.finish = threading.Event()
        self.build()
        self.mic_key = MicrophoneKey(self)
        self.connect("notify::is-active", self.focus)
        self.connect("key-press-event", self.key)
        self.connect("destroy", self.closed)
        self.presence = presence.Watch(self, lambda sleep: self.clear())
        self.show_all()
        self.update()
        self.status(
            "The microphone is off."
            if policy.allowed("microphone")
            else "Listening is disabled on this device."
        )

    def build(self):
        main = pad(column(8 if self.compact else 14), 14 if self.compact else 19)
        self.add(main)
        top = add(main, row(12))
        add(
            top, Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ICON), 50, 50, True))
        )
        add(top, label("Codi Voice", "brand"))
        add(top, label("Shared · On device", "badge"))
        add(top, label(""), True)
        self.large = add(top, button("Large text", self.reading_style, style="scope", toggle=True))
        self.contrast = add(top, button("Contrast", self.reading_style, style="scope", toggle=True))
        self.clear_button = add(top, button("Clear", self.clear, "edit-clear-symbolic", "plain"))
        add(top, button("Exit", self.close, "window-close-symbolic", "plain"))
        choices = add(main, row(5))
        choices.set_name("tabs")
        choices.set_homogeneous(True)
        self.choices = [
            add(choices, button(name, lambda n=n: self.activity(n), style="scope", toggle=True), True)
            for n, name in enumerate(ACTIVITIES)
        ]
        content = add(main, row(14), True)
        content.set_homogeneous(True)
        stage = add(content, column(0), True)
        stage.set_size_request(310, -1)
        stage.set_name("voice")
        left = add(stage, pad(column(10 if self.compact else 16), 16 if self.compact else 21), True)
        self.kind = add(left, label("STORY STARTER", "kicker", align=0.5))
        self.prompt = add(left, label(IDEAS[0], "time", wrap=True, align=0.5), True)
        self.prompt.set_max_width_chars(19)
        self.prompt.set_justify(Gtk.Justification.CENTER)
        self.other = add(left, button("Next idea", self.next_idea, "go-next-symbolic"))
        self.listen = add(left, button("Speak", self.toggle, "audio-input-microphone-symbolic", "record"))
        board = add(content, column(), True)
        board.set_name("panel")
        page = add(board, pad(column(12), 21), True)
        header = add(page, row(9))
        add(header, label("Your words", "title"), True)
        self.clock = add(header, label("", "badge"))
        self.meter = add(page, Gtk.ProgressBar())
        self.meter.get_accessible().set_name("Microphone level")
        self.scroll = add(page, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.text = label("", "shared-words", wrap=True)
        self.text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.text.set_max_width_chars(31)
        self.text.set_yalign(0.0)
        self.scroll.add(self.text)
        self.placeholder = add(
            page,
            label("Tell a story of your own or take turns with a friend.", "shared-words", wrap=True),
            True,
        )
        self.placeholder.set_max_width_chars(26)
        self.hint = add(page, label("", "meta", wrap=True))
        self.hint.set_max_width_chars(45)
        controls = add(page, row())
        self.reveal = add(controls, button("Show answer", self.answer, "dialog-question-symbolic"))
        self.say = add(
            controls, button("Hear idea", self.read, "audio-volume-high-symbolic", "primary"), True
        )
        self.cancel = add(controls, button("Stop", self.clear, "process-stop-symbolic", "risk"))
        self.note = add(main, label("", "status", wrap=True))
        self.note.set_max_width_chars(72)

    def status(self, text):
        self.note.set_text(text)
        self.note.get_accessible().set_description(text)

    def reading_style(self):
        self.appearance.apply(
            {"reading": "125" if self.large.get_active() else "100", "contrast": self.contrast.get_active()}
        )

    def update(self):
        mic = policy.allowed("microphone")
        heard = bool(self.text.get_text())
        busy = bool(self.operation)
        listening = self.operation == "record"
        self.updating = True
        try:
            for index, choice in enumerate(self.choices):
                choice.set_active(index == self.game)
                choice.set_sensitive(not busy)
        finally:
            self.updating = False
        self.reveal.set_visible(self.game == 2)
        self.reveal.set_sensitive(not busy)
        self.reveal.set_label("Show clue" if self.revealed else "Show answer")
        self.kind.set_text(
            ("STORY STARTER", "USE ALL THREE", "ONE ANSWER" if self.revealed else "WHAT AM I?")[self.game]
        )
        self.prompt.set_text(self.question())
        self.other.set_label(("Next idea", "New words", "Next riddle")[self.game])
        self.other.set_sensitive(not busy)
        self.listen.set_visible(mic)
        self.listen.set_sensitive((not busy or listening) and not self.finish.is_set())
        self.listen.set_name("listening" if listening else "record")
        style_button(
            self.listen,
            "Finish" if listening else "Speak again" if heard else "Speak",
            "media-playback-stop-symbolic" if listening else "audio-input-microphone-symbolic",
        )
        self.cancel.set_visible(busy)
        self.meter.set_visible(listening)
        self.scroll.set_visible(heard)
        self.placeholder.set_visible(not heard)
        self.placeholder.set_text(
            "Listening…"
            if listening
            else "Finding the words…"
            if self.operation == "transcribe"
            else (
                "Tell a story of your own or take turns with a friend.",
                "Can you fit all three words into one silly sentence?",
                "Did you think of another answer?"
                if self.revealed
                else "Think of an answer, then check your guess.",
            )[self.game]
        )
        self.clock.set_visible(listening)
        self.say.set_sensitive(not busy)
        self.say.set_label(
            "Read my words"
            if heard and not self.revealed
            else ("Hear idea", "Hear words", "Hear answer" if self.revealed else "Hear clue")[self.game]
        )
        self.clear_button.set_sensitive(heard or busy)
        self.hint.set_text(
            "This clears in a minute or when you leave. Tap Clear before passing the device."
            if heard
            else "Ask your friends first. Tap Speak, talk and tap Finish. No recording goes into your library."
            if mic
            else "Take turns reading an idea with a friend. Tap Hear idea to listen."
        )

    def cancel_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None

    def clear(self):
        self.cancel_timer()
        self.revealed = False
        if self.token:
            self.token.set()
            self.finish.set()
        self.text.set_text("")
        self.meter.set_fraction(0)
        self.update()
        self.status("Stopping…" if self.token else "Cleared. Ready for the next person.")
        return False

    def expire(self):
        self.timer = None
        return self.clear()

    def activity(self, index):
        if self.updating or self.operation:
            return
        if index != self.game:
            self.game = index
            self.idea = 0
            self.clear()
        else:
            self.update()

    def question(self):
        if self.game == 2:
            return RIDDLES[self.idea][int(self.revealed)]
        return (IDEAS, TRIOS)[self.game][self.idea]

    def answer(self):
        if self.game == 2 and not self.operation:
            self.revealed = not self.revealed
            self.update()

    def next_idea(self):
        if not self.operation:
            self.idea = (self.idea + 1) % len((IDEAS, TRIOS, RIDDLES)[self.game])
            self.clear()

    def focus(self, *_):
        if not self.is_active() and (self.operation or self.text.get_text()):
            self.clear()

    def key(self, _, event):
        if event.keyval == Gdk.KEY_Escape:
            self.clear()
            return True
        if event.keyval == Gdk.KEY_F8:
            if self.mic_key.first(event):
                self.toggle()
            return True
        return False

    def closed(self, *_):
        self.closing = True
        self.cancel_timer()
        if self.token:
            self.token.set()
            self.finish.set()

    def toggle(self):
        if self.operation == "record":
            self.finish.set()
            self.update()
            return
        if self.operation or not policy.allowed("microphone") or not self.is_active():
            return
        self.clear()
        self.meter.set_fraction(0)
        self.clock.set_text("00:00 / 00:30")
        self.start("record", "Opening microphone…")

    def read(self):
        if not self.operation and self.is_active():
            self.start(
                "speak",
                "Reading aloud. The microphone is off.",
                self.prompt.get_text() if self.revealed else self.text.get_text() or self.prompt.get_text(),
            )

    def start(self, kind, message, text=""):
        guard = presence.Guard()
        if guard.expired():
            return
        self.cancel_timer()
        self.operation = kind
        self.token = token = threading.Event()
        self.finish = finish = threading.Event()
        self.status(message)
        self.update()

        def meter(now=None, values=None):
            if not self.closing and not token.is_set() and self.token is token:
                if now is None:
                    self.operation = "transcribe"
                    self.status("Listening stopped. Turning speech into words…")
                    self.update()
                else:
                    self.status("Listening for up to 30 seconds. Tap Finish when you’re done.")
                    self.meter.set_fraction(values.get(audio.MIC, 0.0))
                    self.clock.set_text(now + " / 00:30")
            return False

        def done(result, error):
            if self.closing or self.token is not token:
                return False
            self.operation = ""
            self.token = None
            self.finish = threading.Event()
            if token.is_set() or guard.expired() or not self.is_active():
                self.clear()
                return False
            if kind == "record" and not error:
                self.text.set_text(result)
                self.scroll.get_vadjustment().set_value(0)
            self.update()
            if self.text.get_text():
                self.timer = GLib.timeout_add_seconds(CLEAR_AFTER, self.expire)
            self.status(
                error
                or (
                    "Finished reading."
                    if kind == "speak"
                    else "The microphone is off. Check what Codi heard."
                    if result
                    else "No words heard. Try speaking again."
                )
            )
            return False

        def work():
            result = ""
            error = ""
            try:
                if kind == "speak":
                    self.speaker.speak(text, token)
                else:
                    result = audio.short_take(
                        finish,
                        token,
                        lambda *data: GLib.idle_add(meter, *data),
                        lambda: GLib.idle_add(meter),
                    )
            except engine.Cancelled:
                pass
            except audio.TurnHint as exc:
                error = str(exc)
            except OSError, RuntimeError, ValueError, subprocess.SubprocessError:
                error = (
                    "Check the speaker and try again."
                    if kind == "speak"
                    else "No words yet. Check the microphone and try again."
                )
            except Exception:
                error = "Could not finish. Clear and try again."
            GLib.idle_add(done, result, error)

        threading.Thread(target=work, daemon=False, name="shared-turn").start()
