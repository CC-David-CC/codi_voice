"""Decode an individual app-server prompt without granting session-wide rights."""

from __future__ import annotations

import json
from dataclasses import dataclass

from . import chats

COMMAND = "item/commandExecution/requestApproval"
PATCH = "item/fileChange/requestApproval"
APPROVALS = {COMMAND, PATCH}
PROMPTS = APPROVALS | {
    "item/permissions/requestApproval",
    "item/tool/requestUserInput",
    "mcpServer/elicitation/request",
}
IDENTITY = {"threadId", "turnId", "itemId", "startedAtMs", "reason"}
COMMAND_FIELDS = IDENTITY | {
    "kind",
    "environmentId",
    "approvalId",
    "command",
    "cwd",
    "commandActions",
    "networkApprovalContext",
    "additionalPermissions",
    "proposedExecpolicyAmendment",
    "proposedNetworkPolicyAmendments",
    "availableDecisions",
}
MAX_DISPLAY = 96 * 1024


@dataclass(frozen=True, eq=False)
class Request:
    """A particular notification, unique even when another socket reuses the RPC ID."""

    chat: chats.Chat
    turn: str
    rpc: int | str
    item: str
    label: str
    details: str
    refusal: str
    supported: bool


def valid_id(value):
    return isinstance(value, str) and 0 < len(value) <= 240 and value.isprintable()


def valid_rpc(value):
    return type(value) is int or valid_id(value)


def field(value, *, multiline=False, limit=4096):
    if not isinstance(value, str) or not value or len(value) > limit:
        raise ValueError("Missing or oversized field.")
    if not (value.replace("\n", "") if multiline else value).isprintable():
        raise ValueError("Text contains hidden controls.")
    return value


def path(value):
    value = field(value)
    if not value.startswith("/") or value.startswith("//") or ".." in value.split("/"):
        raise ValueError("Unclear working directory.")
    return value


def command(params, item):
    if set(params) - COMMAND_FIELDS or params.get("kind", "command") != "command":
        raise ValueError("Unknown action or command fields.")
    if (
        params.get("environmentId") not in ("local", None)
        or params.get("additionalPermissions") is not None
        or params.get("networkApprovalContext") is not None
        or params.get("proposedNetworkPolicyAmendments")
        or item.get("pluginId") is not None
        or item.get("scriptPath") is not None
        or item.get("source") != "agent"
        or item.get("type") != "commandExecution"
    ):
        raise ValueError("This prompt includes another environment, tool or permission.")
    cwd = path(params.get("cwd"))
    body = field(params.get("command"), multiline=True, limit=16384)
    if cwd != item.get("cwd") or body != item.get("command"):
        raise ValueError("Command or folder does not match the original item.")
    if params.get("approvalId") is not None:
        raise ValueError("A retry or nested request needs the native client.")
    return f"Working directory\n{cwd}\n\nCommand\n{body}"


def patch(params, item):
    if set(params) - (IDENTITY | {"grantRoot"}) or params.get("grantRoot") is not None:
        raise ValueError("The request includes another permission.")
    changes = item.get("changes")
    if item.get("type") != "fileChange" or not isinstance(changes, list) or not 1 <= len(changes) <= 50:
        raise ValueError("A complete file list is unavailable.")
    lines = []
    size = 0
    for i, entry in enumerate(changes, start=1):
        if not isinstance(entry, dict) or set(entry) != {"kind", "path", "diff"}:
            raise ValueError("Incomplete change.")
        kind = entry["kind"]
        if not isinstance(kind, dict) or set(kind) - {"type", "move_path"}:
            raise ValueError("Unknown file operation.")
        title = {"add": "Create", "delete": "Delete", "update": "Update"}.get(kind.get("type"))
        if not title:
            raise ValueError("Unhandled file operation.")
        target = path(entry["path"])
        moved = kind.get("move_path")
        if moved is not None:
            if title != "Update":
                raise ValueError("Unexpected file move.")
            target += "\nMove to " + path(moved)
        diff = field(entry["diff"], multiline=True, limit=MAX_DISPLAY)
        if title == "Update" and not any(line.startswith("@@ ") for line in diff.splitlines()):
            raise ValueError("Missing patch context.")
        size += len(diff) + len(target)
        if size > MAX_DISPLAY:
            raise ValueError("The change is too large to show completely.")
        # Prefix every content line so a proposed edit cannot impersonate a file heading.
        lines.append(f"{i} of {len(changes)}   {title}\n{target}\n\n│ " + diff.replace("\n", "\n│ "))
    return "\n\n".join(lines)


def describe(receipt, event, item):
    """Offer accept only with complete, matching, single-operation evidence."""
    params = event["params"]
    chat = receipt.chat
    kind = event["method"]
    if (
        receipt.steered
        or kind not in APPROVALS
        or not valid_rpc(event.get("id"))
        or params.get("threadId") != chat.id
        or params.get("turnId") != receipt.turn
        or not valid_id(params.get("itemId"))
    ):
        raise ValueError("The request is outside this turn.")
    decisions = params.get("availableDecisions")
    if decisions is None:
        decisions = ["accept", "decline"]
    if not isinstance(decisions, list):
        decisions = []
    refusal = "decline" if "decline" in decisions else "cancel" if "cancel" in decisions else ""
    try:
        path(chat.cwd)
        if chat.child or chat.archived or not valid_id(receipt.turn):
            raise ValueError("This chat cannot approve an action here.")
        if not item or item.get("id") != params["itemId"] or item.get("status") != "inProgress":
            raise ValueError("The original action is missing or already finished.")
        if "accept" not in decisions:
            raise ValueError("The server has no one-time approval option.")
        details = command(params, item) if kind == COMMAND else patch(params, item)
        reason = params.get("reason")
        if reason:
            details = "Agent’s reason\n" + json.dumps(field(reason, multiline=True)) + "\n\n" + details
        if len(details) > MAX_DISPLAY:
            raise ValueError("The request is too large to show completely.")
        supported = True
    except TypeError, ValueError, KeyError:
        details = (
            "Codi cannot verify the complete command or file changes for this request. "
            "Use the original client if available, decline here if offered or interrupt the turn."
        )
        supported = False
    return Request(
        chat,
        receipt.turn,
        event["id"],
        params["itemId"],
        "Command" if kind == COMMAND else "File changes",
        details,
        refusal,
        supported,
    )
