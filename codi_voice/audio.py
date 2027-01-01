"""Short voice turns and optional separate meeting tracks over PulseAudio."""

from __future__ import annotations

import os
import selectors
import subprocess as sp
import tempfile
import time
import wave
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .engine import check, terminate, transcribe

RATE = 16000
WINDOW = 36
MIC = "Microphone"
PLAYBACK = "Computer"


def stamp(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes:02}:{seconds:02}"


def level(pcm):
    import numpy as np

    if len(pcm) < 2:
        return 0.0
    samples = np.frombuffer(pcm[: len(pcm) & ~1], dtype="<i2").astype("float32")
    return float(np.sqrt(np.mean(samples * samples))) / 32768


@dataclass
class VoiceGate:
    # Only used while the hands-free switch is armed in the foreground.
    threshold: float = 0.012
    heard: float = 0
    voiced: float = 0

    def done(self, elapsed, rms, seconds):
        if rms >= self.threshold:
            self.heard = elapsed
            self.voiced += seconds
        return self.voiced > 0.18 and elapsed - self.heard > 1.35 or elapsed > 50


def inputs(system_audio):
    devices = {MIC: "@DEFAULT_SOURCE@"}
    if system_audio:
        sink = sp.check_output(["pactl", "get-default-sink"], text=True, timeout=4).strip()
        if not sink:
            raise RuntimeError("Select an audio output before including computer sound.")
        devices[PLAYBACK] = sink + ".monitor"
    return devices


def capture(folder, devices, finish, stop, meter, *, hands_free=False, meeting=False):
    """The UI explicitly arms each capture. Keep audio separate from speakers."""
    if hands_free and meeting:
        raise ValueError("Hands-free listening is only available in Talk.")
    streams = {}
    channels = {}
    gate = VoiceGate()
    limit = 60 * 120 if meeting else 180
    start = time.monotonic()
    with ExitStack() as stack:
        multiplexer = stack.enter_context(selectors.DefaultSelector())
        for index, (label, device) in enumerate(devices.items()):
            check(stop)
            path = Path(folder) / f"channel-{index}.wav"
            proc = sp.Popen(
                [
                    "parec",
                    "--raw",
                    "--format=s16le",
                    "--rate=16000",
                    "--channels=1",
                    "--latency-msec=70",
                    "--device=" + device,
                    "--client-name=Codi Voice",
                    "--stream-name=" + label,
                ],
                stdin=sp.DEVNULL,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
            )
            stack.callback(proc.stdout.close)
            stack.callback(terminate, proc)
            output = stack.enter_context(wave.open(str(path), "wb"))
            output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            streams[label] = path
            channels[label] = (proc, output)
            multiplexer.register(proc.stdout, selectors.EVENT_READ, label)
        last = 0.0
        peak = 0.0
        while not finish.is_set():
            check(stop)
            elapsed = time.monotonic() - start
            if elapsed >= limit:
                break
            for key, _ in multiplexer.select(0.08):
                label = key.data
                proc, output = channels[label]
                block = os.read(key.fd, 8192)
                if not block:
                    raise RuntimeError(f"{label} is unavailable. Check the selected audio devices.")
                output.writeframesraw(block)
                rms = level(block)
                peak = max(peak, rms)
                if hands_free and gate.done(elapsed, rms, len(block) / (2 * RATE)):
                    finish.set()
            if elapsed - last > 0.12 and all(out.getnframes() for _, out in channels.values()):
                meter(stamp(elapsed), min(1.0, peak * 9))
                last, peak = elapsed, 0.0
            if hands_free and gate.voiced < 0.18 and elapsed > 14:
                raise ValueError("No voice detected. Listening stopped.")
            if elapsed > 5 and any(out.getnframes() == 0 for _, out in channels.values()):
                raise RuntimeError("No audio from a selected source. Check the input device.")
        check(stop)
    return streams


def read_pcm(f, seconds):
    """Convert 16-bit PCM WAV to 16 kHz mono, one bounded slice at a time."""
    import numpy as np

    if f.getsampwidth() != 2 or f.getnchannels() not in (1, 2):
        raise ValueError("Choose a 16-bit PCM WAV with one or two channels.")
    sample_rate = f.getframerate()
    if not 8000 <= sample_rate <= 192000:
        raise ValueError("Unsupported WAV sample rate.")
    raw = f.readframes(sample_rate * seconds)
    if not raw:
        return b""
    samples = np.frombuffer(raw, dtype="<i2")
    if f.getnchannels() == 2:
        samples = samples.reshape((-1, 2)).mean(axis=1)
    if sample_rate != RATE:
        samples = np.interp(
            np.arange(0, len(samples), sample_rate / RATE), np.arange(len(samples)), samples
        )
    return samples.astype("<i2").tobytes()


def recognize(tracks, stop, progress, *, meeting=False, cpu=False, quick=False):
    lines = []
    with ExitStack() as stack:
        folder = stack.enter_context(tempfile.TemporaryDirectory(dir=paths.CACHE))
        clip = Path(folder) / "clip.wav"
        try:
            files = {k: stack.enter_context(wave.open(str(f), "rb")) for k, f in tracks.items()}
        except (EOFError, wave.Error) as e:
            raise ValueError("Choose a 16-bit PCM WAV recording.") from e
        duration = max(f.getnframes() / f.getframerate() for f in files.values())
        if duration > 2 * 3600 + 5:
            raise ValueError("Choose a recording up to two hours long.")
        for at in range(0, int(duration) + 1, WINDOW):
            for label, f in files.items():
                check(stop)
                raw = read_pcm(f, WINDOW)
                if not raw or len(raw) < RATE * 0.3 or level(raw) < 0.001:
                    continue
                if meeting:
                    progress(f"Transcribing {stamp(at)} of {stamp(duration)}")
                with wave.open(str(clip), "wb") as out:
                    out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                    out.writeframes(raw)
                text = transcribe(clip, stop, cpu=cpu, quick=quick)
                if text:
                    lines.append(f"[{stamp(at)} · {label}] {text}" if meeting else text)
    if not lines:
        raise ValueError("No speech recognized. Try speaking a little closer to the microphone.")
    return ("\n\n" if meeting else " ").join(lines)
