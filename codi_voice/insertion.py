"""Short-lived, reviewed undo for a verifiable text insertion.

Never simulate an application's Undo shortcut. A terminal can interpret Ctrl+Z
as a job-control signal. Applications without compatible AT-SPI editing support
only get local draft recovery.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from . import policy

LIFETIME = 90


class ProtectedField(RuntimeError):
    pass


def interface():
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    Atspi.init()
    Atspi.set_timeout(180, 250)
    return Atspi


def eligible(api, node):
    node.clear_cache()
    if node.get_role() not in (api.Role.TEXT, api.Role.ENTRY):
        return False
    state = node.get_state_set()
    return (
        all(
            state.contains(s)
            for s in (
                api.StateType.FOCUSED,
                api.StateType.EDITABLE,
                api.StateType.SHOWING,
                api.StateType.SENSITIVE,
            )
        )
        and not state.contains(api.StateType.READ_ONLY)
        and node.is_text()
        and node.is_editable_text()
        and node.get_n_selections() == 0
    )


@dataclass(frozen=True)
class Selection:
    node: object
    identity: tuple
    count: int
    caret: int


def focus(api, target):
    """Search only the target process. Never read surrounding text or widget names."""
    root = api.get_desktop(0)
    deadline = time.monotonic() + 0.45
    pending = []
    for i in range(min(90, root.get_child_count())):
        if time.monotonic() > deadline:
            return None
        app = root.get_child_at_index(i)
        if app and str(app.get_process_id()) == target.owner:
            pending.append(app)
            break
    visited = set()
    while pending and len(visited) < 220 and time.monotonic() < deadline:
        node = pending.pop()
        if not node:
            continue
        key = node.app.bus_name, node.path
        if key in visited or not all(key):
            continue
        visited.add(key)
        if node.get_role() == api.Role.PASSWORD_TEXT and node.get_state_set().contains(
            api.StateType.FOCUSED
        ):
            raise ProtectedField("Select a normal text field outside the password prompt.")
        if eligible(api, node) and str(node.get_process_id()) == target.owner:
            n = node.get_character_count()
            i = node.get_caret_offset()
            return Selection(node, key, n, i) if 0 <= i <= n else None
        for index in reversed(range(min(90, node.get_child_count()))):
            if time.monotonic() > deadline:
                return None
            pending.append(node.get_child_at_index(index))
    return None


@dataclass(frozen=True)
class Paste:
    target: object
    text: str
    created: float
    before: Selection | None = None

    def fresh(self):
        return time.monotonic() - self.created < LIFETIME

    def verified(self):
        from . import desktop

        if not (self.before and self.fresh() and policy.allowed("paste") and policy.allowed("undo_paste")):
            return False
        try:
            api = interface()
            if self.target.terminal or desktop.active() != self.target:
                return False
            slot = self.before
            field = slot.node
            n = len(self.text)
            return (
                (field.app.bus_name, field.path) == slot.identity
                and str(field.get_process_id()) == self.target.owner
                and eligible(api, field)
                and field.get_caret_offset() == slot.caret + n
                and field.get_character_count() == slot.count + n
                and api.Text.get_text(field, slot.caret, slot.caret + n) == self.text
                and self.fresh()
            )
        except Exception:  # noqa: BLE001 - optional accessibility bridge may disconnect
            return False

    def remove(self):
        """Call only after the user approves this specific paste."""
        from . import desktop

        policy.require("paste")
        policy.require("undo_paste")
        if not self.verified() or desktop.active() != self.target:
            return False
        field = self.before.node
        api = interface()
        start = self.before.caret
        try:
            if not eligible(api, field) or not self.fresh():
                return False
            if not api.EditableText.delete_text(field, start, start + len(self.text)):
                return False
            policy.audit("undo_paste")
            return True
        except Exception:  # noqa: BLE001 - never retry a mutating call
            return False


def prepare(target, text):
    """Before a reviewed paste, remember just the caret, size and field identity."""
    from . import desktop

    policy.require("paste")
    if not text or len(text) > 50000:
        return None
    before = None
    if (
        policy.allowed("undo_paste")
        and not target.terminal
        and target.owner
        and target.owner != str(os.getpid())
    ):
        try:
            if desktop.active() == target:
                before = focus(interface(), target)
        except ProtectedField:
            raise
        except Exception:  # noqa: BLE001 - draft recovery is available without AT-SPI
            before = None
    return Paste(target, text, time.monotonic(), before)
