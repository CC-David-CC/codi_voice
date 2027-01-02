"""One fresh local dictation take. No assistant, screen or automatic submission."""

from __future__ import annotations

import threading
from contextlib import nullcontext

from . import audio, engine, partial, policy, presence


class Take:
    def __init__(self, options, words):
        self.options = options.copy()
        self.words = words
        self.finish = threading.Event()
        self.stop = threading.Event()
        self.guard = presence.Guard()

    def run(self, meter, preview_text, transcribing, status):
        policy.require("microphone")
        if self.guard.expired() or policy.current.shared:
            raise RuntimeError("Unlock the desktop to start a personal dictation.")
        opts = self.options
        stop = self.stop
        devices = audio.inputs(False, opts["microphone"], opts["output"], stop=stop, notify=status)
        engine.check(stop)
        prompt = self.words.prompt()
        preview = (
            partial.Preview(preview_text, cpu=opts["cpu"], prompt=prompt)
            if opts["partial"]
            else nullcontext()
        )
        state = audio.Controls()
        state.guard = self.guard
        folder = audio.new_recording("Dictate", opts["other_days"])
        policy.audit("capture_start", "Dictate")
        try:
            with preview as streaming:
                tracks = audio.capture(
                    folder,
                    devices,
                    self.finish,
                    stop,
                    meter,
                    notify=status,
                    controls=state,
                    preview=streaming,
                )
        except engine.Cancelled:
            policy.audit("capture_stop", "Dictate")
            raise
        except Exception:
            policy.audit("capture_failed", "Dictate")
            raise
        policy.audit("capture_stop", "Dictate")
        transcribing()
        engine.check(stop)
        if self.guard.expired():
            raise engine.Cancelled()
        result = audio.recognize(
            tracks,
            stop,
            lambda *_: None,
            quick=opts["quick"],
            cpu=opts["cpu"],
            prompt=prompt,
        )
        return self.words.apply(result.strip())
