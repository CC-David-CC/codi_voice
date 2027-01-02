"""On-demand app-server activity. Reports never start, resume or steer a task."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import bridge, chats, policy
from .engine import check

PAGE_LIMIT = 3
LOADED_LIMIT = 180
EVENT_LIMIT = 120
MAX_FILES = 25
FOLLOW_PAGE = 12
FOLLOW_PAGES = 5


def permitted(session):
    policy.require("agent_activity")
    policy.require_provider(session.product)
    check(session.stop)


def belongs(session, chat):
    permitted(session)
    if chat.archived or chat.product != session.product or chat.host != getattr(session, "host", "local"):
        raise RuntimeError("Select a current chat on this computer and account.")
    matches = chats.list_chats(session, only=chat.id).chats
    if len(matches) != 1 or matches[0].key != chat.key or matches[0].cwd != chat.cwd:
        raise RuntimeError("This chat is no longer in this account and project. Refresh Work.")
    return matches[0]


GPU_FILTERS = ("gpu", "gpu_waiting", "gpu_active")
_GPU_TOKEN = re.compile(r"\b(?:gpu\d*|cuda|(?:rtx|gtx)\s*\d{3,4}(?:ti)?|(?:a|h|b)\d{3}|mi\d{3}x?)\b", re.I)
_GPU_ROLE = re.compile(
    r"\b(?:gpu(?:s|\d*)?|cuda|(?:rtx|gtx)\s*\d{3,4}(?:ti)?|(?:a|h|b)\d{3}|mi\d{3}x?|[345]\d{3}(?:ti)?)\s+(?:workers?|agents?|nodes?|runners?|jobs?)\b",
    re.I,
)


def gpu_label(chat):
    """Labels identify candidates only. Model names, previews and projects say nothing about a worker."""
    for field in (chat.nickname, chat.role):
        text = re.sub(r"[-_.]+", " ", field)
        if _GPU_TOKEN.search(text) or _GPU_ROLE.search(text):
            return field
    if chat.named and _GPU_ROLE.search(re.sub(r"[-_.]+", " ", chat.title)):
        return chat.title
    return ""


def waiting(chat):
    return any(flag in ("waitingOnApproval", "waitingOnUserInput") for flag in chat.flags)


@dataclass(frozen=True)
class Board:
    entries: tuple[chats.Chat, ...]
    limited: bool = False
    live: bool = True

    def select(self, category):
        if category in GPU_FILTERS:
            base = self.select({"gpu": "all", "gpu_waiting": "waiting", "gpu_active": "active"}[category])
            return tuple(x for x in base if gpu_label(x))
        if category == "waiting":
            return tuple(x for x in self.entries if waiting(x))
        if category == "active":
            return tuple(x for x in self.entries if x.state == "active" and not x.flags)
        if category == "all":
            return self.entries
        raise ValueError("Select a work filter.")

    def describe(self, category="all"):
        found = self.select(category)
        if category in GPU_FILTERS:
            total = len(self.select("gpu"))
            count = (
                "No labeled GPU workers."
                if total == 0
                else f"{total} chat{'s' if total != 1 else ''} labeled for GPU work."
            )
            desc = [
                count,
                f"{len(self.select('gpu_active'))} working. {len(self.select('gpu_waiting'))} waiting for input or approval.",
                "These are chat statuses. Hardware availability is unknown.",
            ]
        else:
            desc = [
                f"{len(self.select('active'))} working. {len(self.select('waiting'))} waiting for input or approval."
            ]
        if not self.live:
            desc.append("Live list unavailable. Showing recent chats only.")
        elif self.limited:
            desc.append("Showing a partial list. Search Chats for older work.")
        else:
            desc.append(f"Checked {len(self.entries)} saved chat{'s' if len(self.entries) != 1 else ''}.")
        for c in found[:8]:
            status = c.status or "No active turn reported"
            if category in GPU_FILTERS and gpu_label(c) == c.role and c.nickname:
                desc.append(f"{c.role}. {name(c)}. {status}.")
            else:
                desc.append(f"{name(c)}. {status}.")
        if len(found) > 8:
            desc.append(f"Plus {len(found) - 8} more.")
        return " ".join(desc)


def name(chat):
    return " · ".join(dict.fromkeys(x for x in (chat.nickname or chat.role, chat.title, chat.project) if x))


def board(session, *, folder=None, selected=None):
    """Cross-check live IDs with the current account before surfacing any details."""
    permitted(session)
    seen = {}
    limited = False
    live = True
    cursor = None
    if selected and (
        selected.host != getattr(session, "host", "local") or selected.product != session.product
    ):
        raise RuntimeError("Refresh the selected account.")
    for _ in range(PAGE_LIMIT):
        check(session.stop)
        part = chats.list_chats(session, cwd=folder, cursor=cursor)
        seen.update({c.id: c for c in part.chats})
        cursor = part.cursor
        if not cursor:
            break
    limited = bool(cursor)
    seek = []
    if selected and not selected.archived and selected.id not in seen:
        seek.append(selected.id)
    try:
        cursor = None
        for _ in range(3):
            check(session.stop)
            args = {"limit": 60}
            if cursor:
                args["cursor"] = cursor
            page = session.call("thread/loaded/list", args, 12)
            ids = page["data"]
            if not isinstance(ids, list):
                raise RuntimeError("Cannot read the live job list.")
            seek.extend(i for i in ids[:60] if isinstance(i, str) and 0 < len(i) <= 200 and i not in seen)
            cursor = page.get("nextCursor")
            if not cursor:
                break
        limited = limited or bool(cursor) or len(seek) > LOADED_LIMIT
    except bridge.Rejected:
        live = False
    seek = list(dict.fromkeys(seek))[:LOADED_LIMIT]
    for i in range(0, len(seek), chats.PAGE_SIZE):
        check(session.stop)
        page = chats.list_chats(session, cwd=folder, ids=seek[i : i + chats.PAGE_SIZE])
        seen.update({c.id: c for c in page.chats})
        limited = limited or bool(page.cursor)
    order = sorted(seen.values(), key=lambda c: (not bool(c.flags), c.state != "active", -c.updated))
    return Board(tuple(order), limited, live)


@dataclass(frozen=True)
class Head:
    chat: chats.Chat
    turn: str
    state: str
    update: str

    @property
    def running(self):
        return bool(self.turn and self.state == "inProgress" and self.chat.state == "active")

    @property
    def can_stop(self):
        return bool(
            policy.allowed("agent_interrupt")
            and policy.allowed("agent_tasks")
            and self.running
            and not self.chat.child
            and self.chat.direct is not False
        )


def _turn_page(session, chat, limit, cursor):
    permitted(session)
    params = dict(
        threadId=chat.id, limit=limit, sortDirection="desc", itemsView="summary", deferImages=True
    )
    if cursor:
        params["cursor"] = cursor
    page = session.call("thread/turns/list", params, 20)
    rows = page["data"]
    if (
        not isinstance(rows, list)
        or len(rows) > limit
        or any(
            not isinstance(row, dict)
            or not isinstance(row.get("id"), str)
            or not 0 < len(row["id"]) <= 200
            or any(not ch.isprintable() for ch in row["id"])
            for row in rows
        )
        or len({row["id"] for row in rows}) != len(rows)
    ):
        raise RuntimeError("The server returned an unexpected turn list.")
    return rows, page.get("nextCursor")


def turns(session, chat, limit=1, *, find=None):
    current = belongs(session, chat)
    meta = session.call("thread/read", {"threadId": current.id, "includeTurns": False})
    current = chats.check_target(session, current, meta["thread"])
    cursor = None
    cursors = set()
    for _ in range(FOLLOW_PAGES if find else 1):
        rows, cursor = _turn_page(session, current, limit, cursor)
        if not find or any(row["id"] == find for row in rows) or not cursor:
            return current, rows
        if not isinstance(cursor, str) or len(cursor) > 4096 or cursor in cursors:
            raise RuntimeError("The server returned an unexpected turn cursor.")
        cursors.add(cursor)
    return current, []


def head(session, chat):
    current, rows = turns(session, chat)
    latest = rows[0] if rows else {}
    message = next(
        (
            chats.oneline(item.get("text"), 420)
            for item in reversed(latest.get("items", []))
            if item.get("type") == "agentMessage" and item.get("text")
        ),
        "",
    )
    return Head(current, latest.get("id", ""), latest.get("status", ""), message)


def interrupt(session, shown):
    """An explicit user review binds cancellation to one still-running turn."""
    policy.require("agent_tasks")
    policy.require("agent_interrupt")
    if not shown.can_stop:
        raise RuntimeError("Stop this job in the client that owns it.")
    fresh = head(session, shown.chat)
    if (
        not fresh.can_stop
        or fresh.turn != shown.turn
        or fresh.chat.key != shown.chat.key
        or fresh.chat.model != shown.chat.model
        or fresh.chat.flags != shown.chat.flags
    ):
        raise RuntimeError("The active turn changed. Check the latest status before trying again.")
    check(session.stop)
    policy.audit("interrupt", session.product)
    try:
        session.call("turn/interrupt", {"threadId": fresh.chat.id, "turnId": fresh.turn}, 12)
    except bridge.Rejected as exc:
        raise RuntimeError("The server refused the interruption. Check the original client.") from exc
    except Exception as exc:
        raise chats.Unconfirmed("No confirmation. Check this turn before trying again.") from exc
    return fresh


def completion(session, scheduled):
    """Read only the specific followed turn, even if someone later sends another."""
    current, rows = turns(session, scheduled.chat, limit=FOLLOW_PAGE, find=scheduled.turn)
    for row in rows:
        if row.get("id") != scheduled.turn:
            continue
        state = row.get("status")
        if state == "inProgress":
            return None
        # Reading may have taken several pages or crossed a reconnect.
        # Do not announce a reply from a chat that has left the current account.
        belongs(session, current)
        if state == "completed":
            for item in reversed(row.get("items", [])):
                if item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                    text = chats.oneline(item.get("text"), 1600)
                    if text:
                        return text
            return "Completed without a final text reply."
        if state == "interrupted":
            return "This turn was stopped."
        return "The turn did not complete. Check the conversation."
    raise RuntimeError("The followed turn is unavailable. Check the original conversation.")


_RUNNER = re.compile(
    r"(?<![\w.-])(?:pytest|py\.test|unittest|vitest|jest|ctest|tox|mocha|"
    r"(?:go|cargo|npm|pnpm|yarn|bun|dotnet|deno|mix|flutter|gradlew?|mvn|make|just|zig)\s+(?:run\s+)?test(?:s)?|"
    r"node\s+--test|(?:check|test)[-_]\w+\.(?:py|sh)|tests/\S+\.(?:py|sh))(?![\w.-])",
    re.I,
)
_FAILURE = re.compile(
    r"^(?:FAILED\s+([^\s]+)|(?:FAIL|ERROR):\s+([\w.]+(?: \([\w.]+\))?)|"
    r"--- FAIL:\s+(\S+)|test\s+(\S+)\s+\.\.\.\s+FAILED|"
    r"not ok\s+\d+\s+-\s+([\w .:/-]+)|[×✕]\s+([\w .:/-]+))"
)
_COLORS = re.compile(r"\x1b\[[0-9;]*m")


def failed_names(output):
    """Return terse, recognizable test names only. Keep shell output private."""
    if not isinstance(output, str):
        return ()
    found = []
    for line in _COLORS.sub("", output[-65536:]).splitlines():
        match = _FAILURE.match(line[:280].strip())
        if match:
            value = next(v for v in match.groups() if v).split("[")[0]
            # Strip parameters, messages and absolute directory prefixes.
            value = chats.oneline(value.rsplit("/", 1)[-1], 120)
            if value and value not in found:
                found.append(value)
        if len(found) >= 12:
            break
    return tuple(found)


@dataclass(frozen=True)
class Failure:
    runner: str
    code: int | None
    names: tuple[str, ...]
    turn: str
    item: str

    def describe(self):
        return self.runner + (f" exited with {self.code}." if self.code is not None else " failed.")


def failed_test(entry):
    item = entry["item"]
    code = item.get("exitCode")
    if item.get("type") != "commandExecution" or item.get("status") not in ("failed", "completed"):
        return None
    if item.get("status") != "failed" and (type(code) is not int or code == 0):
        return None
    command = item.get("command")
    found = _RUNNER.search(command[:4096]) if isinstance(command, str) else None
    if not found:
        return None
    runner = chats.oneline(found.group(), 48)
    if "/" in runner or runner.endswith((".py", ".sh")):
        runner = "Test script"
    names = failed_names(item.get("aggregatedOutput"))
    return Failure(runner, code if type(code) is int else None, names, entry["turnId"], item.get("id", ""))


@dataclass(frozen=True)
class Change:
    path: str
    action: str
    state: str
    added: int
    removed: int
    approx: bool

    def describe(self):
        total = f"+{self.added}   −{self.removed}" if (self.added or self.removed) else "No line counts"
        return (
            f"{self.action} · {self.path}   {total}{' (partial)' if self.approx else ''}   · {self.state}"
        )


def changes(item, chat):
    if item.get("type") != "fileChange":
        return
    state = {
        "completed": "applied",
        "declined": "declined",
        "failed": "failed",
        "inProgress": "proposed",
    }.get(item.get("status"), "unknown")
    for record in item.get("changes") or []:
        path = record.get("path")
        if not isinstance(path, str) or not path:
            continue
        try:
            path = str(PurePosixPath(path).relative_to(chat.cwd))
        except ValueError:
            pass
        kind = (record.get("kind") or {}).get("type")
        action = {"update": "Edit", "add": "Add", "delete": "Delete"}.get(kind, "Change")
        moved = (record.get("kind") or {}).get("move_path")
        if isinstance(moved, str) and moved:
            path += " → " + moved
        diff = record.get("diff") or ""
        lines = diff[:262144].splitlines()
        if kind == "add":
            added, removed = len(lines), 0
        elif kind == "delete":
            added, removed = 0, len(lines)
        else:
            added = sum(line.startswith("+") and not line.startswith("+++ ") for line in lines)
            removed = sum(line.startswith("-") and not line.startswith("--- ") for line in lines)
        yield Change(chats.oneline(path, 256), action, state, added, removed, len(diff) > 262144)


@dataclass(frozen=True)
class Report:
    head: Head
    kind: str
    detail: str
    speech: str


def recent(session, job, *, single=False):
    cursor = None
    seen = set()
    for _ in range(EVENT_LIMIT // 30):
        check(session.stop)
        params = dict(threadId=job.chat.id, limit=30, sortDirection="desc", deferImages=True)
        if single:
            params.update(turnId=job.turn, deferOutput=dict(commandExecution=True, mcpToolCall=True))
        if cursor:
            params["cursor"] = cursor
        page = session.call("thread/items/list", params, 20)
        for row in page["data"][:30]:
            if single and row.get("turnId") != job.turn:
                raise RuntimeError("The server returned work from another turn.")
            if row.get("turnId") and isinstance(row.get("item"), dict):
                yield row
        cursor = page.get("nextCursor")
        if not cursor or cursor in seen:
            return
        seen.add(cursor)


def report(session, chat, kind="status"):
    if kind not in ("status", "tests", "changes"):
        raise ValueError("Select a report.")
    job = head(session, chat)
    state = job.chat.status or {
        "completed": "Completed",
        "failed": "Failed",
        "interrupted": "Stopped",
        "inProgress": "In progress",
    }.get(job.state, "No active turn")
    first = f"{name(job.chat)}. {state}."
    if kind == "status":
        summary = job.update or "No assistant update on this turn."
        return Report(job, kind, summary, first + " " + summary)
    if not job.turn:
        return Report(job, kind, "There are no saved turns.", first + " No saved turns.")
    lines = []
    try:
        if kind == "tests":
            names = 0
            runs = 0
            for entry in recent(session, job):
                failed = failed_test(entry)
                if failed is None:
                    continue
                runs += 1
                lines.append(failed.describe())
                for title in failed.names[: 3 - names]:
                    lines.append("   " + title)
                    names += 1
                if names >= 3 or runs >= 3:
                    break
            if not lines:
                lines.append("No failed test runs identified in the recent events.")
            detail = (
                "\n".join(lines)
                + "\n\nChecked up to 120 saved events. A failed test command may have stopped before running tests."
            )
        else:
            edits = []
            for entry in recent(session, job, single=True):
                for file in changes(entry["item"], job.chat):
                    edits.append(file)
                    if len(edits) > MAX_FILES:
                        break
                if len(edits) > MAX_FILES:
                    break
            lines = [change.describe() for change in edits[:MAX_FILES]] or [
                "No recorded file changes on this turn."
            ]
            if len(edits) > MAX_FILES:
                lines.append("More changes are available in the original client.")
            detail = (
                "\n\n".join(lines)
                + "\n\nLatest turn only. These are recorded edits from up to 120 events. Shell commands can change files without emitting a patch. Check the actual diff before approval."
            )
    except bridge.Rejected:
        detail = "This server does not provide the requested activity. Open the original client."
        lines = [detail]
    fresh = head(session, chat)
    if fresh.turn != job.turn or fresh.chat.model != job.chat.model:
        raise RuntimeError("The latest turn changed while checking activity. Refresh and select it again.")
    if fresh.state != job.state or fresh.chat.flags != job.chat.flags:
        raise RuntimeError("The task status changed while checking activity. Refresh to review it.")
    return Report(job, kind, detail, first + " " + " ".join(lines[:7])[:1600])
