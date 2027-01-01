"""Deployment controls for Codi Voice. OS isolation is the administrator's job.

Read one root-owned policy at launch. There is no user-selectable override.
--shared only narrows capabilities. Bad configuration stops the application
before personal data, D-Bus dispatch, a sound device or an assistant is opened.
"""

from __future__ import annotations

import json
import os
import re
import stat
import syslog
from dataclasses import dataclass
from pathlib import Path

SYSTEM = Path("/etc/codi-voice/policy.json")
PROVIDERS = ("QCodex", "Codex")
CAPABILITIES = frozenset(
    {
        "microphone",
        "computer_audio",
        "hands_free",
        "voice_interrupt",
        "talk_history",
        "global_shortcut",
        "dictionary",
        "learn_words",
        "undo_paste",
        "screen",
        "control",
        "paste",
        "files",
        "terminal",
        "agent_tasks",
        "agent_activity",
        "agent_interrupt",
        "agent_reviews",
        "share_image",
    }
)
PERIODS = (0, 1, 7, 30, 90, 365)
MAX_POLICY = 16 * 1024
HOST = re.compile(r"(?:[A-Za-z0-9_][\w.-]*@)?[A-Za-z0-9_][\w.-]*", re.ASCII)


class Invalid(ValueError):
    """A malformed or untrusted system policy prevents startup."""


def valid_host(value):
    return isinstance(value, str) and 0 < len(value) <= 160 and bool(HOST.fullmatch(value))


@dataclass(frozen=True)
class Policy:
    profile: str = "personal"
    allow: frozenset[str] = CAPABILITIES
    providers: tuple[str, ...] = PROVIDERS
    hosts: tuple[str, ...] | None = None
    recording_days: int | None = None
    audit: bool = False

    @property
    def shared(self):
        return self.profile == "shared"

    @property
    def managed(self):
        return self.profile == "managed"

    def temporary(self):
        return Policy("shared", self.allow & {"microphone"}, (), (), None, self.audit)

    def permits_host(self, alias):
        return valid_host(alias) and (self.hosts is None or alias in self.hosts) and bool(self.providers)

    def retention(self, days):
        return days if self.recording_days is None else self.recording_days

    def summary(self):
        return {
            "profile": self.profile,
            "allow": sorted(self.allow),
            "providers": list(self.providers),
            "ssh_hosts": list(self.hosts) if self.hosts is not None else "user-selected",
            "recording_days": self.recording_days,
            "audit": self.audit,
        }


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("Duplicate policy key.")
        result[key] = value
    return result


def parse(raw):
    if len(raw) > MAX_POLICY:
        raise Invalid("Policy exceeds the 16 KiB limit.")
    try:
        obj = json.loads(raw, object_pairs_hook=unique)
    except (json.JSONDecodeError, UnicodeError, RecursionError, ValueError) as exc:
        raise Invalid("Use valid JSON with no duplicate keys.") from exc
    keys = {"version", "profile", "allow", "providers", "ssh_hosts", "recording_days", "audit"}
    if not isinstance(obj, dict) or set(obj) - keys:
        raise Invalid("Unknown policy field or invalid policy object.")
    if type(obj.get("version")) is not int or obj["version"] != 1:
        raise Invalid("Use policy version 1.")
    if obj.get("profile") not in ("managed", "shared"):
        raise Invalid("Select the managed or shared profile.")

    def values(name, valid):
        data = obj.get(name, [])
        if (
            not isinstance(data, list)
            or len(data) > 100
            or not all(isinstance(item, str) and valid(item) for item in data)
            or len(set(data)) != len(data)
        ):
            raise Invalid(f"Check the list of permitted values for {name}.")
        return tuple(data)

    allow = frozenset(values("allow", lambda s: s in CAPABILITIES))
    providers = values("providers", lambda s: s in PROVIDERS)
    hosts = values("ssh_hosts", valid_host)
    days = obj.get("recording_days")
    if "recording_days" in obj and (type(days) is not int or days not in PERIODS):
        raise Invalid("Choose 0, 1, 7, 30, 90 or 365 days for new microphone recordings.")
    audit = obj.get("audit", False)
    if type(audit) is not bool:
        raise Invalid("Audit must be true or false.")
    if obj["profile"] == "shared" and (allow - {"microphone"} or providers or hosts or days is not None):
        raise Invalid("Shared sessions support only optional microphone use and audit events.")
    if "microphone" not in allow and allow & {"computer_audio", "hands_free", "global_shortcut"}:
        raise Invalid("Audio capture features require microphone permission.")
    if "voice_interrupt" in allow and "hands_free" not in allow:
        raise Invalid("Voice interruption requires hands_free.")
    if "learn_words" in allow and "dictionary" not in allow:
        raise Invalid("Learning suggestions requires dictionary access.")
    if "undo_paste" in allow and "paste" not in allow:
        raise Invalid("Undoing a paste requires paste access.")
    if "screen" not in allow and allow & {"control", "share_image"}:
        raise Invalid("Click control and image sharing require screen permission.")
    if "agent_tasks" not in allow and allow & {"terminal", "share_image"}:
        raise Invalid("Terminal and image sharing require agent_tasks.")
    if allow & {"agent_interrupt", "agent_reviews"} and not {"agent_tasks", "agent_activity"} <= allow:
        raise Invalid("Interrupting or reviewing jobs requires agent_activity and agent_tasks.")
    if not providers and ("agent_tasks" in allow or "agent_activity" in allow or hosts):
        raise Invalid("Select a provider for agent features or SSH.")
    return Policy(obj["profile"], allow, providers, hosts, days, audit)


def load(file=SYSTEM, *, owner=0):
    """Open a regular file below a trusted directory without following links."""
    directory = leaf = None
    try:
        try:
            directory = os.open(file.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            return Policy()
        parent = os.fstat(directory)
        if parent.st_uid != owner or parent.st_mode & 0o022:
            raise Invalid(
                "The system policy folder must belong to root and disallow group and other writes."
            )
        try:
            leaf = os.open(
                file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory
            )
        except FileNotFoundError as e:
            raise Invalid("The policy directory exists but policy.json is missing.") from e
        info = os.fstat(leaf)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
            raise Invalid("Use a regular root-owned policy without group or other writes.")
        if info.st_size > MAX_POLICY:
            raise Invalid("Policy exceeds the 16 KiB limit.")
        raw = os.read(leaf, MAX_POLICY + 1)
        if len(raw) != info.st_size or os.fstat(leaf).st_mtime_ns != info.st_mtime_ns:
            raise Invalid("The policy changed during startup. Reopen the app.")
        return parse(raw)
    except OSError as exc:
        raise Invalid("Cannot safely read /etc/codi-voice/policy.json.") from exc
    finally:
        if leaf is not None:
            os.close(leaf)
        if directory is not None:
            os.close(directory)


current = Policy()


def initialize(shared=False):
    global current
    system = load()
    current = system.temporary() if shared else system


def allowed(feature):
    return feature in current.allow


def require(feature):
    if not allowed(feature):
        raise PermissionError("This feature is disabled by the Codi Voice policy.")


def require_provider(product):
    if product not in current.providers:
        raise PermissionError("This assistant is disabled by the Codi Voice policy.")


def audit(event, subject=""):
    """Allow only categorical metadata. Never forward paths, prompts, names or errors."""
    if not current.audit:
        return
    if event not in {
        "app_open",
        "app_close",
        "capture_start",
        "capture_stop",
        "capture_failed",
        "connect_local",
        "connect_ssh",
        "prompt",
        "terminal",
        "interrupt",
        "approve_once",
        "decline",
        "cancel_turn",
        "screen_capture",
        "click",
        "paste",
        "undo_paste",
        "export",
    }:
        raise ValueError("Invalid event type.")
    if subject not in (*PROVIDERS, "", "Dictate", "Meeting", "Talk", "Screen", "Chats", "Shared"):
        raise ValueError("Invalid event category.")
    try:
        syslog.syslog(
            syslog.LOG_INFO,
            f"codi-voice profile={current.profile} event={event} category={subject or 'app'}",
        )
    except OSError:
        # This optional event stream is best effort, never an audit trail of record.
        pass
