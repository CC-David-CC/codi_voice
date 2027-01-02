"""The project backup carries only typed records and unmodified WAV bytes.

All file names and all local database identifiers are assigned on this machine.
An imported record never supplies an absolute or relative filesystem path.
"""

from __future__ import annotations

import json
import re
import struct
import wave
from dataclasses import dataclass

from . import archive, audio, bookmark_names, config, evidence, speakers, wave_io
from .engine import check

SOURCES = (audio.MIC, audio.PLAYBACK, "Recording")
MAX_INDEX = 4 * 1024**2
MAX_REVISION = 32 * 1024**2
MAX_TEXT = 8 * 1024**2
MAX_HISTORY = 1024**3
MAX_COUNT = 4096
MAX_TAKES = 256
MAX_ITEMS = 50000
BAD = "This project is incomplete or uses an unsupported format. No meeting was added."


class Invalid(ValueError):
    def __init__(self):
        super().__init__(BAD)


def ensure(valid):
    if not valid:
        raise Invalid()


def exact(data, *names):
    ensure(isinstance(data, dict) and data.keys() == set(names))


def number(value, low, high):
    return type(value) is int and low <= value <= high


def date(value):
    return type(value) in (int, float) and 0 < value < 253370000000


def string(value, limit):
    return (
        isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())
    )


def identifier(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value)


def items(array, limit):
    return isinstance(array, list) and len(array) <= limit


def manifest(data):
    exact(data, "title", "created", "revisions", "recordings")
    ensure(string(data["title"], 125) and date(data["created"]))
    ensure(number(data["revisions"], 0, MAX_COUNT) and items(data["recordings"], MAX_TAKES))
    ensure(data["revisions"] or data["recordings"])
    ids = set()
    for take in data["recordings"]:
        ensure(isinstance(take, dict))
        optional = ["labels"] if "labels" in take else []
        exact(take, "id", "created", "marks", "tracks", "sources", "stopped", "end", *optional)
        uid = take["id"]
        ensure(identifier(uid) and uid not in ids and date(take["created"]))
        ids.add(uid)
        ensure(items(take["sources"], 3) and all(src in SOURCES for src in take["sources"]))
        ensure(len(set(take["sources"])) == len(take["sources"]))
        ensure(
            isinstance(take["stopped"], dict)
            and all(
                key in SOURCES and reason in ("disconnected", "stalled")
                for key, reason in take["stopped"].items()
            )
        )
        ensure(take["end"] in ("", "storage", "limit", "sleep", "session"))
        tracks = take["tracks"]
        ensure(
            isinstance(tracks, dict)
            and tracks
            and all(label in SOURCES and number(size, 46, 2**32 + 7) for label, size in tracks.items())
        )
        ensure("Recording" not in tracks or len(tracks) == 1)
        ensure(
            items(take["marks"], 50000) and all(archive.valid_mark(mark, tracks) for mark in take["marks"])
        )
        ensure(len(json.dumps(take["marks"], separators=(",", ":"))) <= 1024**2)
        if "labels" in take:
            try:
                bookmark_names.payload(uid, take["labels"], take["marks"])
            except ValueError:
                raise Invalid() from None
    return data


def record(stream, limit):
    header = stream.read(4)
    ensure(len(header) == 4)
    length = struct.unpack(">I", header)[0]
    ensure(0 < length <= limit)
    raw = stream.read(length)
    ensure(len(raw) == length)
    try:
        return config.parse(raw.decode("utf-8"))
    except ValueError, RecursionError:
        raise Invalid() from None


def encode(data, limit):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > limit:
        raise ValueError(
            "Too much project history for this backup. Export the text and keep the recordings."
        )
    return struct.pack(">I", len(raw)) + raw


def validate_revision(rev, durations, known):
    """Validate evidence against the actual quoted lines, including their order."""
    exact(rev, "created", "reason", "document")
    ensure(date(rev["created"]) and string(rev["reason"], 125))
    doc = rev["document"]
    exact(doc, "text", "memo", "notes", "links", "evidence")
    for key in ("text", "memo", "notes"):
        field = doc[key]
        ensure(isinstance(field, str) and "\0" not in field and len(field) <= MAX_TEXT)
        try:
            field.encode("utf-8")
        except UnicodeError:
            raise Invalid() from None
    ensure(items(doc["links"], MAX_ITEMS) and items(doc["evidence"], MAX_ITEMS))
    ids, offsets = set(), set()
    for link in doc["links"]:
        exact(link, "id", "source", "time", "take", "offset")
        uid, offset = link["id"], link["offset"]
        ensure(identifier(uid) and uid not in ids)
        ensure(number(offset, 0, len(doc["text"]) - 1) and offset not in offsets)
        ids.add(uid)
        offsets.add(offset)
        source, when = link["source"], link["time"]
        ensure(source in SOURCES and identifier(link["take"]))
        span = (link["take"], source)
        ensure(
            span in durations
            and isinstance(when, str)
            and re.fullmatch(r"(?:[0-9]{2}:)?[0-5][0-9]:[0-5][0-9]", when)
        )
        seconds = speakers.seconds(when)
        ensure(speakers.stamp(seconds) == when and seconds <= durations[span])
        binding = (*span, when)
        ensure(known.setdefault(uid, binding) == binding and len(known) <= MAX_ITEMS * 4)
    if not doc["evidence"]:
        return
    for proof in doc["evidence"]:
        ensure(isinstance(proof, dict))
        if "span" in proof:
            exact(proof, "uid", "category", "start", "end", "offset", "span")
            span = proof["span"]
            ensure(
                items(span, 2)
                and len(span) == 2
                and number(span[0], 0, len(doc["text"]))
                and number(span[1], span[0] + 1, len(doc["text"]))
            )
        else:
            exact(proof, "uid", "category", "start", "end", "offset")
        ensure(number(proof["offset"], 0, len(doc["text"]) - 1))
        ensure(number(proof["start"], 0, len(doc["notes"])) and number(proof["end"], 1, len(doc["notes"])))
    ensure(evidence.verified(doc))


@dataclass(frozen=True)
class Index:
    manifest: dict
    audio_start: int
    revisions_start: int
    size: int

    @property
    def audio_size(self):
        return self.revisions_start - self.audio_start

    @property
    def tracks(self):
        return sum(len(item["tracks"]) for item in self.manifest["recordings"])

    def history(self, stream, stop):
        stream.seek(self.revisions_start)
        for _ in range(self.manifest["revisions"]):
            check(stop)
            yield record(stream, MAX_REVISION)
        ensure(stream.tell() == self.size and not stream.read(1))


def inspect(stream, stop):
    check(stop)
    size = stream.seek(0, 2)
    stream.seek(0)
    data = manifest(record(stream, MAX_INDEX))
    start = stream.tell()
    durations = {}
    for take in data["recordings"]:
        for label, n in take["tracks"].items():
            check(stop)
            offset = stream.tell()
            wave_io.inspect(stream, offset=offset, length=n)
            with wave.open(stream, "rb") as reader:
                durations[(take["id"], label)] = reader.getnframes() / reader.getframerate()
            stream.seek(offset + n)
        for mark in take["marks"]:
            if isinstance(mark, dict):
                for source, at in mark.items():
                    ensure(at <= durations[(take["id"], source)] + 0.001)
    index = Index(data, start, stream.tell(), size)
    ensure(0 <= size - index.revisions_start <= MAX_HISTORY)
    known = {}
    for rev in index.history(stream, stop):
        validate_revision(rev, durations, known)
    check(stop)
    return index
