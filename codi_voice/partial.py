"""Rolling, disposable on-device draft previews for short voice turns."""

from __future__ import annotations

import os
import threading
import time
import wave

from . import audio, engine, policy


def decode(pcm, stop, *, cpu, prompt, quick=True):
    """Send a complete short WAV through an anonymous descriptor."""
    with os.fdopen(os.memfd_create("codi-partial", os.MFD_CLOEXEC), "w+b") as buf:
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
            wav.writeframes(pcm)
        buf.seek(0)
        return engine.transcribe(buf.fileno(), stop, cpu=cpu, quick=quick, prompt=prompt)


class Preview:
    """Keep only the newest audio. Never queue work behind a slow ASR device."""

    first = int(1.25 * audio.RATE) * 2
    interval = int(1.55 * audio.RATE) * 2
    limit = 12 * audio.RATE * 2

    def __init__(self, update, *, cpu=False, prompt=""):
        self.update = update
        self.cpu = cpu
        self.prompt = prompt
        self.stop = threading.Event()
        self.changed = threading.Condition()
        self.pcm = bytearray()
        self.total = 0
        self.next_at = self.first
        self.worker = threading.Thread(target=self._run, name="speech-preview", daemon=True)

    def __enter__(self):
        policy.require("microphone")
        if policy.current.shared:
            raise PermissionError("Shared sessions do not keep a rolling draft.")
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        with self.changed:
            self.pcm.clear()
            self.changed.notify()
        self.worker.join(timeout=4)

    def feed(self, block):
        if self.stop.is_set():
            return
        with self.changed:
            self.pcm.extend(block[-self.limit :])
            if len(self.pcm) > self.limit:
                del self.pcm[: -self.limit]
            self.total += len(block)
            if self.total >= self.next_at:
                self.changed.notify()

    def _run(self):
        previous = ""
        try:
            while not self.stop.is_set():
                with self.changed:
                    self.changed.wait_for(lambda: self.stop.is_set() or self.total >= self.next_at)
                    if self.stop.is_set():
                        return
                    self.next_at = self.total + self.interval
                    pcm = bytes(self.pcm)
                    tail = self.total > self.limit
                if audio.level(pcm[-self.interval :]) < 0.002:
                    continue
                started = time.monotonic()
                text = decode(pcm, self.stop, cpu=self.cpu, prompt=self.prompt)
                if self.stop.is_set():
                    return
                if text and text != previous:
                    previous = text
                    self.update(("… " if tail or len(text) > 200 else "") + text[-200:])
                # Leave capacity for the recording and other local tasks.
                self.stop.wait(min(1.2, (time.monotonic() - started) * 0.4))
        except engine.Cancelled:
            return
        except OSError, RuntimeError, ValueError, wave.Error:
            if not self.stop.is_set():
                self.stop.set()
                self.update("Preview unavailable. Recording continues.")
