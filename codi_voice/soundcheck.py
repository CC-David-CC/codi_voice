"""Optional live input levels. No WAV, recognizer, speaker model or agent."""

from __future__ import annotations

import os
import selectors
import shutil
import subprocess
import time
from contextlib import ExitStack
from dataclasses import dataclass, field

from . import audio, engine, paths, policy, presence
from .capture_state import RESERVE, Health

DURATION = 8


def authorize(computer):
    if policy.current.shared:
        raise PermissionError("Meeting checks are unavailable in Shared.")
    policy.require("microphone")
    if computer:
        policy.require("computer_audio")


@dataclass(frozen=True)
class Selection:
    mic: str
    output: str = ""

    def inputs(self, stop, notify=None):
        authorize(bool(self.output))
        if not self.mic or self.mic.casefold().endswith(".monitor"):
            raise ValueError("Choose a microphone.")
        return audio.inputs(bool(self.output), self.mic, self.output, stop=stop, notify=notify)


@dataclass(frozen=True)
class Sources:
    mics: dict
    outputs: dict
    selected: Selection
    seconds: int
    computer: bool

    @property
    def valid(self):
        return self.selected.mic in self.mics and (
            not self.computer or self.selected.output in self.outputs
        )


def capacity(free, computer):
    channels = 2 if computer else 1
    return min(audio.MEETING_LIMIT, max(0, (free - RESERVE) // (2 * audio.RATE * channels)))


def default(kind):
    try:
        return subprocess.check_output(
            ["pactl", "get-default-" + kind], stderr=subprocess.DEVNULL, timeout=3, text=True
        ).strip()
    except OSError, ValueError, subprocess.SubprocessError:
        return ""


def inspect(selected, computer):
    """Find the exact routes to display, without opening any stream."""
    authorize(computer)
    mics = audio.device_choices("sources")
    outputs = audio.device_choices("sinks") if computer else {}
    source = selected.mic or default("source")
    sink = (selected.output or default("sink")) if computer else ""
    return Sources(
        mics,
        outputs,
        Selection(source, sink),
        capacity(shutil.disk_usage(paths.RECORDINGS).free, computer),
        computer,
    )


@dataclass
class Reading:
    health: Health = field(default_factory=Health)
    signal: float = 0.0
    sound: float = 0.0
    seconds: float = 0.0
    clipped: bool = False
    disconnected: bool = False

    def feed(self, now, pcm):
        rms = audio.level(pcm)
        self.health.sample(now, rms, pcm)
        self.clipped |= self.health.clipped_until > now
        duration = len(pcm) / (2 * audio.RATE)
        self.seconds += duration
        if rms >= 0.002:
            self.sound += duration
        self.signal = max(self.signal, min(1.0, rms * 9))

    def status(self, now, done=False):
        if self.disconnected:
            return "Disconnected"
        if self.health.stalled(now):
            return "No data"
        if not self.seconds:
            return "No data" if done else "Waiting"
        if self.clipped:
            return "Clipping"
        if self.sound >= 0.18:
            return "Heard sound"
        return "Little sound" if done else "Quiet"

    def snapshot(self, now, done=False):
        result = (self.signal, self.status(now, done))
        self.signal = 0.0
        return result


def measure(selected, stop, show, guard):
    """Open on explicit request only. Drop each PCM block after measuring it."""
    token = presence.Playback(stop)

    def check():
        engine.check(token)
        if guard.expired():
            raise engine.Cancelled()

    check()
    devices = selected.inputs(token)
    meters = {name: Reading() for name in devices}
    check()
    policy.audit("level_check_start", "Meeting")
    try:
        with ExitStack() as stack:
            io = stack.enter_context(selectors.DefaultSelector())
            tails = dict.fromkeys(devices, b"")
            for name, device in devices.items():
                check()
                proc = audio.open_input(stack, name, device)
                io.register(proc.stdout, selectors.EVENT_READ, name)
            started = time.monotonic()
            sent = -1.0
            while True:
                check()
                now = time.monotonic() - started
                if now >= DURATION or not io.get_map():
                    return {name: meter.status(now, True) for name, meter in meters.items()}
                if now - sent >= 0.12:
                    show(max(1, DURATION - int(now)), {name: m.snapshot(now) for name, m in meters.items()})
                    sent = now
                for key, _ in io.select(0.08):
                    check()
                    name = key.data
                    data = os.read(key.fd, 8192)
                    if not data:
                        io.unregister(key.fileobj)
                        meters[name].disconnected = True
                        continue
                    data = tails[name] + data
                    n = len(data) & ~1
                    tails[name] = data[n:]
                    if n:
                        meters[name].feed(now, data[:n])
    finally:
        policy.audit("level_check_stop", "Meeting")
