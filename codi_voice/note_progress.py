"""Resume extractive notes only for the exact saved revision and source batch."""

from __future__ import annotations

import hashlib
import json
import sqlite3

from . import evidence, paths, projects

# Change this together with changes to note selection or the local model.
FORMAT = 1
CHANGED = "This meeting changed. Reopen it before making notes."


def digest(revision, index, part, selections):
    record = [FORMAT, paths.MODEL.name, revision, index, part, selections]
    data = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()


class Progress:
    """Persist just indices and categories, never a second copy of the speech."""

    def __init__(self, store, key):
        self.store, self.key = store, key
        with store.session() as db:
            row = db.execute("SELECT latest FROM projects WHERE id=?", (key,)).fetchone()
        if not row or not row[0]:
            raise ValueError(CHANGED)
        self.revision = row[0]
        self.reused = 0
        self.saved = 0

    def get(self, index, part):
        with self.store.session() as db:
            row = db.execute(
                """SELECT signature,data FROM note_progress
                WHERE project=? AND revision=? AND part=? AND length(data)<=65536""",
                (self.key, self.revision, index),
            ).fetchone()
        if not row:
            return None
        try:
            selections = projects.unpack(row[1])
            if not isinstance(selections, list) or len(selections) > len(part):
                return None
            result = []
            previous = -1
            for entry in selections:
                if not isinstance(entry, list) or len(entry) != 2:
                    return None
                position, section = entry
                if (
                    type(position) is not int
                    or not previous < position < len(part)
                    or section not in evidence.SECTIONS
                ):
                    return None
                previous = position
                result.append((section, part[position]))
            if digest(self.revision, index, part, selections) != row[0]:
                return None
        except projects.Unreadable, TypeError, ValueError, RecursionError:
            return None
        self.reused += 1
        return result

    def put(self, index, part, result):
        positions = {id(item): i for i, item in enumerate(part)}
        selections = [[positions[id(item)], section] for section, item in result]
        signature = digest(self.revision, index, part, selections)
        encoded = projects.pack(selections)
        with self.store.session() as db:
            if not db.execute(
                """INSERT OR REPLACE INTO note_progress(project,revision,part,signature,data)
                SELECT id,latest,?,?,? FROM projects WHERE id=? AND latest=?""",
                (index, signature, encoded, self.key, self.revision),
            ).rowcount:
                raise ValueError(CHANGED)
        self.saved += 1

    def discard(self):
        with self.store.session() as db:
            db.execute(
                "DELETE FROM note_progress WHERE project=? AND revision=?", (self.key, self.revision)
            )

    def generate(self, model, text, links, stop, cpu=False, progress=None):
        try:
            return evidence.generate(model, text, links, stop, cpu, progress, checkpoint=self)
        except (OSError, sqlite3.Error) as exc:
            raise RuntimeError("Could not save note progress. Check storage and try again.") from exc
