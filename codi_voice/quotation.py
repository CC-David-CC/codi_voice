"""Prepare one local quotation. No network, clipboard or terminal actions."""

from __future__ import annotations

import json
from dataclasses import dataclass

from . import bookmark_names, policy, servers


def allowed():
    return bool(
        not policy.current.shared
        and policy.current.providers
        and policy.allowed("share_passage")
        and policy.allowed("agent_tasks")
    )


def excerpt(hit):
    """A nearby utterance or a manually supplied name. Never attach the rest of the project."""
    if hit is None:
        return ""
    return hit.quote.strip() or (hit.mark.label if hit.mark else "")


def check(store, hit):
    policy.require_current()
    if not allowed():
        raise PermissionError()
    if not store or not excerpt(hit):
        raise ValueError()
    with store.session() as db:
        row = db.execute("SELECT latest FROM projects WHERE id=?", (hit.project,)).fetchone()
        if row is None or row[0] != hit.revision:
            raise ValueError()
    if hit.link:
        source = hit.resolve()
        if not source:
            raise ValueError()
        if hit.mark:
            marks, damaged = bookmark_names.read(source.parent)
            if damaged or hit.mark not in marks:
                raise ValueError()


def prepare(words, *, bookmark=False):
    """Put quoted material on its own line, distinct from the user's instruction."""
    line = " ".join("".join(c for c in words if c.isprintable() or c.isspace()).split())
    if not line:
        return ""
    what = "Bookmark name" if bookmark else "Meeting excerpt"
    return what + " (reference only)\n" + json.dumps(line, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Target:
    machine: servers.Machine
    product: str
    key: tuple
    project: str
    title: str
    turn: str
    model: str
    terminal: bool
    prompt: tuple | None

    @classmethod
    def capture(cls, p):
        w = p.owner
        page = p.view
        machine = p.machine
        if (
            not allowed()
            or w.mode != "Chats"
            or w.closing
            or w.busy
            or p.machines.error
            or p.product not in policy.current.providers
            or (machine.alias and not policy.current.permits_host(machine.alias))
            or p.archived
            or p.sending
            or p.waiting
            or p.request()
            or p.native_prompt()
            or (page and (page.blocked or page.chat.host != machine.key or page.chat.product != p.product))
        ):
            return None
        term = p.terminals.current
        prompt = (term, term.link.binding.input_version()) if term else None
        if term and (term.ended or term.link.closed or term.key != p.key or prompt[1] is None):
            return None
        return cls(
            machine,
            p.product,
            p.key,
            page.chat.cwd if page else machine.scope.cwd,
            page.chat.title if page else "New chat",
            page.last_id if page else "",
            page.chat.model if page else "",
            p.terminals.enabled,
            prompt,
        )
