"""Optional text labels. The independent recording clock never depends on a label."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from . import archive, config, policy

FILE = "bookmark-labels.json"
LIMIT = 1024**2
LENGTH = 100
TRACKS = ("Microphone", "Computer", "Recording")


@dataclass(frozen=True)
class Mark:
    take: str
    number: int
    positions: float | dict
    label: str = ""

    def when(self, source=None):
        if isinstance(self.positions, dict):
            return max(self.positions.values()) if source is None else self.positions.get(source)
        return self.positions


def valid(text):
    return isinstance(text, str) and 0 < len(text) <= LENGTH and text == text.strip() and text.isprintable()


def payload(take, names, marks):
    """Bind each caption to the original recording, index and exact track positions."""
    if not isinstance(take, str) or not re.fullmatch("[0-9a-f]{32}", take):
        raise ValueError("This recording has no stable identity.")
    data = {"take": take, "labels": {}}
    if not isinstance(names, dict):
        raise ValueError()
    for i, text in names.items():
        if not (
            isinstance(i, str)
            and re.fullmatch("[1-9][0-9]{0,4}", i)
            and int(i) <= len(marks)
            and archive.valid_mark(marks[int(i) - 1], TRACKS)
            and valid(text)
        ):
            raise ValueError("A bookmark name is incomplete or unavailable.")
        data["labels"][i] = [marks[int(i) - 1], text]
    if len((json.dumps(data, ensure_ascii=False) + "\n").encode()) > LIMIT:
        raise ValueError("There are too many bookmark names in this recording.")
    return data


def decode(raw, take, marks):
    if not isinstance(raw, dict) or not isinstance(raw.get("labels"), dict):
        raise ValueError()
    names = {}
    for key, pair in raw["labels"].items():
        if not isinstance(pair, list) or len(pair) != 2 or not archive.valid_mark(pair[0], TRACKS):
            raise ValueError()
        names[key] = pair[1]
    if raw != payload(take, names, marks):
        raise ValueError("The bookmarks have changed.")
    return names


def values(folder):
    if not archive.safe(folder):
        raise ValueError()
    try:
        positions = archive.read_metadata(folder / "bookmarks.json", LIMIT)
    except FileNotFoundError:
        return []
    if not isinstance(positions, list) or len(positions) > 50000:
        raise ValueError()
    return positions


def read(folder):
    """Retain valid time cues even if the optional label file becomes unreadable."""
    positions = values(folder)
    if not positions:
        return [], False
    take = archive.metadata(folder).get("id", "")
    try:
        names = decode(archive.read_metadata(folder / FILE, LIMIT), take, positions)
    except FileNotFoundError:
        names = {}
    except OSError, ValueError, RecursionError:
        names = None
    result = []
    for index, mark in enumerate(positions, 1):
        if archive.valid_mark(mark, TRACKS):
            result.append(Mark(take, index, mark, (names or {}).get(str(index), "")))
    return result, names is None or len(positions) != len(result)


def rename(folder, mark, text):
    policy.require_current()
    if policy.current.shared:
        raise PermissionError()
    text = text.strip()
    if text and not valid(text):
        raise ValueError("Use a single line of up to 100 printable characters.")
    positions = values(folder)
    doc = config.Document(folder / FILE, LIMIT)
    try:
        if not (
            isinstance(mark.number, int)
            and 1 <= mark.number <= len(positions)
            and positions[mark.number - 1] == mark.positions
            and archive.metadata(folder).get("id") == mark.take
            and not doc.blocked
        ):
            raise ValueError()
        names = {} if doc.raw is None else decode(doc.load(), mark.take, positions)
        key = str(mark.number)
        if names.get(key, "") != mark.label:
            raise ValueError()
    except ValueError, RecursionError:
        raise ValueError("The recording or its bookmarks changed. Reopen it to check.") from None
    if text:
        names[key] = text
    else:
        names.pop(key, None)
    doc.save(payload(mark.take, names, positions))
    return text
