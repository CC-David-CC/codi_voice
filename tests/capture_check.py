"""Real-time endurance check using only the private devices from check-audio.sh."""

import argparse
import os
import subprocess
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from codi_voice import audio, engine


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=8)
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    if not 6 <= args.seconds < audio.MEETING_LIMIT:
        parser.error("Test duration must be 6 seconds or longer and below the meeting limit.")
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    assert subprocess.check_output(["pactl", "get-default-sink"], text=True).strip() == "qa_output"
    with tempfile.TemporaryDirectory(prefix="capture-check-") as tmp:
        if args.fixture:
            source = args.fixture
        else:
            source = Path(tmp) / "sample.wav"
            engine.Speaker().synthesize("The classroom doors will open on Monday at noon.", source)
        with wave.open(str(source)) as f:
            data = audio.read_pcm(f, 90)
        assert audio.level(data) > 0.01
        stop, done = threading.Event(), threading.Event()
        start = time.monotonic()
        devices = {audio.MIC: "qa_input.monitor", audio.PLAYBACK: "qa_output.monitor"}
        print("Started virtual two-track capture for", args.seconds, "seconds", flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            recording = pool.submit(audio.capture, tmp, devices, done, stop, lambda *_: None, meeting=True)

            def feed(sink):
                args = [
                    "paplay",
                    "--raw",
                    "--format=s16le",
                    "--channels=1",
                    "--rate=16000",
                    "--latency-msec=120",
                    "-d",
                    sink,
                ]
                with subprocess.Popen(args, stdin=subprocess.PIPE) as p:
                    try:
                        while not done.is_set():
                            for k in range(0, len(data), 32000):
                                if done.is_set():
                                    break
                                p.stdin.write(data[k : k + 32000])
                    finally:
                        engine.terminate(p)

            feeds = [pool.submit(feed, name) for name in ("qa_input", "qa_output")]
            next_report = 5
            try:
                while not recording.done():
                    elapsed = time.monotonic() - start
                    if elapsed >= args.seconds:
                        break
                    for task in feeds:
                        if task.done():
                            task.result()
                            raise RuntimeError("Audio generator stopped early.")
                    if elapsed >= next_report:
                        saved = []
                        for key in devices:
                            with wave.open(str(Path(tmp) / (key + ".wav"))) as test:
                                saved.append(round(test.getnframes() / test.getframerate(), 2))
                        print("Elapsed", round(elapsed, 1), "playable seconds", saved, flush=True)
                        assert min(saved) >= elapsed - 6
                        next_report = (int(elapsed) // 300 + 1) * 300
                    done.wait(min(1, args.seconds - elapsed))
            finally:
                done.set()
            tracks = recording.result(timeout=10)
            for task in feeds:
                try:
                    task.result(timeout=8)
                except BrokenPipeError:
                    pass
        assert set(tracks) == set(devices)
        for key, path in tracks.items():
            with wave.open(str(path)) as f:
                duration = f.getnframes() / f.getframerate()
                print(key, "duration", round(duration, 2), "bytes", path.stat().st_size, flush=True)
                assert abs(duration - args.seconds) < max(2, args.seconds * 0.0008)
                assert path.stat().st_mode & 0o077 == 0
                assert path.stat().st_size == f.getnframes() * 2 + 44
                for position in [0, duration / 2 - 2, duration - 5]:
                    f.setpos(max(0, int(position * f.getframerate())))
                    assert audio.level(audio.read_pcm(f, 5)) > 0.001
        print("Two-track timed capture, ongoing checkpoints and playable WAVs passed", flush=True)


if __name__ == "__main__":
    main()
