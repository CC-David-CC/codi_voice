"""Find the source, even when recognition is paused or the words are wrong.

The latest saved project and the original track clocks are independent. No
second copy of the transcript or search history is stored.
"""

from __future__ import annotations

import bisect
import threading
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

from . import archive, audio, bookmark_names, evidence, paths, policy, projects, speakers
from .engine import check

MAX_HITS = 3000
LEAD = 6
TAIL = 18
NEAR = 12


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


@dataclass(frozen=True, slots=True)
class Passage:
    project: str
    revision: int | None
    title: str
    date: float
    quote: str = ""
    speaker: str = ""
    offset: int | None = None
    uid: str = ""
    category: str = ""
    link: dict | None = None
    at: float = 0.0
    mark: bookmark_names.Mark | None = None

    @property
    def heading(self):
        if self.mark:
            return self.mark.label or f"Bookmark {self.mark.number}"
        return self.category or self.speaker or "Transcript"

    @property
    def source(self):
        return self.link["source"] if self.link else ""

    @property
    def position(self):
        return audio.stamp(self.at) if self.link else ""

    @property
    def identity(self):
        if self.mark:
            return self.project, self.link["path"], self.mark.take, self.mark.number
        return self.project, self.uid, self.offset

    def excerpt(self):
        if not self.link:
            return None
        start = max(0, self.at - (LEAD if self.mark else 2))
        return start, self.at + TAIL - start

    def resolve(self):
        """Recheck both the WAV and cue. Never substitute a nearby line or another track."""
        if not self.link:
            return None
        path = projects.resolve_link(self.link)
        if not path:
            return None
        if self.mark:
            marks = bookmark_names.values(path.parent)
            n = self.mark.number
            if not 1 <= n <= len(marks) or marks[n - 1] != self.mark.positions:
                return None
        return path

    def locate(self, text, links):
        """Return only the still-matching line for the current text buffer."""
        if self.offset is None:
            return None
        for row in evidence.entries(text, links):
            if row["offset"] == self.offset:
                if row["id"] == self.uid and row["quote"] == self.quote:
                    end = text.find("\n", self.offset)
                    return self.offset, end if end >= 0 else len(text)
                break
        return None


@dataclass(frozen=True)
class Results:
    hits: list
    more: bool = False
    issues: int = 0


def track(link):
    return (link["path"], link["source"], link.get("take", ""))


def saved_marks(base, jobs, stop):
    cues, dates = [], {}
    issues = 0
    seen = set()
    for job in jobs:
        check(stop)
        folder = paths.RECORDINGS / job["folder"]
        tag = (folder, job["take"])
        if tag in seen:
            continue
        seen.add(tag)
        try:
            if not archive.safe(folder) or job["folder"] != folder.name:
                raise ValueError()
            info = archive.metadata(folder)
            if job["take"] and job["take"] != info.get("id"):
                raise ValueError()
            date = info.get("original_time", info.get("created"))
            if type(date) not in (int, float) or not (0 < date < 253370000000):
                date = job["created"]
            dates[str(folder)] = date
            marks, warn = bookmark_names.read(folder)
            issues += int(warn)
            if not marks:
                continue
            report = audio.recording_report(folder)
            lengths = report.lengths
            if not lengths:
                raise ValueError()
            links = {}
            for source, path in report.tracks.items():
                identity = projects.fingerprint(path)
                if not identity or info.get("originals", {}).get(source, identity) != identity:
                    issues += 1
                    continue
                links[source] = dict(source=source, path=str(path), take=job["take"], file=identity)
            for index, mark in enumerate(marks):
                if index % 128 == 0:
                    check(stop)
                if isinstance(mark.positions, dict) and not mark.positions.keys() <= links.keys():
                    issues += 1
                for source, link in links.items():
                    at = mark.when(source)
                    if at is None:
                        continue
                    if at > lengths[source] + 0.01:
                        issues += 1
                        continue
                    cues.append(replace(base, mark=mark, at=at, link=link, date=date))
        except OSError, ValueError, RecursionError:
            issues += 1
    return cues, dates, issues


def closest(index, at):
    """Check just the adjacent times, even if a user bookmarked one pause thousands of times."""
    pos = bisect.bisect_left(index, (at,))
    candidates = index[max(0, pos - 1) : pos + 1]
    if candidates:
        when, line = min(candidates, key=lambda pair: (abs(pair[0] - at), pair[0] > at))
        if abs(when - at) <= NEAR:
            return line
    return None


def passages(base, doc, marks, dates, query, only, stop):
    nearby = {track(m.link): (m.link["file"], {}, {}) for m in marks}
    linked = {link["id"]: link for link in doc["links"]}
    kinds = defaultdict(dict)
    for proof in doc["evidence"]:
        kinds[proof["offset"]][proof["category"]] = None
    lines = []
    for n, row in enumerate(evidence.entries(doc["text"], doc["links"])):
        if n % 128 == 0:
            check(stop)
        link = linked.get(row["id"])
        details = " · ".join(kinds[row["offset"]]) if row["offset"] in kinds else ""
        match = query and query in normalized(" ".join([row["speaker"], row["quote"], details]))
        key = track(link) if link else None
        if key not in nearby and (only or not match):
            continue
        date = dates.get(str(Path(link["path"]).parent), base.date) if link else base.date
        line = replace(
            base,
            link=link,
            at=speakers.seconds(row["time"]) if link else 0,
            quote=row["quote"],
            speaker=row["speaker"],
            offset=row["offset"],
            uid=row["id"],
            category=details,
            date=date,
        )
        if key in nearby:
            identity, all_rows, matching = nearby[key]
            if line.link.get("file", identity) == identity:
                all_rows[line.at] = line
                if match:
                    matching[line.at] = line
        if match and not only:
            lines.append(line)
    indices = {
        key: (sorted(group.items()), sorted(matched.items())) for key, (_, group, matched) in nearby.items()
    }
    hits = []
    by_title = bool(query and query in normalized(base.title))
    for n, mark in enumerate(marks):
        if n % 128 == 0:
            check(stop)
        group, matches = indices[track(mark.link)]
        found = closest(matches, mark.at)
        if query and not (by_title or query in normalized(mark.heading) or found):
            continue
        best = found or closest(group, mark.at)
        if best:
            mark = replace(
                mark,
                uid=best.uid,
                quote=best.quote,
                speaker=best.speaker,
                offset=best.offset,
                category=best.category,
            )
        hits.append(mark)
    # Keep the direct transcript match independently playable at its own timestamp.
    return hits + lines


def search(store, query="", *, bookmarks_only=False, stop=None, limit=MAX_HITS):
    """Scan recent projects first, retaining a bounded result window."""
    policy.require_current()
    if policy.current.shared:
        raise PermissionError()
    stop = stop or threading.Event()
    check(stop)
    query = normalized(query)
    only = bookmarks_only or not query
    jobs = defaultdict(list)
    for item in store.jobs():
        jobs[item["project"]].append(item)
    hits = []
    issues = 0
    for project in store.list(stop=stop):
        key = project["id"]
        if only and not jobs[key]:
            continue
        check(stop)
        base = Passage(key, project["latest"], project["title"], project["updated"])
        marks, dates, warnings = saved_marks(base, jobs[key], stop)
        issues += warnings
        if not marks and only:
            continue
        try:
            doc = store.read(key, base.revision)
        except projects.Unreadable:
            doc = projects.blank()
            issues += 1
        results = passages(base, doc, marks, dates, query, only, stop)
        if len(results) + len(hits) > limit:
            hits.extend(results[: limit - len(hits)])
            return Results(hits, True, issues)
        hits.extend(results)
    check(stop)
    return Results(hits, False, issues)
