"""Join local speech timing to anonymous, per-source speaker turns."""

from __future__ import annotations

import re
from dataclasses import dataclass

UNLABELED = "Unlabeled"
OVERLAP = "Overlap"
MIXED = "Multiple speakers"
GAP = "Check audio"


@dataclass(frozen=True)
class Line:
    at: float
    source: str
    who: int | str | None
    text: str


def stamp(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def _words(segment, offset):
    """Only use estimates which preserve all the recognized text, including punctuation."""
    words = []
    last = -1
    for token in segment.get("tokens", []):
        text = token.get("text", "")
        if not text or text.startswith("[_"):
            continue
        times = token.get("offsets", {})
        start, end = times.get("from", -1), times.get("to", -1)
        if start < last or end < start or start < 0:
            return []
        last = start
        if words and not text[0].isspace():
            a, _, t = words[-1]
            words[-1] = a, offset + end / 1000, t + text
        elif text.strip():
            words.append((offset + start / 1000, offset + end / 1000, text.strip()))
    original = " ".join(segment["text"].split())
    if " ".join(w[2] for w in words) != original:
        return []
    return words


def _at_word(midpoint, spans):
    active = {who for a, b, who in spans if a <= midpoint < b}
    if len(active) > 1:
        return OVERLAP
    if active:
        return active.pop()
    # Whisper can round a word slightly into an adjacent pause.
    gap, who = min((min(abs(midpoint - a), abs(midpoint - b)), k) for a, b, k in spans)
    return who if gap <= 0.35 else UNLABELED


def align(segments, turns, offset, source):
    """Match a phrase as a whole unless substantial speech crosses a boundary."""
    for seg in segments:
        text = " ".join(seg["text"].split())
        if not text:
            continue
        times = seg.get("offsets", {})
        a = offset + max(0, times.get("from", 0)) / 1000
        b = offset + max(0, times.get("to", 0)) / 1000
        spans = [(s, e, k) for s, e, k in turns if s < b and e > a]
        duration = b - a
        if duration <= 0 or not spans:
            yield Line(a, source, UNLABELED, text)
            continue
        # A few frames at an adjacent boundary should not split a sentence.
        coverage = {}
        for start, end, speaker in spans:
            coverage[speaker] = coverage.get(speaker, 0.0) + min(end, b) - max(start, a)
        ids = {k for k, n in coverage.items() if n >= min(0.36, duration * 0.18)}
        if len(ids) <= 1:
            who = ids.pop() if ids else UNLABELED
            first = min((s for s, _, k in spans if k == who), default=a)
            yield Line(max(a, first), source, who, text)
            continue
        words = _words(seg, offset)
        if len(words) < 2 or words[-1][1] - words[0][0] < duration * 0.45:
            together = sum(coverage.values()) > duration * 1.2
            yield Line(a, source, OVERLAP if together else MIXED, text)
            continue
        group = []
        who = None
        first = a
        for start, end, word in words:
            identity = _at_word((start + end) / 2, spans)
            if identity != who:
                if group:
                    yield Line(first, source, who, " ".join(group))
                group = []
                who, first = identity, start
            group.append(word)
        yield Line(first, source, who, " ".join(group))


def render(lines, first=1):
    """Number clusters in chronological order, never sharing identity across tracks."""
    numbers = {}
    output = []
    for line in sorted(lines, key=lambda item: item.at):
        who = line.who
        if isinstance(who, int):
            number = numbers.setdefault((line.source, who), first + len(numbers))
            who = f"Speaker {number}"
        parts = (stamp(line.at), who, line.source)
        header = " · ".join(v for v in parts if v)
        output.append(f"[{header}] {line.text}".rstrip())
    return "\n\n".join(output)


# Only touch the label in generated, line-initial headers. Keep the numeric ID
# visible so two people with the same name can be corrected independently.
HEADER = re.compile(
    r"^\[(?P<time>[0-9]{2,3}:[0-5][0-9](?::[0-5][0-9])?) · "
    r"(?P<label>(?:(?P<name>[^\[\]·\r\n]{1,48}) \()?Speaker (?P<number>[1-9][0-9]{0,7})(?(name)\))"
    r"|Overlap|Unlabeled|Multiple speakers|Check audio)"
    r" · (?P<source>Microphone|Computer|Recording)\]",
    re.MULTILINE,
)

# A source may also have timestamps when speaker labeling was disabled.
TIMED = re.compile(
    r"^\[(?P<time>[0-9]{2,3}:[0-5][0-9](?::[0-5][0-9])?) · "
    r"(?:[^\]\r\n]{1,90} · )?(?P<source>Microphone|Computer|Recording)\]",
    re.MULTILINE,
)


def seconds(when):
    offset = 0
    for part in when.split(":"):
        offset = offset * 60 + int(part)
    return offset


@dataclass(frozen=True)
class Person:
    name: str
    source: str
    time: str
    example: str


def people(transcript):
    group = {}
    for m in HEADER.finditer(transcript):
        if not m["number"]:
            continue
        number = int(m["number"])
        if number not in group:
            excerpt = transcript[m.end() : m.end() + 86].partition("\n")[0].strip()
            group[number] = Person(m["name"] or "", m["source"], m["time"], excerpt)
    return group


def next_number(transcript):
    return max(people(transcript), default=0) + 1


def rename(transcript, names, *, change=None):
    """Apply names consistently and optionally correct the speaker at one exact character offset."""
    clean = {}
    for number, value in names.items():
        name = value.strip()
        if len(name) > 48 or any(c in "[]·" or not c.isprintable() for c in name):
            raise ValueError("Enter a name up to 48 characters without brackets, line breaks or ·")
        clean[number] = name

    def replace(m):
        number = int(m["number"] or 0)
        if change is not None and m.start() == change[0]:
            number = change[1]
            if not 0 <= number <= 99999999:
                raise ValueError("Select a speaker.")
        elif number not in clean:
            return m[0]
        name = clean.get(number, "")
        label = f"Speaker {number}" if number else UNLABELED
        if name:
            label = f"{name} ({label})"
        return f"[{m['time']} · {label} · {m['source']}]"

    return HEADER.sub(replace, transcript)
