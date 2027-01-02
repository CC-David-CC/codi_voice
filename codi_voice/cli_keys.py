"""Recognize a single local foreground Codex session in an Xfce Terminal window.

Window titles and shell command text are not evidence. Match VTE's WINDOWID to
one direct terminal session and follow its foreground process group. Unfamiliar
installations, multiple tabs, pipes and remote shells get plain paste only.
"""

from __future__ import annotations

import os
import re
import termios
from dataclasses import dataclass
from pathlib import Path

from . import paths, policy


@dataclass(frozen=True)
class Session:
    product: str
    pid: int
    started: int
    tty: int
    group: int
    terminal_started: int

    def permitted(self, key):
        return (
            key in ("Enter", "Ctrl+C")
            and not policy.current.shared
            and self.product in policy.current.providers
            and all(policy.allowed(p) for p in ("paste", "terminal", "agent_tasks", "control"))
            and (key != "Ctrl+C" or policy.allowed("agent_interrupt"))
        )


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    group: int
    session: int
    tty: int
    foreground: int
    started: int

    @property
    def root(self):
        return Path("/proc") / str(self.pid)

    @classmethod
    def read(cls, pid):
        root = Path("/proc") / str(pid)
        if pid < 1 or root.stat().st_uid != os.getuid():
            raise ValueError("Unavailable process")
        # The command between parentheses may itself contain spaces and ')'.
        fields = (root / "stat").read_bytes().rsplit(b")", 1)[1].split()
        return cls(pid, *(int(fields[k]) for k in (1, 2, 3, 4, 5, 19)))

    def children(self):
        seen = set()
        for item in (self.root / "task").glob("*/children"):
            try:
                seen.update(int(value) for value in item.read_bytes().split())
            except FileNotFoundError:
                continue
        if len(seen) > 64:
            raise ValueError("Too many possible sessions")
        for pid in seen:
            try:
                proc = Process.read(pid)
            except FileNotFoundError:
                continue
            if proc.parent == self.pid:
                yield proc

    def owns(self, xid):
        if self.tty <= 0 or self.session != self.pid:
            return False
        # Consult only VTE's window identifier. Never cache the environment.
        with (self.root / "environ").open("rb") as stream:
            return f"WINDOWID={xid}".encode() in stream.read(262144).split(b"\0")[:-1]

    def interactive(self):
        device = os.readlink(self.root / "fd/0")
        if not re.fullmatch(r"/dev/pts/\d+", device) or os.readlink(self.root / "fd/1") != device:
            return False
        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_NOFOLLOW)
        try:
            return os.fstat(fd).st_rdev == self.tty and not termios.tcgetattr(fd)[3] & (
                termios.ECHO | termios.ICANON | termios.ISIG
            )
        finally:
            os.close(fd)


def product(exe):
    """Only recognize known installed runtime paths, never a title or process name."""
    try:
        relative = exe.relative_to(paths.HOME / ".local").as_posix()
    except ValueError:
        return None
    if re.fullmatch(r"share/codex/versions/[^/]+/bin/codex", relative):
        return "Codex"
    if re.fullmatch(r"opt/(?:ksu-cli/versions/[0-9a-f]{64}|qcodex-ally-pilot/v\d+)/bin/codex", relative):
        return "QCodex"
    return None


def foreground(target):
    if (
        not target
        or target.app.casefold() != "xfce4-terminal"
        or not target.owner.isdecimal()
        or not policy.allowed("paste")
        or not policy.allowed("terminal")
    ):
        return None
    try:
        terminal = Process.read(int(target.owner))
        if (terminal.root / "exe").readlink() != Path("/usr/bin/xfce4-terminal"):
            return None
        sessions = [p for p in terminal.children() if p.owns(target.xid)]
        if len(sessions) != 1:
            return None
        shell = sessions[0]
        proc = Process.read(shell.foreground)
        for _ in range(6):
            if (
                proc.tty != shell.tty
                or proc.session != shell.session
                or proc.group != shell.foreground
                or proc.foreground != shell.foreground
            ):
                return None
            name = product((proc.root / "exe").readlink())
            if name:
                if (
                    proc.interactive()
                    and proc == Process.read(proc.pid)
                    and shell == Process.read(shell.pid)
                ):
                    return Session(name, proc.pid, proc.started, proc.tty, proc.group, terminal.started)
                return None
            # The signed QCodex launcher can chain several waiting wrappers.
            children = [p for p in proc.children() if p.group == shell.foreground]
            if len(children) != 1:
                return None
            proc = children[0]
    except OSError, ValueError, IndexError, termios.error:
        return None
    return None
