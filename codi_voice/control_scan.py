"""Bounded read-only AT-SPI lookup in a short-lived process.

The caller verifies the active X11 window before and after lookup. Return
button metadata from just its accessible frame, never editable field contents.
"""

from __future__ import annotations

import json
import sys
import time

from . import insertion, numbered, policy

ROLES = {
    "BUTTON": "Button",
    "PUSH_BUTTON": "Button",
    "TOGGLE_BUTTON": "Toggle",
    "CHECK_BOX": "Checkbox",
    "RADIO_BUTTON": "Radio",
    "SWITCH": "Switch",
    "LINK": "Link",
    "PAGE_TAB": "Tab",
    "COMBO_BOX": "List",
    "MENU": "Menu",
    "MENU_ITEM": "Menu",
    "CHECK_MENU_ITEM": "Checkbox",
    "RADIO_MENU_ITEM": "Radio",
}
SKIP = (
    "PASSWORD_TEXT",
    "ENTRY",
    "TEXT",
    "TERMINAL",
    "EDITBAR",
    "SPIN_BUTTON",
    "DOCUMENT_TEXT",
    "DOCUMENT_EMAIL",
)


def scaled(rect, scale):
    return tuple(n * scale for n in rect)


def units(bounds, client, border, scale):
    """Check the window extents against both client and decorated coordinates."""
    x, y, w, h = client
    left, right, top, bottom = border
    outer = x - left, y - top, w + left + right, h + top + bottom
    matches = set()
    for mult in {1, 2, 3, 4, scale}:
        if any(
            max(abs(v - u) for v, u in zip(scaled(bounds, mult), box, strict=True)) <= max(2, scale)
            for box in (client, outer)
        ):
            matches.add(mult)
    return matches.pop() if len(matches) == 1 else None


def discover(api, owner, client, border, scale, *, budget=1.45):
    by_role = {getattr(api.Role, key): value for key, value in ROLES.items() if hasattr(api.Role, key)}
    skip = {getattr(api.Role, key) for key in SKIP if hasattr(api.Role, key)}
    state = api.StateType
    flags = (state.CHECKED, state.SELECTED, state.PRESSED, state.EXPANDED, state.INDETERMINATE)
    start = time.monotonic()

    def check():
        if time.monotonic() - start > budget:
            raise TimeoutError()

    def extent(node):
        box = node.get_extents(api.CoordType.SCREEN)
        return box.x, box.y, box.width, box.height

    def children(node, limit):
        count = node.get_child_count()
        if count < 0 or count > limit:
            raise ValueError()
        for index in range(count):
            check()
            child = node.get_child_at_index(index)
            if child:
                yield child

    frames = []
    for app in children(api.get_desktop(0), 128):
        if str(app.get_process_id()) != owner:
            continue
        for window in children(app, 48):
            window.clear_cache()
            status = window.get_state_set()
            if window.get_role() not in (api.Role.FRAME, api.Role.DIALOG, api.Role.WINDOW) or not all(
                status.contains(key) for key in (state.ACTIVE, state.SHOWING, state.VISIBLE)
            ):
                continue
            mult = units(extent(window), client, border, scale)
            if mult and str(window.get_process_id()) == owner:
                frames.append((window, mult, app.get_toolkit_name()))
    if len(frames) != 1:
        return []
    frame, unit, toolkit = frames[0]
    browser = (toolkit or "").casefold() in ("chromium", "chrome")
    if browser:
        # Chromium can advertise a child but return no node until an
        # accessibility client queries the frame. Discard the attributes.
        frame.get_attributes()
    bus = frame.app.bus_name
    x0, y0, width, height = client
    pending = [(frame, unit)]
    seen = set()
    results = []
    while pending and len(seen) < 768 and len(results) < numbered.LIMIT:
        check()
        node, mult = pending.pop()
        if not node or node.app.bus_name != bus or not node.path or node.path in seen:
            continue
        seen.add(node.path)
        role = node.get_role()
        if role in skip:
            continue
        status = node.get_state_set()
        if status.contains(state.DEFUNCT) or status.contains(state.EDITABLE):
            continue
        if not status.contains(state.SHOWING) or not status.contains(state.VISIBLE):
            continue
        # Chromium's browser frame uses desktop units. Its web subtree
        # uses physical screen coordinates, including at 2× GTK scaling.
        if browser and role == api.Role.DOCUMENT_WEB:
            mult = 1
        if role in by_role:
            if (
                not all(status.contains(key) for key in (state.SENSITIVE, state.ENABLED))
                or not node.is_component()
            ):
                continue
            x, y, w, h = scaled(extent(node), mult)
            x, y = x - x0, y - y0
            if not (0 <= x <= width - w and 0 <= y <= height - h and min(w, h) >= 8):
                continue
            if str(node.get_process_id()) != owner:
                continue
            label = " ".join((node.get_name() or "").split())
            if not label or len(label) > 80 or not label.isprintable():
                continue
            bits = sum(1 << i for i, flag in enumerate(flags) if status.contains(flag))
            results.append([bus, frame.path, node.path, by_role[role], label, [x, y, w, h], bits])
            continue
        if node.get_child_count() > 260:
            continue
        pending.extend((kid, mult) for kid in reversed(list(children(node, 260))))
    return results


def main():
    try:
        policy.initialize()
        policy.require("screen")
        policy.require("control")
        owner, client, border, scale = json.loads(sys.stdin.buffer.read(1024))
        if not (
            isinstance(owner, str)
            and owner.isascii()
            and owner.isdigit()
            and int(owner) > 0
            and len(client) == len(border) == 4
            and all(type(v) is int and 0 <= v <= 100000 for v in client + border)
            and type(scale) is int
            and 1 <= scale <= 8
        ):
            return 2
        items = discover(insertion.interface(), owner, client, border, scale)
        out = json.dumps(items, separators=(",", ":"))
        if len(out) > 128 * 1024:
            return 2
        print(out)
        return 0
    except Exception:
        # An unavailable bridge, application exit or stale object is not
        # a reason to emit a partial or possibly misidentified target list.
        return 1


if __name__ == "__main__":
    sys.exit(main())
