"""Run two independent revisions, restart and restore using an explicit synthetic QA WAV only."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
import wave
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, bookmark_names, cohere_asr, paths, projects, research
from tests.backup_large import digest
from tests.project_run import Trial


def run(source, seconds, cpu):
    if not cohere_asr.available():
        raise RuntimeError("This check needs the optional Cohere engine.")
    name = "Neural networks · course 413"
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        trial = Trial(stack, tmp, 0)
        first = trial.key
        store = trial.store
        folder = trial.folder
        path = folder / (audio.MIC + ".wav")
        with (
            archive.capturing(folder, [audio.MIC]),
            wave.open(str(source)) as src,
            wave.open(str(path), "wb") as out,
        ):
            assert (src.getframerate(), src.getnchannels(), src.getsampwidth()) == (16000, 1, 2)
            length = src.getnframes() / 16000
            duration = min(length, seconds or length)
            assert duration >= 60
            out.setparams(src.getparams())
            remaining = int(duration * 16000)
            while remaining:
                raw = src.readframes(min(remaining, 16000 * 20))
                assert raw
                out.writeframesraw(raw)
                remaining -= len(raw) // 2
            at = round(duration - min(160, duration / 4) + 0.25, 3)
            marks = sorted({0.5, *range(300, int(duration) - 1, 300), at, duration - 0.5})
            trial.controls.bookmarks = marks
            paths.write_private(folder / "bookmarks.json", json.dumps(marks))
        identities = {audio.MIC: projects.fingerprint(path)}
        original = digest(path)
        tracks = {audio.MIC: path}
        info = archive.metadata(folder)
        age = time.time() - 28 * 86400
        archive.write(folder, dict(info, created=age))
        mark = next(m for m in bookmark_names.read(folder)[0] if m.when() == at)
        bookmark_names.rename(folder, mark, name)
        doc = projects.append_transcript(
            projects.blank(), f"[{audio.stamp(at)} · Speaker 1 · Microphone] Incorrect first pass.", tracks
        )
        store.state(trial.job, "done")
        store.save(first, doc, "First pass")
        corrected = dict(
            doc,
            text=doc["text"].replace("Incorrect first pass.", "Manually corrected passage."),
            memo="Personal notes from the original only.",
        )
        store.save(first, corrected, "Correction")
        history = store.history(first)
        options = dict(meeting_engine="cohere", cpu=cpu, label_speakers=True, speaker_count=0)
        trial.key = store.reprocess(folder, info["id"], identities, "Different recognition model", options)
        trial.job = store.jobs(trial.key)[0]["id"]

        def locate(library, expected, p):
            result = research.search(library, name, bookmarks_only=True)
            assert not result.issues and len(result.hits) == expected
            for h in result.hits:
                assert h.mark.label == name and h.at == at and h.resolve() == p
                assert h.excerpt()[0] == at - 6 and abs(h.date - age) < 1
            return result.hits

        assert {h.quote for h in locate(store, 2, path)} == {"Manually corrected passage.", ""}
        print(
            "Queued",
            duration,
            "seconds.",
            len(marks),
            "bookmarks. Retrieval before recognition at",
            at,
            flush=True,
        )
        start = time.monotonic()
        trial.verify(tracks)
        elapsed = time.monotonic() - start
        [job] = store.jobs(trial.key)
        assert job["message"].startswith("Cohere Transcribe 2 " + ("CPU" if cpu else "GPU"))
        assert not any(n in job["message"] for n in ("Parakeet", "Whisper"))
        print(
            f"Transcribed, labeled and reopened in {elapsed:.2f} seconds ({duration / elapsed:.2f}×).",
            flush=True,
        )
        assert all(projects.resolve_link(link) == path for link in store.read(trial.key)["links"])
        trial.round_trip(tracks)
        with patch.object(paths, "RECORDINGS", tmp / "receiver"):
            library = projects.Store(tmp / "receiver-db")
            restored = projects.tracks_for(library.jobs()[0])[audio.MIC]
            assert restored != path and digest(restored) == original
            locate(library, 1, restored)
        assert store.history(first) == history and store.read(first) == corrected
        assert store.read(first, history[-1]["id"]) == doc
        assert digest(path) == original and archive.fingerprint(path) == identities[audio.MIC]
        assert {h.project for h in locate(store, 2, path)} == {first, trial.key}
        store.forget(trial.key)
        [remaining_hit] = locate(store, 1, path)
        assert remaining_hit.quote == "Manually corrected passage."
        print(
            "Verified original bytes, both revisions, independent notes, bookmark search after restore and removal of the second project.",
            flush=True,
        )


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("fixture", type=Path)
    cli.add_argument("--seconds", type=int)
    cli.add_argument("--cpu", action="store_true")
    opts = cli.parse_args()
    run(opts.fixture, opts.seconds, opts.cpu)
