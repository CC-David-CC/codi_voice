"""Explicit project scope for new saved chats. Existing conversations retain their server settings."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import paths


def directory(path):
    if (
        not isinstance(path, str)
        or not path.isprintable()
        or len(path) > 1024
        or not path.startswith("/")
        or path.startswith("//")
        or ".." in PurePosixPath(path).parts
        or str(PurePosixPath(path)) != path
        or path == "/"
    ):
        raise ValueError("Choose an absolute project folder without parent references.")
    return path


@dataclass(frozen=True)
class Scope:
    base: str
    extra: tuple[str, ...] = ()
    selected: str = ""

    def __post_init__(self):
        directory(self.base)
        if not isinstance(self.extra, tuple) or len(self.extra) > 40:
            raise ValueError("Use up to 40 additional project folders.")
        for name in self.extra:
            directory(name)
        if self.selected != "":
            directory(self.selected)

    @classmethod
    def local(cls):
        return cls(str(paths.HOME / "Projects"))

    @property
    def label(self):
        return PurePosixPath(self.selected).name if self.selected else "All projects"

    @property
    def roots(self):
        if self.selected:
            return (self.selected,)
        return tuple(dict.fromkeys((self.base, *self.extra)))

    @property
    def cwd(self):
        return self.roots[0]

    def validate_local(self):
        for name in self.roots:
            path = Path(name)
            if not path.is_dir() or str(path.resolve()) != name or not os.access(path, os.W_OK | os.X_OK):
                raise ValueError(f"Choose a writable project folder. Check {name}.")

    def start(self):
        return dict(
            cwd=self.cwd,
            ephemeral=False,
            sandbox="workspace-write",
            approvalPolicy="on-request",
            runtimeWorkspaceRoots=list(self.roots),
        )

    def confirm(self, info):
        policy = info.get("sandbox") or {}
        roots = info.get("runtimeWorkspaceRoots")
        extra = policy.get("writableRoots")
        if (
            info.get("cwd") != self.cwd
            or info.get("approvalPolicy") != "on-request"
            or policy.get("type") != "workspaceWrite"
            or not isinstance(roots, list)
            or not isinstance(extra, list)
            or set(roots) != set(self.roots)
            or not set(extra) <= set(self.roots)
        ):
            raise RuntimeError(
                "The server did not confirm the selected project and permissions. No message was sent."
            )
