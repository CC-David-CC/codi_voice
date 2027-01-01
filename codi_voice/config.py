"""Bounded reads and reviewed replacement of personal JSON files."""

from __future__ import annotations

import json
import os
import secrets
import stat
from pathlib import Path

from . import paths


def unique(fields):
    data = dict(fields)
    if len(data) != len(fields):
        raise ValueError("Duplicate field.")
    return data


def invalid(value):
    raise ValueError("Invalid numeric value.")


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def read(file, limit, *, private=False):
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(file, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_size > limit
            or (private and info.st_mode & 0o077)
        ):
            raise ValueError("Check file ownership, type, permissions and size.")
        data = stream.read(limit + 1)
        current = os.fstat(stream.fileno())
        if len(data) != info.st_size or info.st_ctime_ns != current.st_ctime_ns:
            raise ValueError("This file changed during loading.")
        return data


class Document:
    """Compare with what the user opened. Preserve the original bytes on repair."""

    def __init__(self, file: Path, limit: int):
        self.file = file
        self.limit = limit
        self.raw = None
        self.blocked = self.repair = False
        try:
            self.raw = self.read()
        except OSError, ValueError:
            self.blocked = True

    def read(self):
        try:
            return read(self.file, self.limit)
        except FileNotFoundError:
            return None

    def load(self):
        if self.blocked:
            raise ValueError("Check permissions or restore the original file.")
        return {} if self.raw is None else parse(self.raw)

    def save(self, value, *, indent=None):
        if self.blocked:
            raise ValueError(
                "Check file access and size, then reopen Codi. The original file is unchanged."
            )
        data = (json.dumps(value, indent=indent, ensure_ascii=False, allow_nan=False) + "\n").encode(
            "utf-8"
        )
        if len(data) > self.limit:
            raise ValueError("This configuration is too large. Use fewer entries.")
        if self.raw != self.read():
            raise ValueError("This file changed. Reopen Codi to review it before saving.")
        if self.repair and self.raw is not None:
            backup = self.file.with_name(f"{self.file.stem}-unreadable-{secrets.token_hex(8)}.json")
            paths.write_private(backup, self.raw)
        paths.write_private(self.file, data)
        self.raw = data
        self.repair = False
