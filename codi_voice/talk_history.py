"""Optional local memory. Only complete, on-device Talk exchanges enter this store."""

from __future__ import annotations

import json
import os
import stat

from . import paths, policy

LIMIT = 12
MAX_BYTES = 1024 * 1024


class Memory:
    def __init__(self, enabled):
        self.active = bool(enabled and policy.allowed("talk_history"))
        self.file = paths.DATA / "talk.json"
        self.pairs = []
        self.warning = ""
        if not self.active:
            return
        try:
            with os.fdopen(os.open(self.file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
                info = os.fstat(src.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                    or info.st_size > MAX_BYTES
                ):
                    raise ValueError
                rows = json.loads(src.read(MAX_BYTES + 1))
            if (
                not isinstance(rows, list)
                or len(rows) > LIMIT
                or not all(
                    isinstance(row, list)
                    and len(row) == 2
                    and all(
                        isinstance(item, str) and item.strip() and "\0" not in item and len(item) <= 5000
                        for item in row
                    )
                    for row in rows
                )
            ):
                raise ValueError
            for row in rows:
                for item in row:
                    item.encode("utf-8")
            self.pairs = rows
        except FileNotFoundError:
            pass
        except ValueError, OSError, RecursionError:
            self.warning = "Couldn’t open saved Talk history. Use Clear to reset it."

    def restore(self):
        return [(q, "Codi", a) for q, a in self.pairs] if self.active else []

    def remember(self, question, answer):
        if not self.active or self.warning:
            return self.warning
        policy.require("talk_history")
        pairs = (self.pairs + [[question[:5000], answer[:5000]]])[-LIMIT:]
        try:
            data = json.dumps(pairs, ensure_ascii=False)
            if len(data.encode("utf-8")) > MAX_BYTES:
                raise ValueError
            paths.write_private(self.file, data)
            self.pairs = pairs
            return ""
        except ValueError, OSError:
            return "Couldn’t save this answer. Check free space and Talk history."

    def clear(self):
        if not self.active:
            return ""
        policy.require("talk_history")
        try:
            self.file.unlink(missing_ok=True)
            self.pairs.clear()
            self.warning = ""
        except OSError:
            self.warning = "Couldn’t remove saved Talk history. Check file access."
        return self.warning
