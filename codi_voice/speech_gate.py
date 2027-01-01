"""Adaptive end-of-turn detection. Only active during a foreground hands-free turn."""

from __future__ import annotations

import hashlib
import math
import threading
from collections import deque

from . import paths, policy

RATE = 16000
FRAME = 512
STEP = FRAME / RATE


class Detector:
    """A fresh recurrent state per turn. Session initialization is cached on CPU."""

    _lock = threading.Lock()
    _cached = None

    @classmethod
    def load(cls):
        path = paths.VAD
        if not path.is_file() or path.is_symlink():
            raise RuntimeError("Local speech detection is unavailable.")
        stat = path.stat()
        key = (path, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        with cls._lock:
            if cls._cached is None or cls._cached[0] != key:
                if stat.st_size > 4 * 1024 * 1024:
                    raise RuntimeError("Invalid speech detector.")
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != paths.VAD_DIGEST:
                    raise RuntimeError("Check the speech detector installation.")
                import onnxruntime as rt

                settings = rt.SessionOptions()
                settings.intra_op_num_threads = 1
                settings.inter_op_num_threads = 1
                settings.log_severity_level = 3
                cls._cached = (
                    key,
                    rt.InferenceSession(data, settings, providers=["CPUExecutionProvider"]),
                )
            return cls._cached[1]

    def __init__(self):
        import numpy as np

        self.session = self.load()
        self.state = np.zeros((2, 1, 128), dtype="float32")
        self.chunk = np.zeros((1, FRAME + 64), dtype="float32")
        self.rate = np.asarray(RATE, dtype="int64")

    def probability(self, frame):
        self.chunk[0, 64:] = frame
        scores, state = self.session.run(None, {"input": self.chunk, "state": self.state, "sr": self.rate})
        score = float(scores[0, 0])
        if not 0 <= score <= 1:
            raise RuntimeError("Invalid speech score.")
        self.state = state
        self.chunk[0, :64] = frame[-64:]
        return score


class VoiceGate:
    """Track ambient level, require sustained voice and wait longer after short phrases."""

    def __init__(self):
        self.heard = self.voiced = self.run = 0.0
        self.floor = 0.0025
        self.threshold = 0.006
        self.samples = deque(maxlen=100)
        self.started = False
        self.started_at = None
        self.gap = 1.3

    def done(self, elapsed, rms, seconds, probability=None, *, cutoff=0.57, uncertain=False):
        if not math.isfinite(rms):
            rms = 0
        signal = (
            rms >= self.threshold
            if probability is None
            else probability >= (0.35 if self.started else cutoff) and rms >= 0.00035
        )
        if signal:
            self.heard = elapsed
            self.run += seconds
            if self.run >= (0.256 if uncertain else 0.16) and not self.started:
                self.started = True
                self.started_at = max(0, elapsed - self.run)
                self.voiced = self.run
            elif self.started:
                self.voiced += seconds
        else:
            if elapsed - self.heard > 0.095:
                self.run = 0.0
            self.samples.append(rms)
            ordered = sorted(self.samples)
            self.floor = max(0.00015, ordered[len(ordered) // 3])
            self.threshold = min(0.12, max(0.0018, self.floor * 2.6))
        self.gap = 1.28 if self.voiced < 0.75 else 0.94 if self.voiced < 3 else 0.83
        return (self.started and elapsed - self.heard > self.gap) or (
            self.started and elapsed - self.started_at > 50
        )


class Reference:
    """Align Codi's own speech with the mic by comparing recent spectral energy.

    Each generated phrase can start with different device latency. Search in
    8 ms steps and estimate the direct path more precisely from the waveform.
    """

    hop = FRAME // 4
    delays = 250
    ahead = 40

    def __init__(self, pcm):
        import numpy as np

        samples = np.frombuffer(pcm, "<i2").astype("float32") / 32768
        if not len(samples) or len(samples) > 120 * RATE:
            raise RuntimeError("Unexpected synthesized audio length.")
        self.padding = self.delays * self.hop
        self.pcm = np.pad(samples, (self.padding, (self.ahead + self.delays + 20) * self.hop))
        self.window = np.hanning(FRAME).astype("float32")
        frames = np.lib.stride_tricks.sliding_window_view(self.pcm, FRAME)[:: self.hop]
        self.features = np.vstack([self.bands(frames[i : i + 256]) for i in range(0, len(frames), 256)])
        self.cross = self.x2 = self.y2 = 0
        self.matches = deque(maxlen=32)
        self.start = 0
        self.direct = deque(maxlen=48)
        self.uncertain = False

    def bands(self, frames):
        import numpy as np

        power = abs(np.fft.rfft(frames * self.window)[..., :192]) ** 2
        return np.sqrt(
            np.add.reduceat(
                power, [0, 4, 7, 10, 13, 16, 20, 24, 28, 34, 40, 48, 56, 64, 80, 96, 112, 128, 160], axis=-1
            )
        )

    def filter(self, raw, position):
        import numpy as np

        offset = position - self.start
        if offset < 0:
            return None
        index = offset // self.hop
        bands = self.features[index : index + self.delays + self.ahead]
        if len(bands) < self.delays + self.ahead:
            return None
        mic = self.bands(raw)
        self.cross = 0.82 * self.cross + bands @ mic
        self.x2 = 0.82 * self.x2 + np.sum(bands * bands, axis=1)
        self.y2 = 0.82 * self.y2 + float(mic @ mic)
        score = self.cross / np.sqrt(self.x2 * self.y2 + 1e-8)
        match = int(score.argmax())
        gain = (self.y2 / (self.x2[match] + 1e-8)) ** 0.5
        if score[match] > 0.78 and 0.003 < gain < 4 and self.y2 > 1:
            self.matches.append((match, gain, score[match]))
        if len(self.matches) < 3:
            return None
        times, gains, quality = np.asarray(self.matches).T
        slot = int(np.median(times))
        scale = np.median(gains)
        if np.sum(abs(times - slot) < 4) < 3:
            return None
        pos = offset + slot * self.hop
        if not 4 * FRAME <= pos <= len(self.pcm) - FRAME * 2:
            return None
        # Project onto the strongest direct path in a small timing window.
        energy = float(raw @ raw)
        section = self.pcm[pos - FRAME : pos + FRAME * 2]
        power = np.cumsum(np.pad(section**2, (1, 0)), dtype="float64")
        norm = power[FRAME:] - power[:-FRAME]
        corr = np.correlate(section, raw)
        scores = corr * corr / (norm * energy + 1e-9)
        delay = int(scores.argmax())
        if scores[delay] > 0.1 and abs(corr[delay]) < 2 * scale * norm[delay]:
            raw = raw - section[delay : delay + FRAME] * (corr[delay] / norm[delay])
        strength = np.median(quality)
        if energy > 0.001 and scores[delay] > 0.25:
            self.direct.append(float(scores[delay]))
        clear = (
            strength > 0.985 and len(times) > 12 and len(self.direct) >= 8 and np.median(self.direct) > 0.94
        )
        self.uncertain = len(times) < 10 or strength < 0.92
        if scores[delay] > 0.98 or (
            score[slot] > strength - (0.02 if clear else 0.085) and gain < (1.14 if clear else 1.27) * scale
        ):
            return np.zeros_like(raw)
        # Frequency mask for echoes with diffuse reflections.
        context = self.pcm[pos - 4 * FRAME : pos + FRAME].reshape(5, FRAME)
        spectrum = np.fft.rfft(raw)
        previous = abs(np.fft.rfft(context))
        ref = np.max(previous * np.array([[0.2], [0.36], [0.52], [0.8], [1.0]]), axis=0)
        ref = np.convolve(ref, [0.15, 0.7, 0.15], "same")
        suppression = 0.15 if clear else 0.9 if strength < 0.94 else 0.65
        attenuation = np.clip(1 - (suppression * scale * ref / (abs(spectrum) + 0.0005)) ** 2, 0, 1)
        masked = np.fft.irfft(spectrum * attenuation).astype("float32")
        if float(masked @ masked) < 0.025 * energy:
            return np.zeros_like(raw)
        return masked


class Echo:
    def __init__(self):
        self.position = 0
        self.lock = threading.Lock()
        self.references = deque(maxlen=3)
        self.matches = 0
        self.uncertain = False

    def add(self, pcm):
        reference = Reference(pcm)
        with self.lock:
            reference.start = self.position
            self.references.append(reference)

    def clean(self, raw):
        with self.lock:
            position = self.position
            self.position += FRAME
            references = list(self.references)
        for reference in reversed(references):
            cleaned = reference.filter(raw, position)
            if cleaned is not None:
                self.matches += 1
                self.uncertain = reference.uncertain
                return cleaned
        self.uncertain = False
        return raw


class Quiet(ValueError):
    """No follow-up was heard."""


class Turn:
    """Frame variable-sized PCM reads. Preserve the original WAV in capture()."""

    def __init__(self, *, interrupt=None, notify=None):
        policy.require("hands_free")
        if interrupt is not None:
            policy.require("voice_interrupt")
        self.gate = VoiceGate()
        try:
            self.detector = Detector()
        except Exception as exc:
            if interrupt is not None:
                raise RuntimeError(
                    "Voice interruption needs the speech pack. Use hands-free turns alone."
                ) from exc
            if notify:
                notify("Using sound levels. Install the speech pack for noisy rooms.")
            self.detector = None
        self.echo = Echo() if interrupt is not None else None
        self.interrupt = interrupt
        self.pending = bytearray()
        self.cleaned = bytearray()
        self.elapsed = 0
        self.ready = threading.Event()
        self.opened = 0 if interrupt is None else None

    def reply_over(self):
        self.opened = self.elapsed

    def feed(self, data, preview=None):
        import numpy as np

        self.pending.extend(data)
        while len(self.pending) >= FRAME * 2:
            block = self.pending[: FRAME * 2]
            del self.pending[: FRAME * 2]
            self.elapsed += STEP
            frame = np.frombuffer(block, "<i2").astype("float32") / 32768
            if self.echo:
                frame = self.echo.clean(frame)
                block = np.clip(frame * 32768, -32768, 32767).astype("<i2").tobytes()
                self.cleaned.extend(block)
                if not self.gate.started and len(self.cleaned) > 2 * RATE:
                    del self.cleaned[: -2 * RATE]
            if self.detector:
                try:
                    score = self.detector.probability(frame)
                except Exception as exc:
                    raise RuntimeError(
                        "Speech detection failed. Turn off hands-free and try again."
                    ) from exc
            else:
                score = None
            was = self.gate.started
            during = self.opened is None
            done = self.gate.done(
                self.elapsed,
                float(np.sqrt((frame @ frame) / FRAME)),
                STEP,
                score,
                uncertain=during and self.echo.uncertain,
                cutoff=0.82 if during else 0.57,
            )
            self.ready.set()
            if self.gate.started and not was and during:
                self.interrupt.set()
            if preview is not None and (self.echo is None or self.gate.started):
                preview.feed(bytes(self.cleaned) if self.echo and not was else block)
            if done:
                return True
            if not self.gate.started and not during and self.elapsed - self.opened > 14:
                raise Quiet("No voice detected. Listening stopped.")
        return False
