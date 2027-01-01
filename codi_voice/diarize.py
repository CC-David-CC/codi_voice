"""Run the native speaker models in a disposable process for each audio source."""

from __future__ import annotations

import json
import math
import os
import resource
import subprocess
import sys
import time
import wave
from pathlib import Path

from . import paths
from .engine import check, native_env, terminate

NEMOTRON_LIMIT = 8


def _deadline(source, *, cluster=False):
    # Some backends have no progress callback. Allow slower CPU machines,
    # but don't block every other meeting forever after a driver hang.
    try:
        with wave.open(str(source), "rb") as f:
            duration = min(14405, f.getnframes() / f.getframerate())
    except EOFError, wave.Error, OSError, ZeroDivisionError:
        duration = 0
    return time.monotonic() + 60 + duration * (1.5 if cluster else 0.5)


def _nemotron(source, stop, device):
    """Carry the speaker cache through the file, including meetings longer than full attention supports."""
    try:
        deadline = _deadline(source)
        with Path(source).open("rb") as wav:
            proc = subprocess.Popen(
                [
                    paths.NEMO,
                    "diarize",
                    "/proc/self/fd/0",
                    "--model",
                    paths.NEMOTRON,
                    "--device",
                    device,
                    "--preset",
                    "v3-offline",
                    "--format",
                    "json",
                ],
                stdin=wav,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=native_env(paths.NEMO),
            )
            try:
                while True:
                    check(stop)
                    if time.monotonic() > deadline:
                        return None
                    try:
                        output = proc.communicate(timeout=0.25)[0]
                        break
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                terminate(proc)
        check(stop)
        if proc.returncode:
            return None
        turns = []
        for segment in json.loads(output)["segments"]:
            a, b, speaker = float(segment["start"]), float(segment["end"]), int(segment["speaker"])
            if not (0 <= a < b and math.isfinite(b) and 1 <= speaker <= NEMOTRON_LIMIT):
                return None
            turns.append((a, b, speaker - 1))
        return sorted(turns)
    except OSError, ValueError, KeyError, TypeError, OverflowError:
        return None


def detect(source, stop, progress, count=0, *, cpu=False, nemotron=True, status=None):
    """A failed or absent native model must never discard a recording's words."""
    check(stop)
    if nemotron and 0 <= count <= NEMOTRON_LIMIT and paths.NEMO.is_file() and paths.NEMOTRON.is_file():
        for device in ("cpu",) if cpu else ("vulkan", "cpu"):
            check(stop)
            if status:
                status("Nemotron · GPU" if device == "vulkan" else "Nemotron · CPU")
            turns = _nemotron(source, stop, device)
            if turns is None:
                continue
            # Nemotron estimates the count. Honor a user's explicit correction
            # with the clustering backend when the estimate disagrees.
            if turns and (not count or len({k for _, _, k in turns}) == count):
                return turns
            break
    check(stop)
    if status:
        status("WeSpeaker · CPU")
    return _cluster(source, stop, progress, count)


def _cluster(source, stop, progress, count):
    if not all(p.is_file() for p in (paths.SEGMENTATION, paths.EMBEDDING)):
        return []
    try:
        deadline = _deadline(source, cluster=True)
        with Path(source).open("rb") as wav:
            # The path and audio stay out of the process arguments. The worker
            # inherits an open seekable file and returns only times and numbers.
            command = (
                [sys.executable, "-I", "-B", "-S", str(paths.RELEASE / "bootstrap.py"), "--cluster-worker"]
                if paths.RELEASE
                else [sys.executable, "-s", "-m", "codi_voice.diarize"]
            )
            proc = subprocess.Popen(
                [*command, str(count)],
                cwd=Path(__file__).resolve().parents[1],
                stdin=wav,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=dict(os.environ, OMP_NUM_THREADS="3", OPENBLAS_NUM_THREADS="1"),
            )
            try:
                reported = None
                while True:
                    check(stop)
                    if time.monotonic() > deadline:
                        return []
                    try:
                        output = proc.communicate(timeout=0.3)[0]
                        break
                    except subprocess.TimeoutExpired as exc:
                        partial = (exc.output or b"").split(b"\n")
                        if len(partial) > 1 and partial[-2].isdigit() and partial[-2] != reported:
                            reported = partial[-2]
                            if progress:
                                progress(int(reported))
            finally:
                terminate(proc)
            check(stop)
        if proc.returncode == 0 and output:
            result = json.loads(output.splitlines()[-1])
            return sorted(
                (float(a), float(b), int(who))
                for a, b, who in result
                if 0 <= a < b and math.isfinite(b) and isinstance(who, int) and who >= 0
            )
    except OSError, ValueError, TypeError, OverflowError:
        pass
    return []


def process(file, count=0):
    # Imports stay out of the desktop and other speech modes. Running outside
    # GTK also lets Stop interrupt clustering, which has no progress callback.
    import numpy as np
    import sherpa_onnx as so

    from .audio import MAX_DURATION, MAX_SPEAKERS, RATE, WINDOW, read_pcm

    if not 0 <= count <= MAX_SPEAKERS:
        raise ValueError("Invalid number of speakers.")

    with wave.open(file, "rb") as wav:
        duration = wav.getnframes() / wav.getframerate()
        if not 0.25 <= duration <= MAX_DURATION:
            return []
        samples = np.empty(int(duration * RATE) + 2, dtype="float32")
        end = 0
        while block := read_pcm(wav, WINDOW):
            segment = np.frombuffer(block, dtype="<i2")
            samples[end : end + len(segment)] = segment
            end += len(segment)
    if end < RATE // 4 or not np.any(samples[:end]):
        return []
    samples = samples[:end]
    samples /= 32768
    # A single segmentation window can assign local voices without ever
    # clustering their embeddings. Supply neighboring windows for a short
    # clip and keep only the center pass. No padding reaches audio or ASR.
    offset = 0
    if end <= 10 * RATE:
        repeat = np.pad(samples, (0, RATE // 10))
        copies = max(1, (5 * RATE + len(repeat) - 1) // len(repeat))
        offset = copies * len(repeat) / RATE
        samples = np.tile(repeat, 2 * copies + 1)[: -(RATE // 10)]
    cfg = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(paths.SEGMENTATION), window_shift_ratio=0.25 if duration >= 45 else 0.1
            ),
            num_threads=3,
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(paths.EMBEDDING), num_threads=3),
        clustering=so.FastClusteringConfig(num_clusters=count or -1, threshold=0.65),
        min_duration_on=0.25,
        min_duration_off=0.25,
    )
    if not cfg.validate():
        return []
    model = so.OfflineSpeakerDiarization(cfg)
    reported = -1

    def update(done, total):
        nonlocal reported
        percent = min(100, int(100 * done / max(total, 1)))
        if percent > reported:
            print(percent, flush=True)
            reported = percent
        return 0

    turns = model.process(samples, callback=update).sort_by_start_time()
    intervals = []
    for t in turns:
        start = max(0.0, t.start - offset)
        finish = min(end / RATE, t.end - offset)
        if finish - start >= 0.10:
            intervals.append((start, finish, t.speaker))
    return intervals


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    print(json.dumps(process(sys.stdin.buffer, int(sys.argv[1]))))
