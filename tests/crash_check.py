"""Exit during an isolated two-track recording. The parent verifies recovery and privacy."""

import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from unittest.mock import patch

from codi_voice import archive, audio, paths, projects, wave_io
from tests.device_check import pactl, streams


def capture(root):
    store = projects.Store(root / "meetings", reserve=True)
    key = store.new("Crash test")
    store.save(key, dict(projects.blank(), memo="Before capture."))
    folder = audio.new_recording("Meeting", 7)
    store.attach(key, folder, {}, "recording")
    controls = audio.Controls()

    def tick(_, levels):
        if controls.position >= 1.1 and not controls.bookmarks:
            controls.bookmark()
        # Exit between the 6 and 8 s header checkpoints. No finally blocks run.
        if 6.8 <= time.monotonic() - begin <= 7.8 and controls.position >= 4:
            assert set(levels) == {audio.MIC, audio.PLAYBACK}
            os._exit(71)
        if time.monotonic() - begin > 10:
            raise AssertionError("Virtual input did not advance")

    devices = audio.inputs(True, "qa_speech", "qa_output")
    begin = time.monotonic()
    audio.capture(
        folder, devices, threading.Event(), threading.Event(), tick, meeting=True, controls=controls
    )


def recover(root):
    [folder] = list(paths.RECORDINGS.iterdir())
    assert archive.metadata(folder)["status"] == "starting"
    assert (folder / ".capturing").is_file()
    tracks = audio.recording_tracks(folder)
    assert set(tracks) == {audio.MIC, audio.PLAYBACK}
    before = {}
    for name, path in tracks.items():
        with wave.open(str(path), "rb") as wav:
            before[name] = wav.getnframes()
    deadlines = time.monotonic() + 4
    while streams("source-outputs") and time.monotonic() < deadlines:
        time.sleep(0.1)
    assert not streams("source-outputs"), "Capture helper survived the recorder"
    with patch.object(audio.sp, "Popen") as spawn:
        store = projects.Store(root / "meetings", reserve=True)
        assert archive.maintain(store.recover()) == [folder]
        assert archive.maintain(store.recover()) == []
        assert store.jobs()[0]["state"] == "saved"
        assert store.read(store.active())["memo"] == "Before capture."
        assert archive.metadata(folder)["status"] == "recovered"
        assert not (folder / ".capturing").exists()
        [mark] = archive.bookmarks(folder)
        assert mark >= 1.1
        for name, path in tracks.items():
            [mark] = archive.bookmarks(folder, name)
            with wave_io.decoded(path) as wav:
                after = wav.getnframes()
                assert after > before[name] > mark * audio.RATE
                assert path.stat().st_size == 44 + after * 2
                assert len(wav.readframes(after)) == after * 2
                print(
                    f"{name} recovered {after / audio.RATE:.2f} seconds including {(after - before[name]) / audio.RATE:.2f} beyond the checkpoint."
                )
        store.release()
        spawn.assert_not_called()
    assert not streams("source-outputs")
    print("Recovered two WAVs, the bookmark and the original project without reopening the microphone.")


def main():
    assert os.environ.get("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.")
    assert pactl("get-default-source") == "qa_input.monitor" and pactl("get-default-sink") == "qa_output"
    if len(sys.argv) > 1:
        root = Path(sys.argv[1])
        assert (
            root.parent == Path("/tmp") and root.name.startswith("codi-crash-") and not list(root.iterdir())
        )
        paths.RECORDINGS = paths.private(root / "recordings")
        capture(root)
    else:
        with tempfile.TemporaryDirectory(prefix="codi-crash-", dir="/tmp") as tmp:
            root = Path(tmp)
            result = subprocess.run([sys.executable, "-um", "tests.crash_check", tmp], timeout=24)
            assert result.returncode == 71, result.returncode
            paths.RECORDINGS = root / "recordings"
            recover(root)


if __name__ == "__main__":
    main()
