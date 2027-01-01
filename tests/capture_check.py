"""Real-time endurance check using only the private devices from check-audio.sh."""

import argparse
import os
import subprocess
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from codi_voice import audio, engine, speakers


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=8)
    parser.add_argument(
        "--auto-stop",
        action="store_true",
        help="Require Codi to stop the recorder at the specified time limit",
    )
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--playback-fixture", type=Path, help="Use a different signal for computer sound")
    parser.add_argument(
        "--project",
        action="store_true",
        help="Verify bookmarks, a worker restart, persisted evidence links and reload",
    )
    parser.add_argument(
        "--auto-count", action="store_true", help="Check the automatically detected number of voices."
    )
    parser.add_argument(
        "--backup", action="store_true", help="Verify an encrypted round trip to a separate library."
    )
    parser.add_argument(
        "--pause", type=int, default=0, metavar="SECONDS", help="Exercise one pause during capture."
    )
    parser.add_argument("--mic-only", action="store_true", help="Use only the simulated room microphone.")
    parser.add_argument(
        "--transcribe",
        type=int,
        metavar="COUNT",
        help="Check the speech pipeline with this number of synthetic voices.",
    )
    args = parser.parse_args()
    if not 6 <= args.seconds <= audio.MEETING_LIMIT or (
        args.seconds == audio.MEETING_LIMIT and not args.auto_stop
    ):
        parser.error(
            "Test duration must be between 6 seconds and four hours. Use --auto-stop at four hours."
        )
    if args.transcribe is not None and not 1 <= args.transcribe <= audio.MAX_SPEAKERS:
        parser.error("Select an expected speaker count between 1 and 20.")
    if args.project and args.transcribe is None:
        parser.error("Choose --transcribe COUNT with --project")
    if (args.backup or args.auto_count or args.pause) and not args.project:
        parser.error("Choose --project for automatic counting, backups or a pause")
    if args.pause and (args.seconds < 20 or not 2 <= args.pause <= 120):
        parser.error("Use a 2–120 second pause and at least 20 seconds of capture.")
    assert os.environ["PULSE_SERVER"].startswith("unix:/tmp/codi-audio.")
    assert subprocess.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_input.monitor"
    assert subprocess.check_output(["pactl", "get-default-sink"], text=True).strip() == "qa_output"
    with tempfile.TemporaryDirectory(prefix="capture-check-") as tmp, ExitStack() as stack:
        if args.auto_stop and args.seconds < audio.MEETING_LIMIT:
            stack.enter_context(patch.object(audio, "MEETING_LIMIT", args.seconds))
        deadline = args.seconds + args.pause + (8 if args.auto_stop else 0)
        notices = []
        sample = Path(tmp) / "sample.wav"
        if args.project:
            from tests.project_run import Trial

            trial = Trial(stack, tmp, 0 if args.auto_count else args.transcribe)
            tmp = trial.folder
        if args.fixture:
            source = args.fixture
        else:
            source = sample
            engine.Speaker().synthesize("The classroom doors will open on Monday at noon.", source)
        with wave.open(str(source)) as f:
            data = audio.read_pcm(f, 90)
        assert audio.level(data) > 0.01
        secondary = data
        if args.playback_fixture:
            with wave.open(str(args.playback_fixture)) as f:
                secondary = audio.read_pcm(f, 90)
                assert audio.level(secondary) > 0.01
        stop, done = threading.Event(), threading.Event()
        start = time.monotonic()
        devices = {audio.MIC: "qa_input.monitor"}
        if not args.mic_only:
            devices[audio.PLAYBACK] = "qa_output.monitor"
        levels = dict.fromkeys(devices, 0.0)

        def readings(_, peaks):
            for key, peak in peaks.items():
                levels[key] = max(levels[key], peak)

        print("Started virtual capture for", args.seconds, "seconds on", list(devices), flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            recording = pool.submit(
                audio.capture,
                tmp,
                devices,
                done,
                stop,
                readings,
                meeting=True,
                controls=trial.controls if args.project else None,
                notify=notices.append,
            )

            def feed(sink):
                signal = secondary if sink == "qa_output" else data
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
                            for k in range(0, len(signal), 32000):
                                if done.is_set():
                                    break
                                p.stdin.write(signal[k : k + 32000])
                    finally:
                        engine.terminate(p)

            feeds = [pool.submit(feed, name.removesuffix(".monitor")) for name in devices.values()]
            next_report = 5
            break_done = False
            try:
                while not recording.done():
                    elapsed = time.monotonic() - start
                    if elapsed >= deadline:
                        break
                    if args.pause and not break_done and elapsed >= args.seconds / 3:
                        trial.controls.paused.set()
                        try:
                            done.wait(0.5)
                            before = trial.controls.positions.copy()
                            done.wait(args.pause - 0.5)
                            assert before and before == trial.controls.positions
                            print("Paused all tracks for", args.pause, "seconds at", before, flush=True)
                        finally:
                            trial.controls.paused.clear()
                        break_done = True
                        continue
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
                        if args.project:
                            trial.mark()
                        assert min(saved) >= elapsed - (args.pause if break_done else 0) - 6
                        next_report = (int(elapsed) // 300 + 1) * 300
                    done.wait(min(1, deadline - elapsed))
            finally:
                done.set()
            tracks = recording.result(timeout=10)
            for task in feeds:
                try:
                    task.result(timeout=8)
                except BrokenPipeError:
                    pass
        if args.auto_stop:
            assert any("time limit" in message for message in notices), notices
            print("Automatic stop verified at", args.seconds, "seconds.", flush=True)
        assert not args.pause or break_done
        assert set(tracks) == set(devices)
        assert all(value > 0.05 for value in levels.values())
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
        print("Timed capture, independent meters, checkpoints and playable WAVs passed", flush=True)
        if args.transcribe is not None:
            started = time.monotonic()
            result = (
                trial.verify(tracks)
                if args.project
                else audio.recognize(
                    tracks,
                    stop,
                    lambda _: None,
                    meeting=True,
                    label_speakers=True,
                    speaker_count=args.transcribe,
                )
            )
            people = speakers.people(result)
            count = sum(p.source == audio.MIC for p in people.values())
            print(
                "Processed in",
                round(time.monotonic() - started, 2),
                "seconds.",
                count,
                "microphone labels.",
                result.count("\n\n") + 1,
                "lines.",
                flush=True,
            )
            if args.backup:
                trial.round_trip(tracks)
            assert count == args.transcribe
            assert all(f" · {key}]" in result for key in devices)


if __name__ == "__main__":
    main()
