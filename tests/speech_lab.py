"""Reproducible local comparisons on AMI or generated voice tests. Print metrics only.

Run as a module with a dedicated test environment. No microphone, cloud service
or desktop session is required. See docs/benchmarks.md for data and scope.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import wave
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from codi_voice import audio, cohere_asr, diarize, engine, meeting_asr, paths, speakers
from tests import acoustics
from tests import model_metrics as score

STREAM_DIGEST = "a5c435f294eea8f88ce68dd27b8c3bfea7f777cb2fbba04fcd30eaa555f429ae"
CHANNELS = ("Array1-01", "Mix-Headset")
MEETINGS = ("ES2004a", "TS3003a", "EN2002a")
ENGINES = ("small", "base", "parakeet", "asr320", "app", "cohere")
SOURCE = "Recording"


def files(args, work):
    if args.ami:
        for name in args.meetings:
            ref = score.reference(args.ami / "annotations.zip", name)
            for channel in CHANNELS:
                yield args.ami / (name + "." + channel + ".wav"), ref, channel
    else:
        if args.voice:
            acoustics.voices(args.voice, work)
        else:
            # Reuse already synthesized QA voices only. Keep new audio in scratch.
            for j in range(3):
                for i in range(7):
                    source = args.clips / f"voice-{j}-{i}.wav"
                    (work / source.name).symlink_to(source.resolve(strict=True))
        for condition in args.conditions:
            wav, ref = acoustics.build(condition, work)
            yield wav, ref, condition


def fixed(source, path, args, turns, method):
    """The baseline benchmark used 72 s native chunks and Whisper's pause-aware windows."""
    rows = []
    stop = threading.Event()

    def native(filename, seconds):
        if method == "parakeet":
            try:
                return meeting_asr.attempt(filename, seconds, stop, "cpu" if args.cpu else "vulkan")
            except ValueError:
                return []
        cmd = [
            paths.NEMO,
            "transcribe",
            "/proc/self/fd/0",
            "--model",
            args.streaming,
            "--device",
            "cpu" if args.cpu else "vulkan",
            "--format",
            "json",
            "--word-times",
            "--stream",
            "--language",
            "en-US",
            "--asr.streaming.rnnt_right_context",
            "3",
        ]
        with filename.open("rb") as handle:
            raw = subprocess.check_output(
                cmd, stdin=handle, stderr=subprocess.DEVNULL, env=engine.native_env(paths.NEMO), timeout=240
            )
        return [(r["start"], r["end"], r["word"]) for r in json.loads(raw)["words"]]

    with wave.open(str(source), "rb") as wav:
        fixed_chunks = method in ("parakeet", "asr320")
        for offset, _, pcm in audio._clips(
            SOURCE, wav, None if fixed_chunks else turns, stop, parakeet=fixed_chunks
        ):
            if audio.level(pcm) < 0.001:
                continue
            seconds = len(pcm) / (2 * audio.RATE)
            spans = [r for r in turns if r[1] > offset and r[0] < offset + seconds]
            with wave.open(str(path), "wb") as out:
                out.setparams((1, 2, audio.RATE, 0, "NONE", "pcm"))
                out.writeframes(pcm)
            if fixed_chunks:
                for a, b, text in native(path, seconds):
                    label = speakers._at_word(offset + (a + b) / 2, spans) if spans else speakers.UNLABELED
                    rows.append((a + offset, label, text))
            else:
                segments = engine.transcribe(path, stop, cpu=args.cpu, quick=method == "base", timed=True)
                rows.extend(
                    (line.at, line.who, line.text)
                    for line in speakers.align(segments, spans, offset, SOURCE)
                )
    return rows


def application(source, args, turns, method="app"):
    """Use the shipping transcription pipeline with the same measured speaker turns."""
    rows = []
    render = speakers.render

    def inspect(lines, first):
        rows.extend((line.at, line.who, line.text) for line in lines)
        return render(lines, first)

    reports = []
    with patch.object(diarize, "detect", return_value=turns), patch.object(speakers, "render", inspect):
        audio.recognize(
            {SOURCE: source},
            threading.Event(),
            lambda _: None,
            meeting=True,
            label_speakers=True,
            cpu=args.cpu,
            meeting_engine="cohere" if method == "cohere" else "auto",
            report=reports.append,
        )
    print("Engines", *reports, flush=True)
    if method == "cohere" and not all(
        s.startswith("Cohere Transcribe 2") and " + " not in s for s in reports
    ):
        raise RuntimeError(
            "The Cohere comparison encountered a fallback. Check installed files and runtime."
        )
    return rows


def run(args):
    os.umask(0o077)
    paths.prepare()
    totals = defaultdict(Counter)
    coverage = defaultdict(Counter)
    with tempfile.TemporaryDirectory(dir=paths.CACHE) as root, ExitStack() as stack:
        work = Path(root)
        if args.parakeet:
            stack.enter_context(patch.object(paths, "PARAKEET", args.parakeet))
        if "cohere" in args.engines and not cohere_asr.available():
            raise ValueError("Install the verified Cohere Q8 engine.")
        if "parakeet" in args.engines and not meeting_asr.available():
            raise ValueError("Select a verified Parakeet model.")
        if "asr320" in args.engines:
            if not args.streaming:
                raise ValueError("Select the Q8 streaming model.")
            with args.streaming.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != STREAM_DIGEST:
                    raise ValueError("Check the streaming model digest.")
        for f, ref, channel in files(args, work):
            expected = len({w[2] for w in ref})
            for detector in args.speakers:
                started = time.monotonic()
                if detector == "nemotron":
                    turns = diarize._nemotron(f, threading.Event(), "cpu" if args.cpu else "vulkan")
                else:
                    turns = diarize.detect(
                        f,
                        threading.Event(),
                        lambda _: None,
                        count=expected if detector == "known" else 0,
                        nemotron=False,
                    )
                if not turns:
                    raise RuntimeError("No speaker turns.")
                stats, mapping, overlap = score.align(ref, turns)
                coverage[channel, detector].update(stats)
                print(
                    f.name, detector, round(time.monotonic() - started, 2), score.summary(stats), flush=True
                )
                for method in args.engines:
                    started = time.monotonic()
                    rows = (
                        application(f, args, turns, method)
                        if method in ("app", "cohere")
                        else fixed(f, work / "test.wav", args, turns, method)
                    )
                    stats = score.words(ref, rows, mapping, overlap)
                    totals[channel, detector, method].update(stats)
                    print(
                        f.name,
                        detector,
                        method,
                        round(time.monotonic() - started, 2),
                        score.summary(stats),
                        flush=True,
                    )
    for key, stats in coverage.items():
        print(
            "Speaker coverage",
            *key,
            stats["samples"],
            round(stats["hit"] * 100 / stats["samples"], 2),
            flush=True,
        )
    for key, stats in totals.items():
        print("Totals", *key, score.summary(stats), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--ami", type=Path, help="folder with annotations.zip and 16 kHz AMI WAVs")
    task.add_argument("--voice", type=Path, help="LibriTTS high voice (synthetic exercise)")
    task.add_argument("--clips", type=Path, help="reuse pre-generated LibriTTS test clips")
    parser.add_argument("--meetings", nargs="+", default=MEETINGS)
    parser.add_argument(
        "--conditions", choices=acoustics.CONDITIONS, nargs="+", default=acoustics.CONDITIONS
    )
    parser.add_argument("--engines", choices=ENGINES, nargs="+", default=["small", "app"])
    parser.add_argument(
        "--speakers", choices=["nemotron", "known", "cluster"], nargs="+", default=["nemotron"]
    )
    parser.add_argument(
        "--parakeet", type=Path, help="explicit path to a verified Q8 model for this benchmark only"
    )
    parser.add_argument("--streaming", type=Path, help="path to Nemotron 3.5 streaming Q8 model")
    parser.add_argument("--cpu", action="store_true")
    run(parser.parse_args())
