"""Run only on the private, software-only sound server built by check-audio.sh."""

import json
import os
import subprocess as sp
import tempfile
import threading
import time
import wave
from pathlib import Path

from codi_voice import audio, engine, paths, talk, voices


def pactl(*args):
    return sp.check_output(["pactl", *args], text=True, timeout=5).strip()


def echo():
    number = pactl(
        "load-module",
        "module-loopback",
        "source=qa_output.monitor",
        "sink=qa_input",
        "latency_msec=155",
        "adjust_time=0",
    )
    streams = json.loads(pactl("-f", "json", "list", "sink-inputs"))
    entry = next(x for x in streams if str(x["owner_module"]) == number)
    pactl("set-sink-input-volume", str(entry["index"]), "55%")
    return number


def turn(model, voice, incoming, *, cpu=False):
    stop = threading.Event()
    first = threading.Event()
    waiting = threading.Event()
    t0 = time.monotonic()
    timestamps = {}

    def emit(kind, value):
        timestamps.setdefault(kind, round(time.monotonic() - t0, 3))
        if kind == "speaking":
            first.set()
        if kind == "waiting":
            waiting.set()

    opts = dict(
        cpu=cpu,
        quick=False,
        partial=True,
        output="qa_output",
        microphone="qa_speech",
        other_days=1,
        say=True,
    )
    response = talk.Reply(opts, True, True, emit)
    errors = []

    def inject():
        try:
            if not first.wait(15):
                raise AssertionError("Speech did not start")
            if incoming:
                time.sleep(1.15)
                t1 = time.monotonic()
                p = sp.Popen(["paplay", "--device=qa_input", "--latency-msec=60", str(incoming)])
                try:
                    if not response.skip.wait(5):
                        raise AssertionError("No interruption")
                    timestamps["interrupt"] = round(time.monotonic() - t1, 3)
                    assert p.wait(timeout=10) == 0
                finally:
                    engine.terminate(p)
            else:
                if not waiting.wait(26):
                    raise AssertionError("Speech did not end")
                time.sleep(1.5)
                response.finish.set()
        except BaseException as exc:
            errors.append(exc)
            stop.set()
            response.finish.set()

    worker = threading.Thread(target=inject)
    before = set(paths.RECORDINGS.iterdir())
    worker.start()
    try:
        question = (
            "Say exactly these two sentences. The morning train arrives at the station after sunrise. "
            "I packed oranges and apples in a basket."
        )
        result = response.run(model, voice, question, [], stop)
    except engine.Cancelled:
        if errors:
            raise errors[0] from None
        raise
    finally:
        worker.join()
    if errors:
        raise errors[0]
    print(
        "Timing",
        timestamps,
        "echo frames",
        response.listener.turn.echo.matches,
        "interrupted",
        response.skip.is_set(),
        flush=True,
    )
    print("Result", result, flush=True)
    [location] = set(paths.RECORDINGS.iterdir()) - before
    path = location / "Microphone.wav"
    with wave.open(str(path), "rb") as wav:
        assert wav.getnframes() > audio.RATE * 2 and path.stat().st_mode & 0o777 == 0o600
    assert response.listener.turn.echo.matches > 6
    assert result.complete and "train" in result.answer.lower()
    if incoming:
        assert response.skip.is_set()
        assert "camera" in result.followup.lower() and "friday" in result.followup.lower()
        assert not result.notice
    else:
        assert not result.followup and not response.skip.is_set()
    for kind in ("source-outputs", "sink-inputs"):
        assert all(
            row.get("properties", {}).get("application.name") != "Codi Voice"
            for row in json.loads(pactl("-f", "json", "list", kind))
        )


def main():
    assert os.environ.get("PULSE_SERVER", "").startswith("unix:/tmp/codi-audio.")
    assert pactl("get-default-source") == "qa_input.monitor" and pactl("get-default-sink") == "qa_output"
    assert set(audio.device_choices("sources")) == {"qa_speech"}
    assert set(audio.device_choices("sinks")) == {"qa_input", "qa_output"}
    try:
        audio.inputs(False)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Default monitor opened as a microphone")
    if os.environ.get("CODI_TEST_SPEECH"):
        pack = Path(os.environ["CODI_TEST_SPEECH"])
        paths.VAD = pack / paths.VAD.name
        paths.MULTIVOICE = pack / paths.MULTIVOICE.name
    assert voices.ready()
    paths.prepare()
    model = engine.LocalModel()
    with tempfile.TemporaryDirectory(dir=paths.CACHE) as tmp:
        paths.RECORDINGS = paths.private(Path(tmp) / "archive")
        incoming = Path(tmp) / "person.wav"
        person = engine.Speaker()
        person.preset = "libri24"
        person.synthesize("Wait a moment. Can you bring the camera on Friday?", incoming)
        output = engine.Speaker()
        module = echo()
        try:
            turn(model, output, incoming)
            turn(model, output, None, cpu=True)
        finally:
            model.close()
            pactl("unload-module", module)
    print("Local streaming speech, echo, interruption and follow-up passed.")


if __name__ == "__main__":
    main()
