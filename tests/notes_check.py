"""Time the installed local notes model on a generated transcript in a private library."""

import argparse
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from codi_voice import engine, evidence, note_progress, paths, projects, speakers

# Explicit English cues and counterexamples are deliberately interleaved
# with ordinary observations. This is a regression check, not a quality corpus.
TESTS = {
    0: ("We voted against changing the date for trip {}.", "Decisions"),
    33: ("I might bring the equipment for class {}.", None),
    51: ("Ava is going to send the agenda for class {} tomorrow.", "Action items"),
    85: ("I won't take the lead on project {}.", None),
    114: ("Who is going to collect the survey results from class {}?", "Open questions"),
    139: ("I will bring the cameras for activity {} on May 16.", "Action items"),
}
SUBJECTS = ("hallway", "studio", "library", "meeting room", "kitchen", "theater", "classroom")
OBSERVATIONS = (
    "There are several extra chairs near the {} for activity {}.",
    "I saw a new display by the {} for activity {}.",
    "The {} has a projector we used for event {}.",
    "This map shows the {} and the route for activity {}.",
    "The sign in the {} still has the old title for event {}.",
)


def fixture(n, root):
    words = []
    expected = {}
    for i in range(n):
        q = TESTS.get(i % 149)
        text = q[0].format(i) if q else OBSERVATIONS[i % 5].format(SUBJECTS[i % 7], i)
        at = speakers.stamp(i * 10800 // n)
        words.append(f"[{at} · Speaker {1 + i % 7} · Microphone] {text}")
        if q:
            expected[i] = q[1]
    doc = projects.append_transcript(
        projects.blank(), "\n\n".join(words), {"Microphone": root / "dummy.wav"}
    )
    return doc, {doc["links"][i]["id"]: category for i, category in expected.items()}


class Interrupted(note_progress.Progress):
    def put(self, *args):
        super().put(*args)
        if self.saved == 2:
            raise engine.Cancelled()


def run(root, turns, cpu):
    original, expected = fixture(turns, root)
    store = projects.Store(root / "library")
    key = store.new("Classroom")
    store.save(key, original)
    parts = len(list(evidence.batches(evidence.passages(original["text"], original["links"]))))
    print("Generated", turns, "timed lines in", parts, "parts.", flush=True)
    start = time.monotonic()
    for preview in (True, False):
        store = projects.Store(root / "library")
        model = engine.LocalModel()
        current = store.read(key)
        check = (Interrupted if preview else note_progress.Progress)(store, key)
        try:
            result = check.generate(
                model,
                current["text"],
                current["links"],
                threading.Event(),
                cpu,
                lambda msg: print(msg, flush=True),
            )
        except engine.Cancelled:
            assert preview and store.note_status(key) == 2 and store.read(key) == original
            print("Restarting model and reopening saved progress after two parts.", flush=True)
        else:
            assert not preview and check.reused == 2 and check.saved + check.reused == parts
            backend = model.backend
            updated = dict(original, notes=result[0], evidence=result[1])
            assert evidence.verified(updated)
            assert store.save(key, updated, "Generated notes", note_revision=check.revision)
            assert not store.note_status(key) and store.read(key) == updated
            assert len(store.history(key)) == 2
            categories = {r["uid"]: r["category"] for r in result[1]}
            counts = Counter(categories.values())
            missing = sum(cat is not None and categories.get(uid) != cat for uid, cat in expected.items())
            false = sum(
                cat is None and categories.get(uid) in ("Action items", "Decisions")
                for uid, cat in expected.items()
            )
            print("Verified", len(result[1]), "linked quotations.", counts, flush=True)
            print(
                "Elapsed",
                round(time.monotonic() - start, 2),
                "seconds.",
                backend,
                "checked",
                len(expected),
                "explicit examples. Missed",
                missing,
                "false commitments",
                false,
                flush=True,
            )
            assert not missing and not false
        finally:
            model.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--turns", type=int, default=300)
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    if not 250 <= args.turns <= 9000:
        parser.error("Use 250 to 9,000 generated turns.")
    with tempfile.TemporaryDirectory(prefix="notes-test-") as folder:
        root = Path(folder)
        with patch.object(paths, "RUN", root):
            run(root, args.turns, args.cpu)
