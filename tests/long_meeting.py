"""Benchmark local attribution with a synthetic script and no audio devices.

See docs/validation.md for the optional QA voice and word alignment library.
This fixture deliberately repeats a short script to exercise long recordings.
Its scores are useful for regression testing, not real-world accuracy estimates.
"""

from __future__ import annotations

import argparse
import io
import itertools
import re
import resource
import tempfile
import threading
import time
import wave
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import numpy as np
from piper_tts import PiperVoice, SynthesisConfig
from rapidfuzz.distance import Levenshtein

from codi_voice import audio, diarize, paths, speakers

LINES = [
    [
        "The garden club wants to plant tomatoes behind the tennis court.",
        "Our classroom will open for visitors on the first Monday in June.",
        "You need to check the back door before going home this afternoon.",
        "I am hoping to finish the radio interview by tomorrow morning.",
        "Please put two yellow notebooks on each desk in the math room.",
        "The basketball practice has moved to the new gym across the street.",
        "We should include a picture of the sculpture in the final report.",
    ],
    [
        "I brought a list of green plants that grow well in this weather.",
        "I can prepare a short welcome speech for the parents who visit.",
        "Please remember to return the library keys when you are done.",
        "The radio host said that we have about fifteen minutes to talk.",
        "There are also blue pencils available in the main office.",
        "The gymnasium is well lit and the floor was replaced last year.",
        "My camera broke, but I can borrow one from a friend for the day.",
    ],
    [
        "The tomato plants need plenty of sun and a little bit of water.",
        "Do we know how many families will be traveling from out of town?",
        "Is the front entrance open after the last class in the evening?",
        "Someone should remind the students that the interview is on Friday.",
        "I can collect the other notebooks after the class has ended.",
        "We have to be ready to start our game with the other team on time.",
        "I sent a copy of my report to the school secretary yesterday.",
    ],
]

RATE = audio.RATE


def simulation(voice, count, room):
    """Generate three rounds in a different speaking order."""
    rng = np.random.default_rng(42)
    events = []
    clips = []
    current = int(0.4 * RATE)
    for j, group in enumerate(LINES):
        for i in map(int, np.roll(np.arange(count), j)):
            line = group[i]
            with io.BytesIO() as out:
                with wave.open(out, "wb") as w:
                    voice.synthesize_wav(line, w, SynthesisConfig(speaker_id=i))
                out.seek(0)
                with wave.open(out, "rb") as f:
                    pcm = np.frombuffer(audio.read_pcm(f, 20), dtype="<i2").astype(np.float32)
            if room:
                clean = pcm.copy()
                for sec, amp in [(0.035, 0.44), (0.062, 0.28), (0.11, 0.24), (0.17, 0.13), (0.23, 0.09)]:
                    delay = int((sec + 0.001 * i) * RATE)
                    pcm[delay:] += amp * clean[:-delay]
                pcm *= 0.70 * (1 - 0.105 * i)
                if len(events) in (3, 8, 12, 19):
                    current -= int(RATE * 1.30)
            clips.append((current, pcm))
            events.append((current, current + len(pcm), i, line))
            current += len(pcm) + int(RATE * (rng.random() * 0.48 + 0.35))
    samples = rng.normal(0, 62, current) if room else np.zeros(current)
    for start, pcm in clips:
        samples[start : start + len(pcm)] += pcm
    return np.clip(samples, -32767, 32767).astype("<i2"), events


def build(wav, samples, events, seconds):
    truth = []
    rng = np.random.default_rng(351)
    total = seconds * RATE if seconds else len(samples)
    with wave.open(str(wav), "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", "pcm"))
        while f.getnframes() < total:
            offset = f.getnframes()
            truth.extend(
                ((a + offset) / RATE, (b + offset) / RATE, k, text)
                for a, b, k, text in events
                if b + offset <= total
            )
            block = samples[: total - offset]
            f.writeframesraw((block * rng.uniform(0.62, 0.98)).astype("<i2").tobytes())
            f.writeframesraw(b"\0\0" * min(total - f.getnframes(), int(rng.integers(500, 32000))))
    print(f"Test file has {total / RATE:.1f} s of audio and {len(truth)} complete reference turns.")
    return truth


def best_fit(votes, count):
    """Best one-to-one match between anonymous cluster IDs and synthetic voices."""
    ids = sorted({key for key, _ in votes if key >= 0})
    if len(ids) != count:
        return None
    return max(
        sum(votes[k, i] for k, i in zip(ids, p, strict=True)) for p in itertools.permutations(range(count))
    )


def check_timing(reference, spans, count):
    votes = Counter()
    for a, b, speaker, _ in reference:
        overlap = Counter()
        for start, end, who in spans:
            if start >= b:
                break
            if end > a:
                overlap[who] += min(end, b) - max(start, a)
        if overlap and max(overlap.values()) > 0.3 * (b - a):
            votes[max(overlap, key=overlap.get), speaker] += 1
    print("Reference turns with the correct dominant speaker", best_fit(votes, count), "of", len(reference))


def check_words(reference, text, count):
    def words(line):
        return re.findall("[a-z0-9']+", line.casefold().replace("’", "'"))

    expected = [(token, k) for _, _, k, line in reference for token in words(line)]
    spoken = []
    for line in text.splitlines():
        m = speakers.HEADER.match(line)
        label = int(m["number"]) if m and m["number"] else -1
        spoken.extend((token, label) for token in words(line.partition("]")[2]))
    ops = Levenshtein.opcodes([t for t, _ in expected], [t for t, _ in spoken])
    hits = Counter(
        (spoken[y + i][1], expected[x + i][1])
        for operation, x, z, y, _ in ops
        if operation == "equal"
        for i in range(z - x)
    )
    print(
        "Labels",
        len(speakers.people(text)),
        "reference words",
        len(expected),
        "transcript words",
        len(spoken),
    )
    print(
        "Exact aligned words", sum(hits.values()), "aligned and correctly attributed", best_fit(hits, count)
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("voice", type=Path, help="Piper LibriTTS high .onnx model")
    parser.add_argument("--speakers", type=int, choices=[4, 7], default=7)
    parser.add_argument("--seconds", type=int, default=0, help="0 for one cycle or up to 14400 s")
    parser.add_argument("--room", action="store_true", help="Add synthetic noise, echoes and overlap")
    parser.add_argument("--cluster", action="store_true", help="Use the pyannote and WeSpeaker fallback")
    parser.add_argument("--cpu", action="store_true", help="Disable Vulkan for this run")
    parser.add_argument(
        "--auto", action="store_true", help="Allow the model to estimate the number of voices"
    )
    args = parser.parse_args()
    if not 0 <= args.seconds <= audio.MEETING_LIMIT:
        parser.error("Duration must be between 0 and 14400 seconds.")
    paths.prepare()
    samples, events = simulation(PiperVoice.load(args.voice), args.speakers, args.room)
    detect = diarize.detect
    spans = []
    with tempfile.TemporaryDirectory(dir=paths.CACHE) as scratch:
        wav = Path(scratch) / "meeting.wav"
        reference = build(wav, samples, events, args.seconds)
        started = time.monotonic()

        def measure(*a, **kw):
            spans.extend(detect(*a, **kw))
            print(f"Speaker analysis took {time.monotonic() - started:.2f} s")
            return spans

        with patch.object(diarize, "detect", measure):
            text = audio.recognize(
                {"Recording": wav},
                threading.Event(),
                lambda _: None,
                meeting=True,
                label_speakers=True,
                cpu=args.cpu,
                nemotron=not args.cluster,
                speaker_count=0 if args.auto else args.speakers,
            )
        print(f"Total processing took {time.monotonic() - started:.2f} s")
        print("Peak child process MiB", resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024)
        assert spans and speakers.people(text)
        check_timing(reference, spans, args.speakers)
        check_words(reference, text, args.speakers)


if __name__ == "__main__":
    main()
