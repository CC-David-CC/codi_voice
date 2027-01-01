"""One foreground local request with cancellable audio and an optional next turn."""

from __future__ import annotations

import queue
import re
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass

from . import audio, engine, partial, policy, speech_gate


class Stop:
    def __init__(self, *events):
        self.events = events

    def is_set(self):
        return any(event.is_set() for event in self.events)

    def wait(self, timeout):
        return self.is_set() or self.events[0].wait(timeout) or self.is_set()


class Sentences:
    """Keep an incomplete sentence or code fence between streamed fragments."""

    end = re.compile(r'[.!?]+[”"’)]*(?=\s)|\n')
    short = re.compile(r"(?:\b(?:mr|mrs|dr|ms|etc|prof|st|e\.g|i\.e)|\b[a-z])\.$", re.I)
    fence = "\x60" * 3

    def __init__(self):
        self.pending = ""
        self.code = False

    def feed(self, text, final=False):
        self.pending += text
        while self.pending:
            fence = self.pending.find(self.fence)
            if self.code:
                if fence < 0:
                    self.pending = self.pending[-2:]
                    return
                self.code = False
                self.pending = self.pending[fence + 3 :]
                continue
            before = self.pending if fence < 0 else self.pending[:fence]
            cut = 0
            for match in self.end.finditer(before):
                if not self.short.search(before[: match.end()]):
                    cut = match.end()
                    break
            if not cut and (fence >= 0 or final):
                cut = len(before)
            if not cut and len(before) > 220:
                cut = before.rfind(" ", 80, 220)
                if cut < 0:
                    cut = 220
            if cut:
                part = self.pending[:cut].strip()
                self.pending = self.pending[cut:]
                if part:
                    yield part
            elif fence == 0:
                self.pending = self.pending[3:]
                self.code = True
                yield "Code shown on screen."
            else:
                break


def duplicate(text, reply):
    """Stop a hands-free loop if the recognizer simply returned our own words."""

    def words(s):
        return re.findall(r"\w+", s.casefold())[:1000]

    incoming = words(text)
    spoken = words(reply)
    if not incoming:
        return True
    if not spoken:
        return False
    if " " + " ".join(incoming) + " " in " " + " ".join(spoken) + " ":
        return True
    if len(incoming) < 4:
        return False
    pairs = set(zip(spoken, spoken[1:], strict=False))
    return sum(pair in pairs for pair in zip(incoming, incoming[1:], strict=False)) >= 0.65 * (
        len(incoming) - 1
    )


@dataclass
class Result:
    answer: str = ""
    complete: bool = False
    followup: str = ""
    notice: str = ""


class Listener:
    """Only armed by an explicit foreground choice. The raw WAV is retained."""

    def __init__(self, options, stop, skip, finish, emit):
        policy.require("voice_interrupt")
        self.options = options
        self.stop = stop
        self.finish = finish
        self.emit = emit
        self.error = ""
        self.turn = speech_gate.Turn(interrupt=skip)
        self.worker = threading.Thread(target=self.capture, name="next-voice-turn")

    def start(self):
        self.worker.start()
        deadline = time.monotonic() + 6
        while not self.turn.ready.wait(0.05):
            engine.check(self.stop)
            if not self.worker.is_alive() or time.monotonic() > deadline:
                self.finish.set()
                raise RuntimeError("The microphone did not start.")

    def capture(self):
        try:
            engine.check(self.stop)
            sources = audio.inputs(
                False,
                self.options["microphone"],
                stop=self.stop,
                notify=lambda msg: self.emit("status", msg),
            )
            engine.check(self.stop)
            if self.finish.is_set():
                return
            self.emit("listening", True)
            location = audio.new_recording("Talk", self.options["other_days"])
            preview = (
                partial.Preview(lambda text: self.emit("preview", text), cpu=self.options["cpu"])
                if self.options["partial"]
                else nullcontext()
            )
            policy.audit("capture_start", "Talk")
            with preview as streaming:
                audio.capture(
                    location,
                    sources,
                    self.finish,
                    self.stop,
                    lambda t, v: self.emit("meter", (t, v)),
                    hands_free=True,
                    turn=self.turn,
                    preview=streaming,
                )
            policy.audit("capture_stop", "Talk")
        except engine.Cancelled:
            policy.audit("capture_stop", "Talk")
        except speech_gate.Quiet as exc:
            policy.audit("capture_stop", "Talk")
            self.error = str(exc)
        except Exception:
            policy.audit("capture_failed", "Talk")
            self.error = "Microphone interrupted. Check the selected input and Recordings."
        finally:
            self.emit("listening", False)

    def complete(self, reply):
        self.turn.reply_over()
        if self.worker.is_alive():
            self.emit("waiting", None)
        self.worker.join()
        engine.check(self.stop)
        if self.error:
            return "", self.error
        if not self.turn.gate.started:
            return "", "No voice detected. Listening stopped."
        self.emit("status", "Transcribing your next turn on this device…")
        try:
            text = partial.decode(
                bytes(self.turn.cleaned),
                self.stop,
                cpu=self.options["cpu"],
                quick=self.options["quick"],
                prompt="",
            )
        except engine.Cancelled:
            raise
        except Exception:
            return "", "Couldn’t transcribe the next turn. The audio is in Recordings."
        if not text:
            return "", "No clear follow-up. Tap Speak to try again."
        if duplicate(text, reply):
            return "", "Possible echo. Listening stopped. Try a headset or lower the volume."
        return text, ""


class Reply:
    """Stream text and speech in parallel. Tapping Interrupt keeps the next turn."""

    def __init__(self, options, hands, interrupt, emit):
        self.options = dict(options)
        if hands:
            policy.require("hands_free")
        if interrupt:
            policy.require("voice_interrupt")
        self.hands = hands
        self.interrupt = hands and interrupt
        self.aloud = hands or options["say"]
        self.emit = emit
        self.skip = threading.Event()
        self.finish = threading.Event()
        self.queue = queue.SimpleQueue()
        self.buffer = Sentences()
        self.listener = None
        self.result = Result()
        self.heard = ""
        self.last = 0
        self.failed = threading.Event()

    def delta(self, fragment):
        self.result.answer += fragment
        if len(self.result.answer) > 24000:
            raise RuntimeError("The local answer was too long.")
        now = time.monotonic()
        if now - self.last >= 0.06:
            self.emit("text", self.result.answer)
            self.last = now
        if self.aloud and not self.failed.is_set():
            for sentence in self.buffer.feed(fragment):
                self.queue.put(sentence)

    def play(self, speaker, stop):
        token = Stop(self.skip, stop, self.failed)
        device = None

        def before(pcm):
            engine.check(token)
            if self.interrupt:
                if not self.listener:
                    self.listener = Listener(self.options, stop, self.skip, self.finish, self.emit)
                    self.listener.start()
                self.listener.turn.echo.add(pcm)
            self.emit("speaking", self.interrupt)

        try:
            while True:
                part = self.queue.get()
                if part is None:
                    return
                engine.check(token)
                if device is None:
                    device = audio.output_name(
                        self.options["output"], token, lambda v: self.emit("status", v)
                    )
                self.heard += part + " "
                speaker.speak(part, token, on_audio=before, device=device)
        except engine.Cancelled:
            pass
        except Exception:
            self.failed.set()
            self.finish.set()

    def run(self, backend, speaker, question, history, stop):
        engine.check(stop)
        worker = (
            threading.Thread(target=self.play, args=(speaker, stop), name="spoken-response")
            if self.aloud
            else None
        )
        if worker:
            worker.start()
        ok = False
        try:
            try:
                answer = backend.chat(
                    question, history, Stop(self.skip, stop), self.options["cpu"], on_text=self.delta
                )
                self.result.answer = answer
                self.result.complete = True
                self.emit("text", answer)
                if worker:
                    for sentence in self.buffer.feed("", final=True):
                        self.queue.put(sentence)
            except engine.Cancelled:
                if not self.skip.is_set() or stop.is_set():
                    raise
            ok = True
        finally:
            if not ok or stop.is_set():
                self.skip.set()
                self.finish.set()
            if worker:
                self.queue.put(None)
                worker.join()
            if self.listener and (not ok or stop.is_set() or self.failed.is_set()):
                self.finish.set()
                if self.listener.worker.ident is not None:
                    self.listener.worker.join()
        engine.check(stop)
        if self.failed.is_set():
            self.result.notice = "Speech stopped. Check your audio devices and installed speech pack."
        elif self.listener:
            self.result.followup, self.result.notice = self.listener.complete(self.heard)
        return self.result
