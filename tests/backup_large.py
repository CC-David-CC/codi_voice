"""Size and duration test for backup. Generates non-speech PCM faster than real time."""

from __future__ import annotations

import argparse
import hashlib
import resource
import secrets
import tempfile
import threading
import time
import wave
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, evidence, paths, project_backup, projects, speakers


def digest(file):
    with file.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def run(root):
    stop = threading.Event()
    password = secrets.token_urlsafe(24)
    target = root / "sample.codi"
    with patch.object(paths, "RECORDINGS", paths.private(root / "first")):
        store = projects.Store(root / "first-db")
        key = store.new("Room and video participants")
        folder = audio.new_recording("Meeting")
        with archive.capturing(folder, [audio.MIC, audio.PLAYBACK]):
            for sample, source in enumerate((audio.MIC, audio.PLAYBACK), start=1):
                with wave.open(str(folder / (source + ".wav")), "wb") as wav:
                    wav.setparams((1, 2, audio.RATE, 14400 * audio.RATE, "NONE", ""))
                    for n in range(480):
                        wav.writeframesraw(bytes((sample, n % 128)) * audio.RATE * 30)
            paths.write_private(folder / "bookmarks.json", "[35,1800,3599,9601,14385]")
        store.attach(key, folder, {}, state="done")
        tracks = audio.recording_tracks(folder)
        hashes = {name: digest(path) for name, path in tracks.items()}
        text = "\n".join(
            f"[{speakers.stamp(when)} · Speaker {n} · {name}] We agreed to keep example number {when}."
            for when in range(0, 14400, 4)
            for n, name in enumerate(tracks, 1)
        )
        doc = projects.append_transcript(projects.blank(), text, tracks)
        store.save(key, doc, "Added recording")
        rows = list(evidence.entries(doc["text"], doc["links"]))
        doc["notes"], doc["evidence"] = evidence.reviewed(
            rows, {r["offset"]: "Decisions" for r in rows[::71]}
        )
        for revision in range(1, 5):
            doc["memo"] = f"Review {revision}"
            store.save(key, doc, "Edited notes")
        assert len(doc["links"]) == 7200
        start = time.monotonic()
        project_backup.create(store, key, target, password, stop)
        written = time.monotonic()
    with patch.object(paths, "RECORDINGS", paths.private(root / "second")):
        recipient = projects.Store(root / "second-db")
        with closing(project_backup.verify(target, password, stop)) as verified:
            opened = time.monotonic()
            imported = project_backup.restore(recipient, verified, 7, stop)
            end = time.monotonic()
        reader = projects.Store(recipient.root)
        assert len(reader.history(imported)) == 5
        copy = reader.read(imported)
        assert all(copy[k] == doc[k] for k in ("text", "memo", "notes", "evidence"))
        files = projects.tracks_for(reader.jobs(imported)[0])
        assert {label: digest(path) for label, path in files.items()} == hashes
        assert archive.bookmarks(files[audio.MIC].parent) == [35, 1800, 3599, 9601, 14385]
        for before, after in zip(doc["links"], copy["links"], strict=True):
            assert before["id"] == after["id"] and before["time"] == after["time"]
            assert projects.resolve_link(after) == files[before["source"]]
        print(
            f"Verified two full-duration WAVs, {len(copy['links'])} timestamp links, {len(copy['evidence'])} note references, 5 revisions and bookmarks."
        )
        print(
            f"Backup {target.stat().st_size} bytes, create with readback {written - start:.2f}s, unlock and verify {opened - written:.2f}s, restore {end - opened:.2f}s, peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f} MiB."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path, help="Existing test volume with at least 5 GiB free")
    folder = parser.parse_args().scratch
    with tempfile.TemporaryDirectory(dir=folder) as directory:
        project_backup.sealed.room(Path(directory), 5 * 1024**3)
        run(Path(directory))
