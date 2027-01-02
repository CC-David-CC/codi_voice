"""Saved app-server chats. Reading history never resumes a project.

Submitting a message requires review. Saved tasks belong to the server
and continue independently of the voice client.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from . import bridge, paths, policy
from .engine import check
from .workspace import Scope

SOURCES = (
    "cli",
    "vscode",
    "appServer",
    "exec",
    "subAgent",
    "subAgentReview",
    "subAgentCompact",
    "subAgentThreadSpawn",
    "subAgentOther",
    "unknown",
)
PAGE_SIZE = 30
TURNS = 12


def oneline(value, size=160):
    """Titles come from projects and users. Always render these as plain text."""
    if not isinstance(value, str):
        return ""
    clean = "".join(c for c in value[:4096] if c.isprintable() or c.isspace())
    return " ".join(clean.split())[:size]


def short_path(path):
    return "~" + path[len(str(paths.HOME)) :] if path.startswith(str(paths.HOME) + "/") else path


def when(timestamp):
    if not timestamp:
        return ""
    try:
        dt = time.localtime(timestamp)
    except ValueError, OverflowError, OSError, TypeError:
        return ""
    return time.strftime("%H:%M" if dt[:3] == time.localtime()[:3] else "%b %d", dt)


@dataclass(frozen=True)
class Chat:
    product: str
    id: str
    title: str
    cwd: str
    model: str
    state: str
    updated: int = 0
    archived: bool = False
    flags: tuple[str, ...] = ()
    child: bool = False
    direct: bool | None = None
    host: str = "local"
    nickname: str = ""
    role: str = ""
    parent: str = ""
    named: bool = True

    @property
    def key(self):
        return (self.host, self.product, self.id)

    @property
    def project(self):
        if self.cwd == str(paths.WORK):
            return "Codi Voice"
        return oneline(Path(self.cwd).name or self.cwd) or "No project"

    @property
    def status(self):
        if self.archived:
            return "Archived"
        if "waitingOnApproval" in self.flags:
            return "Needs approval"
        if "waitingOnUserInput" in self.flags:
            return "Needs input"
        if self.state == "active":
            return "Working"
        if self.child:
            return "Agent"
        if self.state == "systemError":
            return "Server error"
        return ""

    @classmethod
    def parse(cls, product, row, *, archived=False, host="local"):
        if row.get("modelProvider") != bridge.PROVIDERS[product] or row.get("ephemeral") is not False:
            raise RuntimeError("The chat does not belong to this saved history.")
        ident = row.get("id")
        if not isinstance(ident, str) or not ident:
            raise RuntimeError("Missing chat ID.")
        status = row.get("status") or {}
        source = row.get("source")
        child = (
            bool(row.get("parentThreadId"))
            or (isinstance(source, dict) and "subAgent" in source)
            or (isinstance(source, str) and source.startswith("subAgent"))
        )
        title = oneline(row.get("name")) or oneline(row.get("preview")) or "Untitled chat"
        return cls(
            product,
            ident,
            title,
            row.get("cwd") or "",
            oneline(row.get("model")),
            status.get("type", "unknown"),
            row.get("updatedAt") or 0,
            archived,
            tuple(status.get("activeFlags") or ()),
            child,
            row.get("canAcceptDirectInput"),
            host,
            oneline(row.get("agentNickname"), 80),
            oneline(row.get("agentRole"), 80),
            oneline(row.get("parentThreadId"), 160),
            bool(oneline(row.get("name"))),
        )


@dataclass(frozen=True)
class ChatList:
    chats: tuple[Chat, ...]
    cursor: str | None


@dataclass(frozen=True)
class Message:
    turn_id: str
    item_id: str
    author: str
    text: str
    timestamp: int | None
    commentary: bool = False


@dataclass(frozen=True)
class History:
    chat: Chat
    messages: tuple[Message, ...]
    cursor: str | None
    last_id: str = ""
    last_state: str = ""

    @property
    def active(self):
        return self.chat.state == "active" or self.last_state == "inProgress"

    @property
    def blocked(self):
        c = self.chat
        if c.archived:
            return "Archived chat. Restore it in the original app to reply."
        if c.child or c.direct is False:
            return "This agent thread is view-only. Reply in its parent conversation."
        if c.flags:
            return f"{c.status}. Check {c.product} before continuing."
        if c.state not in ("idle", "notLoaded", "active"):
            return "Refresh after the server is ready."
        if self.active and not (
            c.state == "active" and self.last_id and self.last_state == "inProgress" and c.direct is True
        ):
            return "Waiting for the current task to sync. Refresh to reply."
        return ""

    @property
    def answer(self):
        for msg in reversed(self.messages):
            if msg.author != "You" and not msg.commentary:
                return msg.text
        return next((m.text for m in reversed(self.messages) if m.author != "You"), "")

    @property
    def latest_reply(self):
        """Only the completed turn can supply automatic speech."""
        if self.active or self.last_state != "completed":
            return ""
        for msg in reversed(self.messages):
            if msg.turn_id != self.last_id:
                break
            if msg.author == self.chat.product and not msg.commentary:
                return msg.text
        return ""

    def refreshed(self, page):
        """Replace the live page while retaining any earlier pages already read."""
        if page.chat.key != self.chat.key:
            raise RuntimeError("The conversation changed while refreshing.")
        if not page.messages or not page.cursor:
            return page
        first = page.messages[0].turn_id
        for i, message in enumerate(self.messages):
            if message.turn_id == first:
                if i:
                    return replace(page, messages=self.messages[:i] + page.messages, cursor=self.cursor)
                break
        return page

    def prepend(self, older):
        if older.chat.key != self.chat.key:
            raise RuntimeError("Select the chat again before loading older messages.")
        seen = {(m.turn_id, m.item_id) for m in self.messages}
        extra = tuple(m for m in older.messages if (m.turn_id, m.item_id) not in seen)
        return replace(self, messages=extra + self.messages, cursor=older.cursor)


def list_chats(session, *, archived=False, search="", cursor=None, only=None, cwd=None, ids=None):
    """Request all source kinds in this account, across all projects."""
    product = session.product
    params = {
        "archived": archived,
        "sortKey": "updated_at",
        "sortDirection": "desc",
        "modelProviders": [bridge.PROVIDERS[product]],
        "currentAccountOnly": True,
        "sourceKinds": list(SOURCES),
        "limit": PAGE_SIZE,
    }
    if cursor:
        params["cursor"] = cursor
    if cwd:
        params["cwd"] = cwd
    if search.strip():
        params.update(searchTerm=search.strip(), includeAttachedThreads=True)
    if only:
        params["includedThreadIds"] = [only]
    if ids is not None:
        if only or not 1 <= len(ids) <= PAGE_SIZE:
            raise ValueError("Choose a page of chat IDs.")
        params["includedThreadIds"] = list(ids)
    result = session.call("thread/list", params, 25)
    chats = []
    for row in result["data"]:
        if row.get("ephemeral") is not False or row.get("modelProvider") != bridge.PROVIDERS[product]:
            continue
        if (only and row.get("id") != only) or (ids is not None and row.get("id") not in ids):
            continue
        if cwd and row.get("cwd") != cwd:
            continue
        chats.append(Chat.parse(product, row, archived=archived, host=getattr(session, "host", "local")))
    return ChatList(tuple(chats), result.get("nextCursor"))


def message(turn, item, index, product):
    kind = item.get("type")
    if kind == "userMessage":
        author = "You"
        text = "\n".join(
            bit.get("text", "")
            if bit.get("type") == "text"
            else "[Image]"
            if bit.get("type") in ("image", "localImage", "imageRef")
            else "[Attachment]"
            for bit in item.get("content") or []
        )
    elif kind == "agentMessage":
        author = product
        text = item.get("text", "")
    else:
        # Tool output, file changes, reasoning and system items stay out of the transcript and speaker.
        return None
    text = text.replace("\0", "").strip()
    if not text:
        return None
    clock = item.get("startedAtMs")
    ts = clock // 1000 if isinstance(clock, int) else turn.get("startedAt")
    return Message(
        turn["id"], item.get("id") or str(index), author, text, ts, item.get("phase") == "commentary"
    )


def check_target(session, expected, row):
    if (
        getattr(session, "host", "local") != expected.host
        or session.product != expected.product
        or row.get("id") != expected.id
    ):
        raise RuntimeError("The selected chat changed. Please refresh.")
    fresh = Chat.parse(session.product, row, archived=expected.archived, host=expected.host)
    if fresh.cwd != expected.cwd:
        raise RuntimeError("The chat moved to a different project. Refresh and review the destination.")
    return fresh


def _turn_messages(session, chat, turn):
    # Summary pages omit large tool results and inline media. Mid-turn user
    # messages are kept as ordered metadata instead of ordinary chat items.
    items = [x for x in turn.get("items", []) if x.get("type") in ("userMessage", "agentMessage")]
    visible = {item.get("id") for item in items} | {item.get("clientId") for item in items}
    extra = {}
    page = turn.get("metadata")
    seen = set()
    while page:
        for entry in page.get("data", []):
            record = entry.get("record", {})
            if entry.get("turnId") != turn["id"] or record.get("type") not in ("steer", "steerInlineImage"):
                continue
            ident = entry.get("sourceItemId") or record.get("clientId")
            if not ident or ident in visible or record.get("clientId") and record["clientId"] in visible:
                continue
            parts = extra.setdefault(ident, {})
            parts[record["contentIndex"]] = record.get("input") or {"type": "image"}
        cursor = page.get("nextCursor")
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
        page = session.call(
            "thread/metadata/list",
            {"threadId": chat.id, "turnId": turn["id"], "cursor": cursor, "limit": 128},
        )
    insert = len(items) - 1 if items and items[-1]["type"] == "agentMessage" else len(items)
    for ident, parts in extra.items():
        items.insert(
            insert, {"id": ident, "type": "userMessage", "content": [parts[i] for i in sorted(parts)]}
        )
        insert += 1
    for i, raw in enumerate(items):
        result = message(turn, raw, i, chat.product)
        if result:
            yield replace(result, timestamp=None) if result.item_id in extra else result


def history(session, chat, *, cursor=None, limit=TURNS):
    if chat.product != session.product or getattr(session, "host", "local") != chat.host:
        raise RuntimeError("Choose a chat from the connected server.")
    row = session.call("thread/read", {"threadId": chat.id, "includeTurns": False})["thread"]
    current = check_target(session, chat, row)
    params = {
        "threadId": chat.id,
        "limit": limit,
        "itemsView": "summary",
        "deferImages": True,
        "sortDirection": "desc",
    }
    if cursor:
        params["cursor"] = cursor
    page = session.call("thread/turns/list", params, 28)
    rows = page["data"]
    items = []
    for turn in reversed(rows):
        items.extend(_turn_messages(session, chat, turn))
    head = rows[0] if rows else {}
    return History(
        current, tuple(items), page.get("nextCursor"), head.get("id", ""), head.get("status", "")
    )


@dataclass(frozen=True)
class Receipt:
    chat: Chat
    turn: str
    steered: bool
    client_id: str


class Unconfirmed(RuntimeError):
    """The server may have received a request. Never retry this automatically."""


def _revalidate(session, shown):
    if (
        shown.chat.product != session.product
        or shown.blocked
        or shown.chat.host != getattr(session, "host", "local")
    ):
        raise RuntimeError(shown.blocked or "Switch to the correct server first.")
    current = list_chats(session, only=shown.chat.id)
    if len(current.chats) != 1:
        raise RuntimeError("That chat is no longer in this account’s recent history. Refresh the list.")
    now = history(session, shown.chat, limit=1)
    if now.blocked:
        raise RuntimeError(now.blocked)
    if now.last_id != shown.last_id or now.active != shown.active:
        raise RuntimeError("A different turn is current. Refresh and review your message again.")
    if now.chat.model != shown.chat.model:
        raise RuntimeError("The selected model changed. Refresh and review the chat again.")
    return now


def submit(session, shown: History | None, text: str, *, scope=None):
    """Submit once after review. Do not transfer history or interrupt an existing task."""
    policy.require("agent_tasks")
    policy.require_provider(session.product)
    text = text.strip()
    if not text:
        raise ValueError("Type or dictate a message first.")
    check(session.stop)
    product = session.product
    steering = False
    if shown is None:
        scope = scope or Scope.local()
        if hasattr(session, "validate_scope"):
            session.validate_scope(scope)
        info = session.call("thread/start", scope.start(), 45)
        target = Chat.parse(product, info["thread"], host=getattr(session, "host", "local"))
        session.thread = target.id
        scope.confirm(info)
        if (
            info.get("modelProvider") != bridge.PROVIDERS[product]
            or target.cwd != scope.cwd
            or target.state != "idle"
            or target.direct is False
        ):
            raise RuntimeError("The server did not confirm the new chat’s project and permissions.")
        target = replace(target, title=oneline(text))
    else:
        now = _revalidate(session, shown)
        target = now.chat
        steering = now.active
        if not steering:
            info = session.call("thread/resume", {"threadId": target.id, "excludeTurns": True}, 45)
            resumed = check_target(session, target, info["thread"])
            session.thread = target.id
            if (
                info.get("modelProvider") != bridge.PROVIDERS[product]
                or resumed.state != "idle"
                or resumed.direct is False
                or resumed.flags
                or info.get("cwd") != target.cwd
            ):
                raise RuntimeError("The chat is no longer idle in that project. Refresh to continue.")
            now = _revalidate(session, shown)
            if now.active:
                raise RuntimeError("A task started during review. Refresh to continue.")
    check(session.stop)
    tag = str(uuid.uuid4())
    params = {"threadId": target.id, "clientUserMessageId": tag, "input": bridge.turn_input(text, None)}
    if steering:
        params["expectedTurnId"] = shown.last_id
    policy.audit("prompt", product)
    try:
        if steering:
            result = session.call("turn/steer", params, 30)
            turn = result["turnId"]
            if turn != shown.last_id:
                raise Unconfirmed()
        else:
            result = session.call("turn/start", params, 30)
            turn = result["turn"]["id"]
        if not turn:
            raise Unconfirmed()
    except bridge.Rejected as exc:
        raise RuntimeError(
            f"{product} declined the message. Refresh the chat and check its state."
        ) from exc
    except Exception as exc:  # May have disconnected after accepting the message.
        raise Unconfirmed("No confirmation. Refresh this chat before trying again.") from exc
    return Receipt(target, turn, steering, tag)
