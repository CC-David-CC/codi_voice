"""Local inference check. Requires the isolated null-sink PulseAudio test fixture."""

import json
import os
import subprocess as sp
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from codi_voice import audio, bridge, engine, evidence, markers, paths, policy, projects, speakers


def shared_turn(source):
    # A virtual mic backed by this private null sink. No physical microphone.
    prev = policy.current
    before = set(paths.RECORDINGS.iterdir())
    finish = threading.Event()
    ready = threading.Event()
    levels = []
    try:
        policy.current = prev.temporary()
        sp.run(["pactl", "set-default-source", "qa_speech"], check=True)
        assert sp.check_output(["pactl", "get-default-source"], text=True).strip() == "qa_speech"
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(
                audio.short_take,
                finish,
                threading.Event(),
                lambda t, v: levels.append(v[audio.MIC]),
                ready.set,
            )
            try:
                time.sleep(2)
                sp.run(["paplay", "-d", "qa_input", source], timeout=15, check=True)
                time.sleep(0.4)
            finally:
                finish.set()
            answer = task.result(timeout=25)
        assert ready.is_set() and max(levels) > 0.03 and "friday" in answer.lower(), answer
        assert set(paths.RECORDINGS.iterdir()) == before
        print("Shared memory-only microphone and transcription passed without an archive entry.")
    finally:
        policy.current = prev
        sp.run(["pactl", "set-default-source", "qa_input.monitor"], check=True)


def main():
    default_mic = sp.check_output(["pactl", "get-default-source"], text=True).strip()
    default_sink = sp.check_output(["pactl", "get-default-sink"], text=True).strip()
    if default_mic != "qa_input.monitor" or default_sink != "qa_output" or not os.getenv("PULSE_SERVER"):
        raise SystemExit("Run this check in the dedicated audio test fixture.")
    paths.prepare()
    speaker = engine.Speaker()
    model = engine.LocalModel()
    stop = threading.Event()
    try:
        with tempfile.TemporaryDirectory(dir=paths.CACHE) as tmp:
            f = Path(tmp) / "input.wav"
            g = Path(tmp) / "output.wav"
            speaker.synthesize("The project is called Aurora. Morgan will review the design on Friday.", f)
            speaker.synthesize("The team agreed to use blue for the new logo. The meeting is over.", g)
            shared_turn(f)
            for meeting in (False, True):
                folder = Path(tmp) / ("Meeting" if meeting else "Talk")
                folder.mkdir(mode=0o700)
                finish = threading.Event()
                levels = []
                with ThreadPoolExecutor(1) as pool:
                    future = pool.submit(
                        audio.capture,
                        folder,
                        audio.inputs(meeting, "qa_speech"),
                        finish,
                        stop,
                        lambda _, val, values=levels: values.append(val),
                        meeting=meeting,
                        hands_free=not meeting,
                    )
                    one = two = None
                    try:
                        time.sleep(2.3)
                        one = sp.Popen(["paplay", "-d", "qa_input", f])
                        two = sp.Popen(["paplay", "-d", "qa_output", g]) if meeting else None
                        assert one.wait(timeout=25) == 0
                        if two:
                            assert two.wait(timeout=25) == 0
                            time.sleep(0.55)
                            finish.set()
                        tracks = future.result(timeout=10)
                    finally:
                        finish.set()
                        engine.terminate(one)
                        engine.terminate(two)
                assert all(max(sample.get(name, 0.0) for sample in levels) > 0.05 for name in tracks)
                text = audio.recognize(tracks, stop, print, meeting=meeting, label_speakers=meeting)
                print("Meeting" if meeting else "Speech", text, flush=True)
                assert "friday" in text.lower()
                if meeting:
                    assert "blue" in text.lower()
                    group = speakers.people(text)
                    assert len(group) == 2 and {p.source for p in group.values()} == {
                        audio.MIC,
                        audio.PLAYBACK,
                    }
                    names = {k: "Alex" if p.source == audio.MIC else "Robin" for k, p in group.items()}
                    text = speakers.rename(text, names)
                    assert "Alex (Speaker" in text and "Robin (Speaker" in text
                    print("Labels verified on separate microphone and playback tracks.")
                    positions = []
                    audio.play(tracks[audio.MIC], 2.0, stop, positions.append, seconds=1.25)
                    assert abs(positions[-1] - 3.25) < 0.01
                    cancel = threading.Event()
                    try:
                        audio.play(
                            tracks[audio.PLAYBACK], 1.0, cancel, lambda _t, event=cancel: event.set()
                        )
                    except engine.Cancelled:
                        pass
                    else:
                        raise AssertionError("playback ignored cancellation")
                    print("Playback seek, duration and cancellation passed on virtual audio.")
                    links = projects.link_text(text, tracks)
                    notes, references = evidence.generate(model, text, links, stop)
                    assert references and all(evidence.clip(r["uid"], links) for r in references)
                    print("Notes", notes[:360], flush=True)
                    assert "friday" in notes.lower() and "blue" in notes.lower()
                    mixed = "[00:02 · Morgan (Speaker 1) · Microphone] We agreed to use blue. I will bring the cameras on Friday. Who will host?"
                    mixed_links = projects.link_text(mixed, tracks)
                    summary, proofs = evidence.generate(model, mixed, mixed_links, stop)
                    assert {p["category"] for p in proofs} == set(evidence.SECTIONS[1:]), summary
                    assert all(p["uid"] == mixed_links[0]["id"] for p in proofs)
                    assert len({tuple(p["span"]) for p in proofs}) == 3
                    print("Single-turn decision, action and question each verified against source audio.")
                else:
                    answer = model.chat("Which day was named here? " + text, [], stop)
                    print("Spoken answer", answer[:125], flush=True)
                    assert "friday" in answer.lower()
                    speaker.speak(answer, stop)
            image = os.getenv("CODI_SAMPLE_SCREEN")
            if image:
                png = Path(image).read_bytes()
                response = model.chat(
                    "What is the build number? Which person is named?", [], stop, screenshot=png
                )
                print("Screen answer", response[:120], flush=True)
                assert "34" in response and "morgan" in response.lower()
                marker = model.complete(
                    [
                        {"role": "system", "content": bridge.POINT_DESCRIPTION},
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Locate Save draft."},
                                engine.image_part(png),
                            ],
                        },
                    ],
                    stop,
                    schema=bridge.POINT_SCHEMA,
                    limit=110,
                )
                prop = bridge.Point.parse(json.loads(marker))
                print("Suggested point", prop, flush=True)
                assert prop and "save" in prop.label.lower()
                prop = markers.refine(png, prop, stop)
                print("Label center", prop, flush=True)
                assert prop.can_confirm
                bounds = json.loads(Path(image).with_suffix(".json").read_text())
                left, top, right, bottom = bounds["save"]
                assert left <= prop.x <= right and top <= prop.y <= bottom, (prop, bounds)
                if os.getenv("CODI_TEST_CPU"):
                    cpu = model.chat("Return just the build number.", [], stop, cpu=True, screenshot=png)
                    assert "34" in cpu and model.backend == "cpu"
                    print("CPU screen answer", cpu[:90])
    finally:
        model.close()
    print("Local audio, transcription, reply and meeting checks passed.")


if __name__ == "__main__":
    main()
