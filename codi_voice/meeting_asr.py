"""Optional English Parakeet transcription. All inference stays on the local machine."""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import time
from functools import lru_cache

from . import engine, paths, speakers

CHOICES = {
    "auto": "Automatic",
    "parakeet": "Parakeet TDT v2",
    "cohere": "Cohere Transcribe 2 · English",
    "small": "Whisper Small",
    "base": "Whisper Base",
}
# Limit attention memory and the amount of work lost to a crash.
WINDOW = 72


@lru_cache(maxsize=20)
def _verified(path, signature, expected):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def available():
    """Check a new file once per process. A user can replace a model while Codi runs."""
    try:
        path = paths.PARAKEET
        if (
            not paths.NEMO.is_file()
            or not os.access(paths.NEMO, os.X_OK)
            or path.is_symlink()
            or not path.is_file()
        ):
            return False
        meta = path.stat()
        signature = (meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns)
        return _verified(path, signature, paths.PARAKEET_DIGEST)
    except OSError:
        return False


def decode(data, seconds):
    """Keep only consistent, ordered word times. Never discard punctuation silently."""
    if not isinstance(data, dict) or not isinstance(data.get("words"), list):
        raise ValueError("Missing word times.")
    words = []
    prev = 0.0
    for entry in data["words"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("word"), str):
            raise ValueError("Invalid word.")
        a, b = float(entry["start"]), float(entry["end"])
        token = " ".join(entry["word"].split())
        if (
            not token
            or "\0" in token
            or not math.isfinite(b)
            or not prev <= a <= b <= seconds + 0.8
            or a > seconds
        ):
            raise ValueError("Inconsistent ASR timing.")
        words.append((a, min(b, seconds), token))
        prev = a
    if not isinstance(data.get("text"), str) or " ".join(w[2] for w in words) != " ".join(
        data["text"].split()
    ):
        raise ValueError("Unaligned speech.")
    return words


def attempt(path, seconds, stop, device):
    """One bounded native call. Only an open audio descriptor reaches the child."""
    engine.check(stop)
    with path.open("rb") as wav:
        proc = subprocess.Popen(
            [
                paths.NEMO,
                "transcribe",
                "/proc/self/fd/0",
                "--model",
                paths.PARAKEET,
                "--device",
                device,
                "--format",
                "json",
                "--word-times",
            ],
            stdin=wav,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=engine.native_env(paths.NEMO),
        )
        deadline = time.monotonic() + max(40, seconds * 2 + 12)
        try:
            while True:
                engine.check(stop)
                if time.monotonic() >= deadline:
                    raise TimeoutError("Speech recognition stalled.")
                try:
                    output = proc.communicate(timeout=0.22)[0]
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            engine.terminate(proc)
    engine.check(stop)
    if proc.returncode or len(output) > 8 * 1024**2:
        raise RuntimeError("Recognition stopped.")
    return decode(json.loads(output), seconds)


def recognize(path, seconds, stop, cpu):
    for device in ("cpu",) if cpu else ("vulkan", "cpu"):
        try:
            words = attempt(path, seconds, stop, device)
            return {"device": device, "words": words}
        except OSError, TypeError, KeyError, ValueError, RuntimeError, OverflowError, AttributeError:
            engine.check(stop)
    return None


def missing(words, spans, start, seconds, source):
    """Mark likely speech without a single overlapping word. The editable line
    stays empty so it can never supply a quote to meeting notes by itself.
    """
    last = -10.0
    for a, b, _ in spans:
        a, b = max(a, start), min(b, start + seconds)
        if b - a < 1.2 or a < last + 1.0:
            continue
        if not any(start + hi >= a - 0.2 and start + lo <= b + 0.2 for lo, hi, _ in words):
            yield speakers.Line(a, source, speakers.GAP, "")
            last = b


def lines(words, spans, offset, source, *, labeled):
    """Separate adjacent voices and questions. Never assign concurrent speech to one person."""
    words_in_line = []
    identity = None
    start = last = 0.0
    for a, b, token in words:
        a += offset
        b += offset
        who = None
        if labeled:
            who = speakers._at_word((a + b) / 2, spans) if spans else speakers.UNLABELED
        if words_in_line and (
            who != identity
            or a - last > 0.95
            or a - start >= 15
            or words_in_line[-1].endswith((".", "?", "!"))
        ):
            yield speakers.Line(start, source, identity, " ".join(words_in_line))
            words_in_line = []
        if not words_in_line:
            start, identity = a, who
        words_in_line.append(token)
        last = b
    if words_in_line:
        yield speakers.Line(start, source, identity, " ".join(words_in_line))


def report(lines, engines, expected, *, counted_source=None):
    engines = " + ".join(sorted(engines)) or "Speech"
    labels = {(line.source, line.who) for line in lines if isinstance(line.who, int)}
    gaps = sum(1 for line in lines if line.who == speakers.GAP)
    uncertain = sum(1 for line in lines if isinstance(line.who, str)) - gaps
    parts = [engines]
    if gaps:
        parts.append(f"{gaps} possible speech gap" + ("s" if gaps != 1 else "") + " · Find → Unclear")
    if labels:
        parts.append("1 speaker label" if len(labels) == 1 else f"{len(labels)} speaker labels")
    selected = sum(counted_source is None or src == counted_source for src, _ in labels)
    if expected and selected < expected:
        parts.append("Fewer voices than expected. Check the recording.")
    elif not expected and len(labels) == 1:
        parts.append("If more people spoke, select a count and transcribe again.")
    if uncertain:
        parts.append(f"Check {uncertain} unclear or overlapping passage" + ("s" if uncertain != 1 else ""))
    return " · ".join(parts)
