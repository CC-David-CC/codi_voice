"""Drop and re-create a selected virtual headset. Never touch a host sound server."""

import json
import os
import subprocess
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from codi_voice import audio, paths
from tests.playback_check import check_seek


def pactl(*args):
    return subprocess.check_output(["pactl", *args], text=True, timeout=5).strip()


def streams(kind):
    return [
        o
        for o in json.loads(pactl("-f", "json", "list", kind))
        if o.get("properties", {}).get("application.name") == "Codi Voice"
    ]


def attach():
    sink = pactl("load-module", "module-null-sink", "sink_name=qa_headset", "channels=1", "rate=16000")
    mic = pactl(
        "load-module",
        "module-remap-source",
        "source_name=qa_headset_mic",
        "master=qa_headset.monitor",
        "channels=1",
    )
    return mic, sink


def unplug(modules):
    for module in modules:
        pactl("unload-module", module)


def check(folder):
    modules = attach()
    played = threading.Event()
    ready = threading.Event()
    ended = threading.Event()
    stop = threading.Event()
    warnings = []
    location = audio.new_recording("Meeting")
    clip = folder / "silence.wav"
    with wave.open(str(clip), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "pcm"))
        out.writeframes(b"\0" * 32000 * 20)
    selected = audio.inputs(True, "qa_headset_mic", "qa_output")
    with ThreadPoolExecutor(3) as pool:
        capture = pool.submit(
            audio.capture,
            location,
            selected,
            ended,
            stop,
            lambda t, v: ready.set(),
            meeting=True,
            notify=warnings.append,
        )
        play = pool.submit(audio.play, clip, 0, stop, lambda _: played.set(), device="qa_headset")
        try:
            assert ready.wait(6) and played.wait(6)
            assert len(streams("source-outputs")) == 2 and len(streams("sink-inputs")) == 1
            unplug(modules)
            try:
                play.result(timeout=3)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Playback followed the fallback route")
            time.sleep(0.55)
            assert not capture.done()
            assert len(streams("source-outputs")) == 1 and streams("sink-inputs") == []
            assert len(warnings) == 1 and "Microphone" in warnings[0]
            ended.set()
            tracks = capture.result(timeout=3)
            durations = {}
            for name, path in tracks.items():
                with wave.open(str(path), "rb") as f:
                    durations[name] = round(f.getnframes() / 16000, 3)
            print("Durations after unplug", durations)
            report = audio.recording_report(location)
            assert report.tracks == tracks and "Microphone disconnected at" in report.warning
            print("Saved warning", report.warning)
            assert durations[audio.PLAYBACK] - durations[audio.MIC] > 0.28
            assert durations[audio.MIC] > 0
            assert not streams("source-outputs")
            status = []
            task = pool.submit(audio.inputs, False, "qa_headset_mic", stop=stop, notify=status.append)
            device = pool.submit(audio.output_name, "qa_headset", stop, status.append)
            time.sleep(0.38)
            assert not task.done() and not device.done() and len(status) == 2
            modules = attach()
            assert task.result(timeout=4) == {audio.MIC: "qa_headset_mic"}
            assert device.result(timeout=4) == "qa_headset"
            assert not streams("source-outputs")
            audio.play(clip, 0, stop, lambda _: None, seconds=0.4, device="qa_headset")
            unplug(modules)
        finally:
            ended.set()
            stop.set()


if __name__ == "__main__":
    assert os.environ.get("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.")
    assert pactl("get-default-source") == "qa_input.monitor" and pactl("get-default-sink") == "qa_output"
    assert set(audio.device_choices("sources")) == {"qa_speech"}
    assert set(audio.device_choices("sinks")) == {"qa_input", "qa_output"}
    with tempfile.TemporaryDirectory() as tmp:
        paths.RECORDINGS = paths.private(Path(tmp) / "archive")
        check_seek(Path(tmp))
        check(Path(tmp))
    print("No fallback on disconnect, retained both tracks, same-device reconnect and replay passed.")
