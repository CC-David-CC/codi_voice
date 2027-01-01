"""Check a WAV's actual extent and PCM format before importing or decoding it."""

from __future__ import annotations

import os
import stat
import struct
import wave
from contextlib import contextmanager

MEETING_LIMIT = 4 * 3600
MAX_DURATION = MEETING_LIMIT + 5  # Allow the last input buffer at automatic stop.
BAD_FILE = "The WAV is incomplete or inconsistent. Check the original recording."
BAD_FORMAT = "Choose a 16-bit PCM WAV with one or two channels at 8–192 kHz."
MAX_META = 64 * 1024**2
MAX_CHUNKS = 4096


def identity(stream):
    info = os.fstat(stream.fileno())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def inspect(stream, *, offset=0, length=None):
    """Inspect a standalone WAV or a bounded extent of an authenticated project."""
    start = identity(stream)
    size = start[2] if length is None else length
    if offset < 0 or size < 44 or offset + size > start[2]:
        raise ValueError(BAD_FILE)

    def block(n):
        data = stream.read(n)
        if len(data) != n:
            raise ValueError(BAD_FILE)
        return data

    stream.seek(offset)
    kind, declared, media = struct.unpack("<4sI4s", block(12))
    if kind != b"RIFF" or media != b"WAVE":
        raise ValueError(BAD_FORMAT)
    if declared + 8 != size:
        raise ValueError(BAD_FILE)
    params = None
    audio_bytes = 0
    chunks = 0
    while stream.tell() - offset < size:
        chunks += 1
        tag, length = struct.unpack("<4sI", block(8))
        next_at = stream.tell() - offset + length + (length & 1)
        if next_at > size or chunks > MAX_CHUNKS:
            raise ValueError(BAD_FILE)
        if tag == b"fmt ":
            if params or length < 16:
                raise ValueError(BAD_FILE)
            encoding, channels, rate, speed, frame, bits = struct.unpack("<HHIIHH", block(16))
            if (
                encoding not in (1, 0xFFFE)
                or bits != 16
                or channels not in (1, 2)
                or frame != channels * 2
                or not 8000 <= rate <= 192000
                or rate * frame != speed
            ):
                raise ValueError(BAD_FORMAT)
            params = channels, rate, frame
        elif tag == b"data":
            if not params or audio_bytes or not length or length % params[2]:
                raise ValueError(BAD_FILE)
            audio_bytes = length
        if next_at - audio_bytes > MAX_META:
            raise ValueError("The WAV has too much metadata. Export just the PCM recording.")
        stream.seek(offset + next_at)
    if not params or not audio_bytes:
        raise ValueError(BAD_FILE)
    channels, rate, frame = params
    if audio_bytes > frame * rate * MAX_DURATION:
        raise ValueError("Choose a recording up to four hours long.")
    stream.seek(offset)
    try:
        with wave.open(stream, "rb") as src:
            if (src.getnchannels(), src.getframerate(), src.getsampwidth(), src.getnframes()) != (
                channels,
                rate,
                2,
                audio_bytes // frame,
            ):
                raise ValueError(BAD_FORMAT)
    except (wave.Error, EOFError, struct.error, OverflowError) as exc:
        raise ValueError(BAD_FORMAT) from exc
    if identity(stream) != start:
        raise ValueError("The recording changed while it was being opened. Try again.")
    stream.seek(offset)
    return start


@contextmanager
def checked(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise ValueError("Choose an available WAV file, not a link.") from exc
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Choose a regular WAV file.")
        start = inspect(stream)
        yield stream, start
        if identity(stream) != start:
            raise ValueError("The recording changed while it was being read. Try again.")


@contextmanager
def decoded(path, *, expected=None):
    with checked(path) as (stream, opened):
        # Compare the descriptor we actually read. Resolving the path alone
        # cannot catch a file replaced between a tap and the worker starting.
        if expected is not None and list(opened[1:4]) != expected:
            raise ValueError("The original recording changed. Reopen the project and check its audio.")
        with wave.open(stream, "rb") as src:
            yield src
