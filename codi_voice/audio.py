"""Short voice turns and optional separate meeting tracks over PulseAudio."""

from __future__ import annotations

import heapq
import json
import os
import selectors
import shutil
import subprocess as sp
import tempfile
import time
import wave
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import archive, diarize, meeting_asr, paths, policy, speakers
from .capture_state import RESERVE, Controls
from .engine import check, terminate, transcribe
from .speakers import stamp

RATE = 16000
WINDOW = 36
MEETING_LIMIT = 4 * 3600
MAX_DURATION = MEETING_LIMIT + 5
MAX_SPEAKERS = 20
MIC = "Microphone"
PLAYBACK = "Computer"


def new_recording(mode, days=0):
    """Reserve a private directory even for stopped, silent and unsent takes."""
    if policy.current.shared:
        raise PermissionError("Shared mode does not use the audio archive.")
    days = policy.current.retention(days)
    if mode not in {"Meeting", "Talk", "Screen", "Dictate", "Chats"}:
        raise ValueError("Unknown recording mode.")
    root = paths.private(paths.RECORDINGS)
    base = datetime.now().strftime("%Y-%m-%d %H.%M.%S") + " - " + mode
    for n in range(1000):
        path = root / (base if n == 0 else f"{base} ({n + 1})")
        try:
            path.mkdir(mode=0o700)
            archive.initialize(path, mode, days)
            return path
        except FileExistsError:
            continue
    raise RuntimeError("Could not reserve a new recording.")


def recording_tracks(directory):
    if directory.parent != paths.RECORDINGS or directory.is_symlink() or not directory.is_dir():
        return {}
    tracks = {}
    for name in (MIC, PLAYBACK, "Recording"):
        wav = directory / (name + ".wav")
        if not wav.is_symlink() and wav.is_file() and wav.stat().st_size > 44:
            tracks[name] = wav
    return tracks


def play(path, start, stop, progress, *, seconds=None, device=""):
    """Seek in a WAV, streaming bounded PCM blocks to the selected local output."""
    check(stop)
    try:
        with wave.open(str(path), "rb") as src, selectors.DefaultSelector() as selector:
            rate, channels = src.getframerate(), src.getnchannels()
            if src.getsampwidth() != 2 or channels not in (1, 2) or not 8000 <= rate <= 192000:
                raise ValueError("Unsupported recording format.")
            first = min(src.getnframes(), max(0, int(start * rate)))
            left = src.getnframes() - first
            if seconds is not None:
                left = min(left, int(rate * seconds))
            if left <= 0:
                raise ValueError("Select a time before the end of the recording.")
            src.setpos(first)
            cmd = [
                "paplay",
                "--raw",
                "--format=s16le",
                f"--rate={rate}",
                f"--channels={channels}",
                "--latency-msec=90",
                "--client-name=Codi Voice",
                "--stream-name=Recording",
            ]
            if device:
                cmd.append("--device=" + device)
            out = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL, bufsize=0)
            try:
                fd = out.stdin.fileno()
                os.set_blocking(fd, False)
                selector.register(fd, selectors.EVENT_WRITE)
                pending = b""
                began = time.monotonic()
                last = 0
                while left > 0 or pending:
                    check(stop)
                    if out.poll() is not None:
                        raise RuntimeError("The audio output stopped.")
                    if not selector.select(0.08):
                        continue
                    if not pending:
                        pending = src.readframes(min(left, 4096))
                        if not pending:
                            break
                        left -= len(pending) // (channels * 2)
                    try:
                        pending = pending[os.write(fd, pending) :]
                    except BlockingIOError:
                        continue
                    now = time.monotonic()
                    if now - last >= 0.12:
                        progress(min(src.tell() / rate, first / rate + now - began))
                        last = now
                out.stdin.close()
                while out.poll() is None:
                    check(stop)
                    stop.wait(0.07)
                if out.returncode:
                    raise RuntimeError("Check the selected sound output.")
                progress(src.tell() / rate)
            finally:
                out.stdin.close()
                terminate(out)
    except (OSError, EOFError, wave.Error) as exc:
        raise RuntimeError("Could not play this recording. Check the file and audio output.") from exc


def level(pcm):
    import numpy as np

    if len(pcm) < 2:
        return 0.0
    samples = np.frombuffer(pcm[: len(pcm) & ~1], dtype="<i2").astype("float32")
    return float(np.sqrt(np.mean(samples * samples))) / 32768


@dataclass
class VoiceGate:
    # Only used while the hands-free switch is armed in the foreground.
    threshold: float = 0.012
    heard: float = 0
    voiced: float = 0

    def done(self, elapsed, rms, seconds):
        if rms >= self.threshold:
            self.heard = elapsed
            self.voiced += seconds
        return self.voiced > 0.18 and elapsed - self.heard > 1.35 or elapsed > 50


def device_choices(kind):
    """Return the PulseAudio device names. A sink monitor is never an input choice."""
    if kind not in ("sources", "sinks"):
        raise ValueError("Unknown device type.")
    data = sp.check_output(["pactl", "-f", "json", "list", kind], text=True, timeout=4)
    result = {}
    for item in json.loads(data):
        name = item.get("name", "")
        if name and not name.endswith(".monitor"):
            result[name] = item.get("description") or name
    return result


def inputs(system_audio, microphone="", output=""):
    policy.require("microphone")
    if system_audio:
        policy.require("computer_audio")
    if not microphone and not policy.allowed("computer_audio"):
        microphone = default_mic()
    devices = {MIC: microphone or "@DEFAULT_SOURCE@"}
    if microphone and microphone not in device_choices("sources"):
        raise RuntimeError("Selected microphone is unavailable. Reconnect it or change Settings.")
    if system_audio:
        if output and output not in device_choices("sinks"):
            raise RuntimeError("Selected audio output is unavailable. Reconnect it or change Settings.")
        sink = output or sp.check_output(["pactl", "get-default-sink"], text=True, timeout=4).strip()
        if not sink:
            raise RuntimeError("Select an audio output before including computer sound.")
        devices[PLAYBACK] = sink + ".monitor"
    return devices


def capture(
    folder,
    devices,
    finish,
    stop,
    meter,
    *,
    hands_free=False,
    meeting=False,
    notify=None,
    controls=None,
    temporary_fd=None,
    preview=None,
):
    """The UI explicitly arms each capture. Keep audio separate from speakers."""
    policy.require("microphone")
    if PLAYBACK in devices or any(value.endswith(".monitor") for value in devices.values()):
        policy.require("computer_audio")
    if hands_free:
        policy.require("hands_free")
    temporary = temporary_fd is not None
    if preview is not None and (temporary or meeting):
        raise ValueError("Live draft previews only support personal microphone turns.")
    if policy.current.shared and not temporary:
        raise PermissionError("Shared mode cannot save recordings.")
    if temporary and (folder is not None or meeting or hands_free or set(devices) != {MIC}):
        raise ValueError("Use just the microphone for a temporary turn.")
    if hands_free and meeting:
        raise ValueError("Hands-free listening is only available in Talk.")
    streams = {}
    channels = {}
    gate = VoiceGate()
    limit = 30 if temporary else MEETING_LIMIT if meeting else 180
    flush_at = 2.0
    controls = controls or Controls()
    controls.prepare(None if temporary else Path(folder), devices)
    free = RESERVE + 2 * RATE * limit if temporary else shutil.disk_usage(folder).free
    if free < RESERVE:
        raise RuntimeError("Free some disk space before recording. Your older audio is in Recordings.")
    start = time.monotonic()
    with ExitStack() as stack:
        if not temporary:
            stack.enter_context(archive.capturing(folder))
        multiplexer = stack.enter_context(selectors.DefaultSelector())
        for label, device in devices.items():
            check(stop)
            if label not in (MIC, PLAYBACK):
                raise ValueError("Unknown audio track.")
            if temporary:
                path = None
                raw = stack.enter_context(os.fdopen(os.dup(temporary_fd), "wb"))
            else:
                path = Path(folder) / (label + ".wav")
                raw = stack.enter_context(path.open("xb"))
            os.fchmod(raw.fileno(), 0o600)
            output = stack.enter_context(wave.open(raw, "wb"))
            output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            output.writeframes(b"")
            proc = sp.Popen(
                [
                    "parec",
                    "--raw",
                    "--format=s16le",
                    "--rate=16000",
                    "--channels=1",
                    "--latency-msec=70",
                    "--device=" + device,
                    "--client-name=Codi Voice",
                    "--stream-name=" + label,
                ],
                stdin=sp.DEVNULL,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
            )
            stack.callback(proc.stdout.close)
            stack.callback(terminate, proc)
            streams[label] = path
            channels[label] = (proc, output, raw)
            multiplexer.register(proc.stdout, selectors.EVENT_READ, label)

        alive = set(channels)

        def lost(label, reason="disconnected"):
            proc, writer, _ = channels[label]
            multiplexer.unregister(proc.stdout)
            alive.remove(label)
            if not alive:
                raise RuntimeError(f"{label} is unavailable ({reason}). Check the selected audio devices.")
            # A disconnected headset should not discard a working second track
            # or silently switch recording to another device.
            if not writer.getnframes():
                streams.pop(label)
            terminate(proc)
            if notify:
                notify(f"{label} {reason}. Check both tracks in Recordings.")

        last = 0.0
        peaks = {}
        paused_at = None
        paused_time = 0.0
        tails = dict.fromkeys(devices, b"")
        while not finish.is_set():
            check(stop)
            elapsed = time.monotonic() - start
            paused = meeting and controls.paused.is_set()
            if paused and paused_at is None:
                paused_at = elapsed
                peaks.clear()
            if not paused and paused_at is not None:
                paused_time += elapsed - paused_at
                paused_at = None
                for health in controls.health.values():
                    health.last_sound = elapsed
            if (elapsed if paused_at is None else paused_at) - paused_time >= limit:
                if notify:
                    notify("Recording reached the time limit. Audio saved.")
                break
            if not temporary and elapsed >= flush_at:
                # A header written only at close can leave a long recording
                # unreadable after a crash. Checkpoint playable WAVs as we go.
                for _, writer, stream in channels.values():
                    writer.writeframes(b"")
                    stream.flush()
                    os.fdatasync(stream.fileno())
                flush_at = elapsed + 2.0
                free = shutil.disk_usage(folder).free
                if free < RESERVE:
                    if notify:
                        notify("Low disk space. Recording ended early. Audio saved.")
                    break
            for key, _ in multiplexer.select(0.08):
                label = key.data
                proc, output, _ = channels[label]
                block = os.read(key.fd, 8192)
                if not block:
                    lost(label)
                    continue
                if paused or (meeting and controls.paused.is_set()):
                    controls.health[label].last_data = elapsed
                    tails[label] = b""
                    continue
                block = tails[label] + block
                end = len(block) & ~1
                tails[label], block = block[end:], block[:end]
                if not block:
                    continue
                output.writeframesraw(block)
                if label == MIC and preview is not None:
                    preview.feed(block)
                rms = level(block)
                controls.health[label].sample(elapsed, rms, block)
                peaks[label] = max(peaks.get(label, 0.0), rms)
                if hands_free and gate.done(elapsed, rms, len(block) / (2 * RATE)):
                    finish.set()
            for name in tuple(alive):
                if controls.health[name].stalled(elapsed):
                    lost(name, "stalled")
            if elapsed - last > 0.12 and all(channels[name][1].getnframes() for name in alive):
                controls.update(
                    elapsed, alive, [ch[1].getnframes() for ch in channels.values()], limit, free, RATE
                )
                # Silence on one device must stay visible even if the other is loud.
                meter(stamp(controls.position), {k: min(1.0, peaks.get(k, 0.0) * 9) for k in alive})
                last = elapsed
                peaks.clear()
            if hands_free and gate.voiced < 0.18 and elapsed > 14:
                raise ValueError("No voice detected. Listening stopped.")
        check(stop)
    return streams


def default_mic():
    source = sp.check_output(["pactl", "get-default-source"], text=True, timeout=4).strip()
    if not source or source.endswith(".monitor"):
        raise RuntimeError("Select a microphone before listening.")
    return source


def short_take(finish, stop, meter, ready):
    """Use an anonymous memory file. Even an interrupted process leaves no named clip."""
    policy.require("microphone")
    source = default_mic()
    with os.fdopen(os.memfd_create("codi-mic", os.MFD_CLOEXEC), "w+b") as take:
        policy.audit("capture_start", "Shared")
        try:
            capture(None, {MIC: source}, finish, stop, meter, temporary_fd=take.fileno())
        except Exception:
            policy.audit("capture_failed", "Shared")
            raise
        policy.audit("capture_stop", "Shared")
        check(stop)
        ready()
        take.seek(0)
        with wave.open(take, "rb") as clip:
            if clip.getnframes() < RATE // 3:
                raise ValueError("That was short. Try a few more words.")
            if level(clip.readframes(RATE * 31)) < 0.0008:
                raise ValueError("It was very quiet. Try moving closer.")
        take.seek(0)
        return transcribe(take.fileno(), stop)


def read_pcm(f, seconds):
    """Convert 16-bit PCM WAV to 16 kHz mono, one bounded slice at a time."""
    import numpy as np

    if f.getsampwidth() != 2 or f.getnchannels() not in (1, 2):
        raise ValueError("Choose a 16-bit PCM WAV with one or two channels.")
    sample_rate = f.getframerate()
    if not 8000 <= sample_rate <= 192000:
        raise ValueError("Unsupported WAV sample rate.")
    raw = f.readframes(sample_rate * seconds)
    if not raw:
        return b""
    samples = np.frombuffer(raw, dtype="<i2")
    if f.getnchannels() == 2:
        samples = samples.reshape((-1, 2)).mean(axis=1)
    if sample_rate != RATE:
        samples = np.interp(
            np.arange(0, len(samples), sample_rate / RATE), np.arange(len(samples)), samples
        )
    return samples.astype("<i2").tobytes()


def _boundary(raw, offset, spans, maximum=30):
    """Prefer a pause near the end of a Whisper context, away from a speaker's words."""
    import numpy as np

    # Leave enough context for the next phrase, even near the end of a file.
    limit = min(maximum, len(raw) / (RATE * 2) - 3)
    start = offset + limit - 7
    end = offset + limit
    gaps = []
    prior = start
    for a, b, _ in spans:
        if b <= prior:
            continue
        if min(a, end) - prior >= 0.10:
            gaps.append((prior, min(a, end)))
        prior = max(prior, b)
        if prior >= end:
            break
    if end - prior >= 0.10:
        gaps.append((prior, end))
    if gaps:
        left, right = gaps[-1]
        when = right - min((right - left) / 2, 0.4)
        return round((when - offset) * RATE) * 2
    # For uninterrupted speech, pick the quietest 100 ms in the last few
    # seconds. Blocks are contiguous, with no repeated or skipped samples.
    end_sample = int(limit * RATE) // 320 * 320
    pcm = np.frombuffer(raw, dtype="<i2")[end_sample - 4 * RATE : end_sample].astype("float32")
    power = (pcm * pcm).reshape(-1, 320).mean(axis=1)
    quiet = int(np.argmin(np.convolve(power[::-1], np.ones(5), mode="valid")))
    return (end_sample - quiet * 320 - 800) * 2


def _clips(label, file, turns, stop, *, parakeet=False):
    pending = b""
    frames = 0
    seconds = meeting_asr.WINDOW if parakeet else 30 if turns else WINDOW
    maximum = seconds * RATE * 2
    while True:
        check(stop)
        if len(pending) <= maximum:
            pending += read_pcm(file, max(WINDOW, seconds))
        if not pending:
            return
        offset = frames / RATE
        until = maximum
        if turns and len(pending) > maximum:
            until = _boundary(pending, offset, turns, seconds)
        raw, pending = pending[:until], pending[until:]
        frames += len(raw) // 2
        yield offset, label, raw


def recognize(
    tracks,
    stop,
    progress,
    *,
    meeting=False,
    cpu=False,
    quick=False,
    label_speakers=False,
    first_speaker=1,
    speaker_count=0,
    nemotron=True,
    checkpoint=None,
    meeting_engine=None,
    report=None,
    prompt="",
):
    def stage(key, fn, *args, **kwargs):
        check(stop)
        if checkpoint:
            return checkpoint.cached(key, lambda: fn(*args, **kwargs))
        return fn(*args, **kwargs)

    lines = []
    engines = set()
    if meeting_engine is not None and meeting_engine not in meeting_asr.CHOICES:
        raise ValueError("Choose a supported meeting recognizer.")
    prefer = meeting and meeting_engine in ("auto", "parakeet")
    parakeet = prefer and meeting_asr.available()
    if meeting and meeting_engine:
        quick = meeting_engine == "base"
    if prefer and not parakeet and meeting_engine == "parakeet":
        progress("Parakeet unavailable. Using Whisper Small on this device.")
    labeled = meeting and label_speakers
    if labeled and (not isinstance(speaker_count, int) or not 0 <= speaker_count <= MAX_SPEAKERS):
        raise ValueError("Select Auto or the number of speakers.")
    turns = {}
    with ExitStack() as stack:
        folder = stack.enter_context(tempfile.TemporaryDirectory(dir=paths.CACHE))
        clip = Path(folder) / "clip.wav"
        try:
            files = {k: stack.enter_context(wave.open(str(f), "rb")) for k, f in tracks.items()}
        except (EOFError, wave.Error) as e:
            raise ValueError("Choose a 16-bit PCM WAV recording.") from e
        duration = max(f.getnframes() / f.getframerate() for f in files.values())
        if duration > MAX_DURATION:
            raise ValueError("Choose a recording up to four hours long.")
        if labeled:
            for label, source in tracks.items():
                count = 0 if label == PLAYBACK and MIC in tracks else speaker_count
                if count == 1:
                    # An explicit single source needs no inference. This also
                    # prevents a short phrase after a pause acquiring a new ID.
                    turns[label] = [(0, duration, 0)]
                    continue
                progress(f"Finding speakers · {label}")
                turns[label] = stage(
                    f"v1:turns:{label}",
                    diarize.detect,
                    source,
                    stop,
                    lambda pct, src=label: progress(f"Finding speakers · {src} · {pct}%"),
                    count=count,
                    cpu=cpu,
                    nemotron=nemotron,
                    status=lambda engine, src=label: progress(f"Finding speakers · {src} · {engine}"),
                )
        streams = [
            _clips(label, f, turns.get(label), stop, parakeet=parakeet) for label, f in files.items()
        ]
        queue = deque()
        chunks = heapq.merge(*streams, key=lambda item: item[0])
        # Never add an empty long pass and its retry to the same transcript.
        while True:
            retry = bool(queue)
            if retry:
                at, label, raw = queue.popleft()
            else:
                block = next(chunks, None)
                if block is None:
                    break
                at, label, raw = block
            check(stop)
            seconds = len(raw) / (2 * RATE)
            end = at + seconds
            nearby = [span for span in turns.get(label, ()) if span[1] > at and span[0] < end]
            detected = nearby if (speaker_count != 1 or (label == PLAYBACK and MIC in tracks)) else []
            power = level(raw)
            if len(raw) < RATE * 0.3 or not power or (power < 0.001 and not detected):
                lines.extend(meeting_asr.missing([], detected, at, seconds, label))
                continue
            if meeting:
                progress(f"Transcribing {stamp(at)} of {stamp(duration)} · {label}")
            with wave.open(str(clip), "wb") as out:
                out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                out.writeframes(raw)
            if parakeet:
                result = stage(
                    f"v1:parakeet:{label}:{at}:{len(raw)}", meeting_asr.recognize, clip, seconds, stop, cpu
                )
                if result:
                    engines.add("Parakeet " + ("CPU" if result["device"] == "cpu" else "GPU"))
                    words = result["words"]
                    if not words and seconds > 30 and not retry:
                        progress("Checking quiet speech in shorter sections.")
                        length = 24 * RATE * 2
                        for i in range(0, len(raw), length):
                            queue.append((at + i / (2 * RATE), label, raw[i : i + length]))
                        continue
                    lines.extend(meeting_asr.missing(words, detected, at, seconds, label))
                    lines.extend(meeting_asr.lines(words, nearby, at, label, labeled=labeled))
                    continue
                progress("Using Whisper Small for this section.")
            engines.add("Whisper Base" if quick else "Whisper Small")
            if labeled:
                segments = stage(
                    f"v1:timed:{label}:{at}:{len(raw)}",
                    transcribe,
                    clip,
                    stop,
                    cpu=cpu,
                    quick=quick,
                    timed=True,
                )
                if not segments:
                    lines.extend(meeting_asr.missing([], detected, at, seconds, label))
                lines.extend(speakers.align(segments, nearby, at, label))
                continue
            hints = {"prompt": prompt} if prompt and not meeting and policy.allowed("dictionary") else {}
            text = stage(
                f"v1:text:{label}:{at}:{len(raw)}", transcribe, clip, stop, cpu=cpu, quick=quick, **hints
            )
            if text:
                lines.append(speakers.Line(at, label, None, text) if meeting else text)
    if not lines:
        raise ValueError("No speech recognized. Try speaking a little closer to the microphone.")
    if meeting and report:
        report(
            meeting_asr.report(
                lines,
                engines,
                speaker_count if labeled else 0,
                counted_source=MIC if MIC in tracks else None,
            )
        )
    return speakers.render(lines, first_speaker) if meeting else " ".join(lines)
