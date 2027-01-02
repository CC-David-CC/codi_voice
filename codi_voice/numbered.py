"""Local, snapshot-specific control numbers. No actuation or text-field access."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass

from .bridge import Point

LIMIT = 60
PAGE = 8
KINDS = ("Button", "Toggle", "Checkbox", "Radio", "Switch", "Link", "Tab", "Menu", "List")
ONE = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty sixty".split()
NUMBER = {word: n for n, word in enumerate(ONE) if n}
NUMBER.update({(TENS[n // 10] + (" " + ONE[n % 10] if n % 10 else "")): n for n in range(20, LIMIT + 1)})


def words(text):
    """Accept just one short, whole utterance. Leave unrelated questions alone."""
    if not isinstance(text, str) or len(text) > 90:
        return ""
    text = " ".join(text.casefold().split()).rstrip(".!?")
    return re.sub(r"^codi,?\s+", "", text)


def show_request(text):
    return words(text) in {
        "show numbers",
        "show control numbers",
        "number the controls",
        "show numbered controls",
    }


def number(text):
    phrase = words(text)
    match = re.fullmatch(
        r"(?:(?:click|pick|select|choose|review|tap)\s+)?(?:(?:number|control|button)\s+|#\s*)?([1-9][0-9]?|[a-z]+(?:[ -][a-z]+)?)",
        phrase,
    )
    if not match:
        return None
    token = match[1]
    n = int(token) if token.isdecimal() else NUMBER.get(token.replace("-", " "))
    return n if n and n <= LIMIT else None


@dataclass(frozen=True)
class Control:
    app: str
    window: str
    path: str
    kind: str
    name: str
    rect: tuple[int, int, int, int]  # physical coordinates in the selected client
    states: int

    def point(self, width, height):
        left, top, w, h = self.rect
        x, y = round(1000 * (left + w / 2) / width), round(1000 * (top + h / 2) / height)
        px, py = round(x * width / 1000), round(y * height / 1000)
        if not (left < px < left + w - 1 and top < py < top + h - 1):
            raise ValueError("The control is too small to mark reliably.")
        return Point(self.name, x, y, "user")


def decode(data, width, height):
    """Only expose unambiguous, visible controls to the number picker."""
    if len(data) > 128 * 1024 or min(width, height) < 1:
        raise ValueError()
    result = json.loads(data)
    if type(result) is not list or len(result) > LIMIT:
        raise ValueError()
    controls = []
    for item in result:
        if type(item) is not list or len(item) != 7:
            raise ValueError()
        bus, window, path, kind, name, area, flags = item
        if not all(
            isinstance(s, str) and 0 < len(s) <= 256 and s.isprintable()
            for s in (bus, window, path, kind, name)
        ):
            raise ValueError()
        if not (
            bus.startswith(":")
            and path.startswith("/")
            and window.startswith("/")
            and path != window
            and kind in KINDS
            and len(name) <= 80
            and name == name.strip()
        ):
            raise ValueError()
        if (
            type(flags) is not int
            or not 0 <= flags < 32
            or type(area) is not list
            or len(area) != 4
            or any(type(n) is not int for n in area)
        ):
            raise ValueError()
        x, y, w, h = area
        if not (0 <= x <= width - w and 0 <= y <= height - h and min(w, h) >= 8):
            raise ValueError()
        choice = Control(bus, window, path, kind, name, tuple(area), flags)
        choice.point(width, height)
        controls.append(choice)
    if len({(c.app, c.window) for c in controls}) > 1 or len({c.path for c in controls}) != len(controls):
        raise ValueError()

    def clear(c):
        x, y, w, h = c.rect
        for other in controls:
            if c is other:
                continue
            a, b, u, v = other.rect
            if a <= x + w / 2 <= a + u and b <= y + h / 2 <= b + v:
                return False
        return True

    return tuple(
        sorted((c for c in controls if clear(c)), key=lambda c: (c.rect[1], c.rect[0], c.name, c.path))
    )


def badges(controls, width, height, draw_width, draw_height):
    """Keep a touch-sized target per badge. Connect displaced badges to the actual controls."""
    if not controls or min(draw_width, draw_height) < 48:
        return ()
    if len(controls) > PAGE:
        raise ValueError()
    radius = 22

    # Prefer the left edge of a wide button, so the badge doesn't cover its text.
    def candidates(goal, cy):
        yield goal, cy
        for ring in range(1, 6):
            for step in range(8 * ring):
                angle = math.pi * step / (4 * ring)
                yield goal + ring * 47 * math.cos(angle), cy + ring * 47 * math.sin(angle)
        for y in range(radius, int(draw_height) - radius + 1, 47):
            for x in range(radius, int(draw_width) - radius + 1, 47):
                yield x, y

    result = []
    for c in controls:
        x, y, w, h = c.rect
        left, extent = x * draw_width / width, w * draw_width / width
        cy = (y + h / 2) * draw_height / height
        goal = left + min(29, extent / 2)
        for x, y in candidates(goal, cy):
            x = max(radius, min(x, draw_width - radius))
            y = max(radius, min(y, draw_height - radius))
            if all((x - a) ** 2 + (y - b) ** 2 >= 46**2 for a, b in result):
                result.append((x, y))
                break
        else:
            # An unusually narrow image can still be operated using the list.
            return ()
    return tuple(result)
