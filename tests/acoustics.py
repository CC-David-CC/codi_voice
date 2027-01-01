"""Generate controlled changes to the same seven-voice recording."""

import wave

import numpy as np
from piper_tts import PiperVoice, SynthesisConfig

from codi_voice import audio
from tests import model_metrics as score
from tests.long_meeting import LINES

SR = 16000
CONDITIONS = ("clean", "far", "overlap", "noise10", "low", "reverb", "phone", "gaps", "clipped", "noise0")


def voices(model, base):
    voice = PiperVoice.load(model)
    for j, group in enumerate(LINES):
        for i, line in enumerate(group):
            with wave.open(str(base / f"voice-{j}-{i}.wav"), "wb") as w:
                voice.synthesize_wav(line, w, SynthesisConfig(speaker_id=i))


def build(condition, base):
    rng = np.random.default_rng(83)
    blocks = []
    words = []
    now = 6400
    for j in range(3):
        for si in list(range(7)) if j == 0 else np.roll(np.arange(7), j):
            i = int(si)
            source = base / f"voice-{j}-{i}.wav"
            with wave.open(str(source)) as recording:
                seg = np.frombuffer(audio.read_pcm(recording, 30), dtype="<i2").astype(np.float32)
            if condition == "overlap" and len(blocks) % 2:
                now -= round(SR * 2.35)
            if condition == "reverb" or condition == "far":
                orig = seg.copy()
                for delay, amp in [
                    (0.024, 0.58),
                    (0.061, 0.39),
                    (0.112, 0.33),
                    (0.158, 0.23),
                    (0.221, 0.17),
                    (0.340, 0.13),
                    (0.502, 0.10),
                    (0.670, 0.06),
                ]:
                    t = int(SR * (delay + 0.001 * i))
                    seg[t:] += amp * orig[:-t]
                seg *= 0.5
            if condition == "far":
                seg *= 10.0 ** (-i * 4 / 20)
            tokens = score.tokens(LINES[j][i])
            points = np.linspace(now / SR, (now + len(seg)) / SR, num=len(tokens) + 1)
            words.extend((a, b, i, w) for a, b, w in zip(points[:-1], points[1:], tokens, strict=True))
            blocks.append((now, seg))
            now += len(seg) + int(SR * (rng.random() * 0.48 + 0.35))
    ref = sorted(words, key=lambda x: x[0])
    pcm = np.zeros(now, dtype=float)
    for t, raw in blocks:
        pcm[t : t + len(raw)] += raw
    rms = np.sqrt((pcm**2).mean())
    if condition == "low":
        pcm *= 0.02
    if condition == "far":
        pcm += rng.normal(0, 100, now)
    if condition in ("noise10", "noise0"):
        pcm += rng.normal(0, rms / (10 ** (int(condition[5:]) / 20)), now)
    if condition == "clipped":
        pcm = np.clip(pcm * 17, -32767, 32767)
    if condition == "phone":
        # 300 to 3400 Hz, 8 kHz, 8 bit linear PCM.
        ft = np.fft.rfft(pcm)
        freqs = np.fft.rfftfreq(now, 1 / SR)
        ft[(freqs < 300) | (freqs > 3400)] = 0
        mono = np.round(np.fft.irfft(ft, n=now)[::2] / 256) * 256
        pcm = np.interp(np.arange(now), np.arange(0, now, 2), mono)
    if condition == "gaps":
        for t in range(0, now, SR * 2):
            pcm[t : t + round(0.23 * SR)] = 0
    f = base / (condition + ".wav")
    with wave.open(str(f), "wb") as out:
        out.setparams((1, 2, SR, 0, "NONE", "pcm"))
        out.writeframes(np.clip(pcm, -32767, 32767).astype("<i2").tobytes())
    print(
        "Input",
        condition,
        len(ref),
        round(len(pcm) / SR, 2),
        round(np.mean(abs(pcm) >= 32767) * 100, 2),
        flush=True,
    )
    return f, ref
