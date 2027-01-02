"""Check saved audio against actual PCM from an isolated output monitor."""

import os
import random
import subprocess
import tempfile
import threading
import time
import wave
from array import array
from pathlib import Path

from codi_voice import audio, paths


def check_seek(folder):
    """Listen on the virtual output and compare every sample with the saved range."""
    if not os.getenv("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.") and not (
        paths.PCM == Path("/app/codi-pcm")
        and os.getenv("HOME") == "/home/tester"
        and not Path("/dev/snd").exists()
    ):
        raise RuntimeError("Use the private test sound server.")
    rate = 16000
    rng = random.Random(28)
    pcm = array("h", (rng.randint(-2048, 2047) for _ in range(rate * 5))).tobytes()
    clip = folder / "markers.wav"
    with wave.open(str(clip), "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "pcm"))
        f.writeframes(pcm)

    with tempfile.TemporaryFile(dir=folder) as sink:
        fd = sink.fileno()
        monitor = subprocess.Popen(
            [paths.PCM, "record", "qa_output.monitor", str(rate), "1", audio.PLAYBACK],
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.DEVNULL,
        )

        def wait_for(check):
            deadline = time.monotonic() + 6
            while not check():
                if monitor.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError("Monitor did not receive the expected audio")
                time.sleep(0.03)

        try:
            wait_for(lambda: os.fstat(fd).st_size >= rate)
            for position in (0.0, 1.001, 2.42, 4.65):
                start = round(position * rate)
                expected = pcm[start * 2 : (start + rate // 2) * 2]
                before = os.fstat(fd).st_size
                played = []
                audio.play(
                    clip, position, threading.Event(), played.append, seconds=0.5, device="qa_output"
                )
                wait_for(lambda data=expected, offset=before: data in os.pread(fd, rate * 6, offset))
                assert played[-1] == (start + len(expected) // 2) / rate
        finally:
            audio.terminate(monitor)
    print(
        "Matched every output sample for four seeks, including a millisecond bookmark and a truncated final clip."
    )


if __name__ == "__main__":
    # The PipeWire fixture mounts this script alongside the transport.
    paths.PCM = Path("/app/codi-pcm")
    with tempfile.TemporaryDirectory() as folder:
        check_seek(Path(folder))
