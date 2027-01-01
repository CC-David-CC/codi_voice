"""Move generated folders to a private freedesktop Trash and check the results."""

import os
import threading
import time
import wave
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, paths, projects, storage


def sample(mode):
    folder = audio.new_recording(mode, 1)
    with wave.open(str(folder / "Microphone.wav"), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(32000))
    old = time.time() - 86401
    archive.write(folder, dict(archive.metadata(folder), created=old - 10, finished=old, status="complete"))
    return folder


def main():
    assert os.getenv("CODI_RETENTION_QA") == "yes"
    assert Path.home() == Path("/home/tester") and not list(Path.home().iterdir())
    paths.prepare()
    store = projects.Store(reserve=True)
    ready = sample("Dictate")
    held = sample("Meeting")
    other = sample("Talk")
    extra = other / "unrelated.txt"
    extra.write_text("Keep this.")
    blocked = sample("Screen")
    unknown = sample("Chats")
    (unknown / "recording.json").write_text('{"format":1,"days":1,"finished":1}')
    store.attach(store.new(), held, {}, "paused")
    report = archive.Maintenance()
    trash = archive.trash

    def deny_one(folder):
        if folder == blocked:
            raise OSError("Trash missing")
        trash(folder)

    with patch.object(archive, "trash", deny_one):
        assert not archive.maintain(store.recover(), report=report)
    assert report == archive.Maintenance(moved=1, held=1, failed=3), report
    assert not ready.exists() and held.is_dir() and unknown.is_dir() and blocked.is_dir()
    assert extra.read_text() == "Keep this."
    files = paths.DATA.parent / "Trash/files"
    assert list(files.iterdir()) == [files / ready.name]
    assert (files / ready.name / "Microphone.wav").stat().st_size == 32044
    print("Verified private Trash. Only the eligible take moved.", report.summary())
    review = storage.scan(store, threading.Event())
    assert len(review.audio) == 4 and review.count("Held") == 1 and review.count("Check") == 2
    [overdue] = [t for t in review.audio if t.status == "Overdue"]
    storage.change(overdue, 0, store)
    try:
        storage.move(overdue, store)
    except ValueError:
        pass
    else:
        raise AssertionError("Removed a recording after the reviewed deadline changed")
    assert blocked.is_dir()
    store.change_pending(review.jobs[0], "discard")
    current = storage.scan(store, threading.Event())
    assert not current.jobs and current.count("Held") == 0
    [allowed] = [t for t in current.audio if t.status == "Overdue"]
    assert allowed.folder == held
    storage.move(allowed, store)
    assert not held.exists() and (files / held.name).is_dir()
    assert blocked.is_dir() and unknown.is_dir() and extra.read_text() == "Keep this."
    print(
        "Verified staged retention changes, a stale review refusal and discard before moving protected audio."
    )
    store.release()


if __name__ == "__main__":
    main()
