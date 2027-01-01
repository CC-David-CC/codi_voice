"""Synthetic interruption timing and false triggers without a sound server."""

import argparse
import tempfile
import threading
import wave
from pathlib import Path

import numpy as np

from codi_voice import audio, paths
from codi_voice import speech_gate as gate


def evaluate(root, seed, count, volume):
    def load(n, m):
        with wave.open(str(root / f"voice-{n}-{m}.wav"), "rb") as wav:
            return np.frombuffer(audio.read_pcm(wav, 10), dtype="<i2").astype("float32") / 32768

    def pack(signal):
        return np.clip(signal * 32768, -32768, 32767).astype("<i2").tobytes()

    rng = np.random.default_rng(seed)
    results = {}
    for i in range(count):
        ref = np.hstack([load(i % 3, i % 7), load((i + 1) % 3, (2 * i + 3) % 7)])
        user = load((i + 2) % 3, (i + 4) % 7)
        delay = int(rng.uniform(0.04, 1.4) * 16000)
        onset = int(rng.uniform(0.8, 2) * 16000) + delay
        L = max(len(ref) + delay, len(user) + onset) + 25600
        noise = rng.normal(0, rng.uniform(0.0001, 0.004), L).astype("float32")

        def pad(signal, start=delay, size=L):
            return np.pad(signal, (start, max(0, size - start - len(signal))))[:size]

        a = pad(ref)
        ir = rng.normal(0, 1, 2100) * np.exp(-np.arange(2100) / rng.uniform(210, 1000))
        h = np.convolve(a, ir / np.linalg.norm(ir))[:L]
        drift = np.interp(np.arange(L) * rng.uniform(0.9996, 1.0004), np.arange(L), a)
        for name, sig in [
            ("direct", a),
            ("drift", drift),
            ("room", (a + 0.4 * h)),
            ("heavy", (a + h)),
            ("none", np.zeros(L)),
        ]:
            for scale in [0, volume]:
                signal = pack(0.22 * sig + noise + pad(user, onset) * scale)
                event = threading.Event()
                turn = gate.Turn(interrupt=event)
                turn.echo.add(pack(ref))
                fired = 0
                for n in range(0, len(signal), 1406):
                    if n // 2 >= len(ref) + delay and turn.opened is None:
                        turn.reply_over()
                    done = turn.feed(signal[n : n + 1406])
                    if event.is_set() and not fired:
                        fired = turn.elapsed
                    if done or fired:
                        break
                status = (
                    "false"
                    if fired and (not scale or fired < onset / 16000)
                    else "miss"
                    if scale and not fired
                    else "heard"
                    if scale
                    else "clear"
                )
                row = results.setdefault(name, {"false": 0, "miss": 0, "heard": 0, "clear": 0, "time": []})
                row[status] += 1
                if status == "heard":
                    row["time"].append(fired - onset / 16000)
    for k, row in results.items():
        times = row.pop("time")
        print(k, row, "median(s)", round(np.median(times), 3) if times else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clips", type=Path)
    parser.add_argument("--count", type=int, default=14)
    parser.add_argument("--volume", type=float, default=0.45)
    parser.add_argument("--seed", type=int, default=49)
    parser.add_argument("--voice", type=Path, default=paths.MULTIVOICE)
    parser.add_argument("--detector", type=Path, default=paths.VAD)
    args = parser.parse_args()
    paths.VAD = args.detector
    if not 0 < args.volume <= 3 or not 1 <= args.count <= 1000:
        parser.error("Choose a positive volume up to 3 and one to 1000 trials.")
    with tempfile.TemporaryDirectory() as scratch:
        if not args.clips:
            from tests.acoustics import voices

            voices(args.voice, Path(scratch))
        evaluate(args.clips or Path(scratch), args.seed, args.count, args.volume)
