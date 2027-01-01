"""Touch controls and the lifetime of a Talk request live on GTK's main thread."""

from __future__ import annotations

from gi.repository import GLib, Gtk

from . import audio, paths, policy, talk
from .talk_history import Memory
from .ui_parts import add, put, read, style_button


class Conversation:
    def __init__(self, owner, panel):
        self.owner = owner
        self.reply = None
        self.answer = ""
        self.question = ""
        self.speaking = False
        self.memory = Memory(owner.options["talk_history"])
        owner.dialogue["Talk"] = self.memory.restore()
        self.overlap = add(panel, Gtk.CheckButton(label="Interrupt by voice"))
        self.overlap.get_accessible().set_description(
            "Keep the microphone on and save audio during Codi’s replies."
        )
        owner.hands.connect("toggled", self.changed)
        self.overlap.connect("toggled", self.changed)

    def changed(self, *_):
        w = self.owner
        if not w.hands.get_active():
            self.overlap.set_active(False)
        if w.mode == "Talk" and not w.busy:
            w.refresh()
            if w.hands.get_active():
                w.info("Tap Speak to start. Stop or leave Codi to end hands-free turns.")
            else:
                w.info("Hands-free off. Each tap starts one voice turn.")

    def render(self):
        w = self.owner
        enabled = w.mode == "Talk" and policy.allowed("hands_free") and not w.settings.warning
        w.hands.set_visible(enabled)
        self.overlap.set_visible(
            enabled and w.hands.get_active() and policy.allowed("voice_interrupt") and paths.VAD.is_file()
        )
        if w.mode != "Talk":
            return
        if w.hands.get_active():
            w.subtext.set_text(
                "Mic stays on and saves audio during replies. Try a headset in loud rooms."
                if self.overlap.get_active()
                else "Codi listens again after speaking. Each turn saves audio."
            )
        elif self.memory.active:
            w.subtext.set_text("Local history is on. Clear removes saved text. Audio stays in Recordings.")
        if self.reply:
            self.paint(reset=True)

    def paint(self, reset=False):
        w = self.owner
        if not self.answer:
            return
        text = f"You    {self.question}\nCodi    {self.answer}"
        if reset:
            self.written = ""
            self.prefix = read(w.result)
        if text.startswith(self.written):
            buffer = w.result.get_buffer()
            adj = w.result.get_vadjustment()
            follow = not self.written or (
                not buffer.get_has_selection()
                and adj.get_upper() - adj.get_page_size() - adj.get_value() < 30
            )
            change = ("" if self.written or not self.prefix else "\n\n") + text[len(self.written) :]
            buffer.insert(buffer.get_end_iter(), change)
            if follow:
                w.result.scroll_to_iter(buffer.get_end_iter(), 0, True, 0, 1)
        else:
            put(w.result, self.prefix + ("\n\n" if self.prefix else "") + text, end=True)
        self.written = text

    def interrupt(self):
        if not self.reply:
            return False
        w = self.owner
        if self.speaking:
            self.reply.skip.set()
            self.speaking = False
            w.mic.set_sensitive(False)
            w.info("Interrupting…")
        elif w.recording:
            self.reply.finish.set()
            w.mic.set_sensitive(False)
        return True

    def event(self, reply, kind, value):
        w = self.owner
        if self.reply is not reply or w.closing or w.stop.is_set() or not w.busy:
            return False
        if kind == "text":
            self.answer = value
            self.paint()
        elif kind == "listening":
            w.recording = value
            self.speaking = False
            w.level.set_fraction(0)
            w.timer.set_text("00:00")
            w.refresh()
            w.info("Starting microphone. Saving in Recordings." if value else "Microphone off.")
        elif kind == "speaking":
            self.speaking = True
            style_button(w.mic, "Interrupt", "media-playback-pause-symbolic")
            w.mic.set_sensitive(True)
            w.info("Speaking. Mic on and saving audio." if w.recording else "Speaking. Microphone off.")
        elif kind == "meter" and w.recording:
            stamp, levels = value
            w.timer.set_text(stamp)
            w.level.set_fraction(levels.get(audio.MIC, 0))
            w.signal.queue_draw()
        elif kind == "waiting" and w.recording:
            self.speaking = False
            style_button(w.mic, "Finish", "media-playback-stop-symbolic")
            w.mic.set_sensitive(True)
            w.info("Listening. Saving in Recordings. Tap Stop to end.")
        elif kind == "preview" and w.recording:
            w.live_text.set_text("Live   " + value)
        elif kind == "status":
            w.info(value)
        return False

    def ask(self, question, history):
        w = self.owner
        if not question or w.busy:
            return
        if not w.is_active():
            w.hands.set_active(False)
        self.answer = self.written = ""
        self.question = question
        self.prefix = read(w.result)
        self.speaking = False

        def emit(kind, value):
            GLib.idle_add(self.event, reply, kind, value)

        hands = w.hands.get_active() and policy.allowed("hands_free") and not w.settings.warning
        reply = self.reply = talk.Reply(w.options, hands, hands and self.overlap.get_active(), emit)

        def reset():
            self.reply = None
            self.answer = ""
            self.question = ""
            self.written = self.prefix = ""
            self.speaking = False

        def commit(result):
            reset()
            put(w.draft, "")
            if result.answer.strip():
                tag = "Codi" if result.complete else "Codi (interrupted)"
                w.dialogue["Talk"].append((question, tag, result.answer.strip()))
                del w.dialogue["Talk"][:-12]
                if result.complete:
                    warning = self.memory.remember(question, result.answer)
                    if warning:
                        result.notice = warning
            w.refresh()

        def failed(message):
            if reply.result.complete:
                commit(reply.result)
                message = reply.result.notice or "Stopped. Your completed reply is here."
            else:
                reset()
                w.refresh()
            w.info(message)

        def done(result):
            commit(result)
            if result.notice:
                w.hands.set_active(False)
                if result.followup:
                    put(w.draft, result.followup, end=True)
                w.info(result.notice)
            elif hands and w.hands.get_active() and w.is_active():
                if result.followup:
                    w.received(result.followup)
                else:
                    w.toggle_mic()
            else:
                w.info("Interrupted." if reply.skip.is_set() else "Answered on this device.")

        w.run_job(
            "Thinking on this device…",
            lambda stop, _: reply.run(w.backend, w.speaker, question, history, stop),
            done,
            on_error=failed,
        )
