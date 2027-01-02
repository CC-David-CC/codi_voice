"""Short voice turns and optional separate meeting tracks over PulseAudio."""

from __future__ import annotations

import heapq
import json
import os
import selectors
import shutil
import subprocess as sp
import time
import wave
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import archive, cohere_asr, diarize, meeting_asr, paths, policy, presence, speakers, wave_io
from .capture_state import RESERVE, Controls
from .engine import Cancelled, check, terminate, transcribe
from .speakers import stamp
from .speech_gate import Turn
from .speech_gate import VoiceGate as VoiceGate

RATE = 16000
WINDOW = 36
MEETING_LIMIT = wave_io.MEETING_LIMIT
MAX_DURATION = wave_io.MAX_DURATION
MAX_SPEAKERS = 20
MIC = "Microphone"
PLAYBACK = "Computer"


def new_recording(mode, days=0):
    """Reserve a private directory even for stopped, silent and unsent takes."""
    policy.require_current()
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


@dataclass
class Recording:
    tracks: dict
    lengths: dict
    size: int
    warning: str
    metadata: dict


def recording_report(directory):
    """Keep a playable track available even when its companion is incomplete."""
    empty = Recording({}, {}, 0, "", {})
    if not archive.safe(directory) or (directory / ".capturing").exists():
        return empty
    state = archive.metadata(directory)
    expected = state.get("sources")
    lost = state.get("stopped")
    if not isinstance(expected, list):
        expected = []
    if not isinstance(lost, dict):
        lost = {}
    warnings = []
    valid = {}
    lengths = {}
    size = 0
    for label in (MIC, PLAYBACK, "Recording"):
        file = directory / (label + ".wav")
        if file.is_symlink() or not file.is_file():
            if label in expected:
                warnings.append(f"{label} missing")
            continue
        size += file.stat().st_size
        issue = lost.get(label)
        original = None
        if "originals" in state:
            saved = state["originals"]
            original = saved.get(label) if isinstance(saved, dict) else None
            if not original or original != archive.fingerprint(file):
                warnings.append(f"{label} changed since recording")
                continue
        try:
            with wave_io.decoded(file, expected=original) as stream:
                seconds = stream.getnframes() / stream.getframerate()
        except OSError, EOFError, wave.Error, ValueError:
            warnings.append(f"{label} unreadable")
            continue
        lengths[label] = seconds
        valid[label] = file
        if issue in ("stalled", "disconnected"):
            warnings.append(f"{label} {issue} at {stamp(seconds)}")
    if len(lengths) > 1 and not lost:
        difference = max(lengths.values()) - min(lengths.values())
        if difference >= 0.5:
            warnings.append(f"Track lengths differ by {difference:.1f}s. Check timing on each track")
    if state.get("end") == "storage":
        warnings.append("Low storage stopped capture")
    elif state.get("end") == "limit":
        warnings.append("Time limit reached")
    elif state.get("end") == "sleep":
        warnings.append("Computer sleep or shutdown ended capture")
    elif state.get("end") == "session":
        warnings.append("Session interrupted the recording")
    return Recording(valid, lengths, size, " · ".join(warnings), state)


def play(path, start, stop, progress, *, seconds=None, device="", expected=None):
    """Seek in a WAV, streaming bounded PCM blocks to the selected local output."""
    stop = presence.Playback(stop)
    check(stop)
    try:
        with wave_io.decoded(path, expected=expected) as src, selectors.DefaultSelector() as selector:
            rate, channels = src.getframerate(), src.getnchannels()
            if src.getsampwidth() != 2 or channels not in (1, 2) or not 8000 <= rate <= 192000:
                raise ValueError("Unsupported recording format.")
            first = min(src.getnframes(), max(0, round(start * rate)))
            left = src.getnframes() - first
            if seconds is not None:
                left = min(left, round(rate * seconds))
            if left <= 0:
                raise ValueError("Select a time before the end of the recording.")
            src.setpos(first)
            cmd = [paths.PCM, "play", output_name(device, stop), str(rate), str(channels), "Recording"]
            check(stop)
            out = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL, bufsize=0)
            try:
                fd = out.stdin.fileno()
                os.set_blocking(fd, False)
                selector.register(fd, selectors.EVENT_WRITE)
                # A new output can drop its first few samples as it starts.
                # Prime it with 40 ms of silence, outside the requested range.
                # Only source frames advance the playhead or consume the clip.
                lead = round(rate * 0.04)
                pending = bytes(lead * channels * 2)
                began = time.monotonic() + lead / rate
                deadline = began + left / rate + 8
                last = 0
                while left > 0 or pending:
                    check(stop)
                    if time.monotonic() > deadline:
                        raise RuntimeError("Output stalled. Reconnect your audio device.")
                    if out.poll() is not None:
                        raise RuntimeError("The audio output stopped.")
                    if not selector.select(0.08):
                        continue
                    check(stop)
                    if not pending:
                        pending = src.readframes(min(left, 4096))
                        if not pending or len(pending) % (channels * 2):
                            raise ValueError(wave_io.BAD_FILE)
                        left -= len(pending) // (channels * 2)
                    try:
                        pending = pending[os.write(fd, pending) :]
                    except BlockingIOError:
                        continue
                    now = time.monotonic()
                    if now - last >= 0.12:
                        progress(min(src.tell() / rate, first / rate + max(0, now - began)))
                        last = now
                out.stdin.close()
                while out.poll() is None:
                    check(stop)
                    if time.monotonic() > deadline:
                        raise RuntimeError("Output stalled. Reconnect your audio device.")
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


def monitor(item):
    """The default source may be a playback monitor even when renamed."""
    props = item.get("properties", {})
    if not isinstance(props, dict):
        return True
    return (
        item.get("name", "").casefold().endswith(".monitor")
        or str(props.get("device.class", "")).casefold() == "monitor"
        or str(props.get("media.class", "")).casefold().startswith("audio/sink")
        or item.get("monitor_of_sink") not in (None, "", "n/a", 4294967295, "4294967295")
    )


def device_choices(kind):
    """Return the PulseAudio device names. A sink monitor is never an input choice."""
    if kind not in ("sources", "sinks"):
        raise ValueError("Unknown device type.")
    data = sp.check_output(["pactl", "-f", "json", "list", kind], text=True, timeout=4)
    result = {}
    listing = json.loads(data)
    if not isinstance(listing, list):
        raise ValueError("Could not read the device list.")
    for item in listing:
        if not isinstance(item, dict):
            continue
        name = item.get("name", "")
        if isinstance(name, str) and name and (kind != "sources" or not monitor(item)):
            result[name] = str(item.get("description") or name)
    return result


def available(kind, name, stop=None, notify=None):
    """Allow a few seconds for an explicitly selected headset to reappear."""
    label = "microphone" if kind == "sources" else "audio output"
    warning = f"Selected {label} is unavailable. Reconnect it or change Settings."
    deadline = time.monotonic() + 4
    announced = False
    while True:
        if stop is not None:
            check(stop)
        if name in device_choices(kind):
            return
        if stop is None or time.monotonic() >= deadline:
            raise RuntimeError(warning)
        if notify and not announced:
            notify(f"Waiting for your {label} to reconnect…")
            announced = True
        stop.wait(0.35)


def output_name(device, stop=None, notify=None):
    if device:
        available("sinks", device, stop, notify)
        return device
    sink = sp.check_output(["pactl", "get-default-sink"], text=True, timeout=4).strip()
    if not sink:
        raise RuntimeError("Select an audio output in Settings.")
    return sink


def inputs(system_audio, microphone="", output="", *, stop=None, notify=None):
    policy.require("microphone")
    if system_audio:
        policy.require("computer_audio")
    if microphone:
        available("sources", microphone, stop, notify)
    devices = {MIC: microphone or default_mic()}
    if system_audio:
        devices[PLAYBACK] = output_name(output, stop, notify) + ".monitor"
    return devices


def _sync_wav(stream):
    stream.flush()
    os.fsync(stream.fileno())


def open_input(stack, label, device):
    """Start a single fixed PCM source and always reap it before leaving the stack."""
    policy.require("microphone")
    if label not in (MIC, PLAYBACK) or not device:
        raise ValueError("Choose an audio device.")
    if label == PLAYBACK or device.casefold().endswith(".monitor"):
        policy.require("computer_audio")
    proc = sp.Popen(
        [paths.PCM, "record", device, str(RATE), "1", label],
        stdin=sp.DEVNULL,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
    )
    stack.callback(proc.stdout.close)
    stack.callback(terminate, proc)
    return proc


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
    turn=None,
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
    if (hands_free and (meeting or set(devices) != {MIC})) or (turn is not None and not hands_free):
        raise ValueError("Hands-free listening is only available in Talk.")
    if hands_free and turn is None:
        turn = Turn(notify=notify)
    streams = {}
    channels = {}
    limit = 30 if temporary else MEETING_LIMIT if meeting else 180
    flush_at = 2.0
    controls = controls or Controls()
    guard = controls.guard or presence.Guard(meeting=meeting)
    if presence.away() or guard.expired():
        raise RuntimeError("Unlock the desktop and start recording again.")
    controls.prepare(None if temporary else Path(folder), devices)
    free = RESERVE + 2 * RATE * limit if temporary else shutil.disk_usage(folder).free
    if free < RESERVE:
        raise RuntimeError("Free some disk space before recording. Your older audio is in Recordings.")
    start = time.monotonic()
    with ExitStack() as stack:
        journal = {} if temporary else stack.enter_context(archive.capturing(folder, devices))
        multiplexer = stack.enter_context(selectors.DefaultSelector())
        for label, device in devices.items():
            check(stop)
            if guard.expired():
                raise Cancelled()
            if label not in (MIC, PLAYBACK):
                raise ValueError("Unknown audio track.")
            if temporary:
                path = None
                raw = stack.enter_context(os.fdopen(os.dup(temporary_fd), "wb"))
            else:
                path = Path(folder) / (label + ".wav")
                raw = stack.enter_context(path.open("xb"))
                # ExitStack closes the WAV header first, syncs it and its
                # final samples, then closes the underlying file handle.
                stack.callback(_sync_wav, raw)
            os.fchmod(raw.fileno(), 0o600)
            output = stack.enter_context(wave.open(raw, "wb"))
            output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            output.writeframes(b"")
            if not temporary:
                _sync_wav(raw)
                paths.sync_directory(path.parent)
            proc = open_input(stack, label, device)
            streams[label] = path
            channels[label] = (proc, output, raw)
            multiplexer.register(proc.stdout, selectors.EVENT_READ, label)

        alive = set(channels)

        def lost(label, reason="disconnected"):
            proc, writer, _ = channels[label]
            journal.setdefault("stopped", {})[label] = reason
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
        while True:
            if guard.expired():
                if not policy.fresh():
                    journal["end"] = "session"
                    raise Cancelled()
                journal["end"] = "sleep" if meeting else "session"
                if not meeting:
                    raise Cancelled()
                if notify:
                    notify("Computer sleep or shutdown ended recording. Start another take to continue.")
                break
            if finish.is_set():
                break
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
            active_seconds = (elapsed if paused_at is None else paused_at) - paused_time
            if active_seconds >= limit:
                journal["end"] = "limit"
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
                    journal["end"] = "storage"
                    if notify:
                        notify("Low disk space. Recording ended early. Audio saved.")
                    break
            for key, _ in multiplexer.select(0.08):
                if guard.expired():
                    break
                check(stop)
                label = key.data
                proc, output, stream = channels[label]
                block = os.read(key.fd, 8192)
                if guard.expired():
                    break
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
                # Retain complete frames in the kernel between header checkpoints.
                # A large Python write buffer could otherwise lose the entire tail
                # on a process crash. Keep disk sync on its two-second cadence.
                if not temporary:
                    stream.flush()
                if label == MIC:
                    if turn is not None:
                        if turn.feed(block, preview):
                            finish.set()
                    elif preview is not None:
                        preview.feed(block)
                rms = level(block)
                controls.health[label].sample(elapsed, rms, block)
                peaks[label] = max(peaks.get(label, 0.0), rms)
            if guard.expired():
                continue
            for name in tuple(alive):
                if controls.health[name].stalled(elapsed):
                    lost(name, "stalled")
            if elapsed - last > 0.12 and all(channels[name][1].getnframes() for name in alive):
                controls.update(
                    elapsed,
                    alive,
                    [ch[1].getnframes() for ch in channels.values()],
                    limit,
                    free,
                    RATE,
                    active_seconds=active_seconds,
                )
                # Silence on one device must stay visible even if the other is loud.
                meter(stamp(controls.position), {k: min(1.0, peaks.get(k, 0.0) * 9) for k in alive})
                last = elapsed
                peaks.clear()
        check(stop)
    return streams


class TurnHint(ValueError):
    """A message suitable for a short Shared turn."""


def default_mic():
    source = sp.check_output(["pactl", "get-default-source"], text=True, timeout=4).strip()
    if not source or source.casefold().endswith(".monitor") or source not in device_choices("sources"):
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
                raise TurnHint("That was short. Try a few more words.")
            if level(clip.readframes(RATE * 31)) < 0.0008:
                raise TurnHint("It was very quiet. Try moving closer.")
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


def _clips(label, file, turns, stop, *, parakeet=False, cohere=False):
    pending = b""
    frames = 0
    seconds = cohere_asr.WINDOW if cohere else meeting_asr.WINDOW if parakeet else 30 if turns else WINDOW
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
    selected_cohere = meeting and meeting_engine == "cohere"
    if selected_cohere:
        progress("Checking the Cohere speech model on this device.")
    cohere = selected_cohere and cohere_asr.available()
    if selected_cohere and not cohere:
        progress("Cohere unavailable. Using the automatic meeting recognizer.")
    prefer = meeting and meeting_engine in ("auto", "parakeet", "cohere")
    parakeet = prefer and not cohere and meeting_asr.available()
    if meeting and meeting_engine:
        quick = meeting_engine == "base"
    if prefer and not parakeet and meeting_engine == "parakeet":
        progress("Parakeet unavailable. Using Whisper Small on this device.")
    labeled = meeting and label_speakers
    if labeled and (not isinstance(speaker_count, int) or not 0 <= speaker_count <= MAX_SPEAKERS):
        raise ValueError("Select Auto or the number of speakers.")
    turns = {}
    with ExitStack() as stack:
        # Short working clips have no directory entry, even if Codi crashes.
        buf = stack.enter_context(os.fdopen(os.memfd_create("codi-clip", os.MFD_CLOEXEC), "w+b"))
        clip = buf.fileno()
        try:
            files = {k: stack.enter_context(wave_io.decoded(f)) for k, f in tracks.items()}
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
            _clips(label, f, turns.get(label), stop, parakeet=parakeet, cohere=cohere)
            for label, f in files.items()
        ]
        queue = deque()
        chunks = heapq.merge(*streams, key=lambda item: item[0])

        def shorter(at, label, raw):
            length = 24 * RATE * 2
            for i in range(0, len(raw), length):
                queue.append((at + i / (2 * RATE), label, raw[i : i + length]))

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
            if len(raw) < RATE * 0.3 or not power or (power < 0.001 and not detected and not cohere):
                lines.extend(meeting_asr.missing([], detected, at, seconds, label))
                continue
            if selected_cohere and not cohere and seconds > 30 and not retry:
                shorter(at, label, raw)
                continue
            if meeting:
                progress(f"Transcribing {stamp(at)} of {stamp(duration)} · {label}")
            buf.seek(0)
            buf.truncate()
            with wave.open(buf, "wb") as out:
                out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                out.writeframes(raw)
            buf.seek(0)
            if cohere or parakeet:
                method = "cohere2-q8-verbatim-en" if cohere else "parakeet"
                result = stage(
                    f"v1:{method}:{label}:{at}:{len(raw)}",
                    cohere_asr.recognize if cohere else meeting_asr.recognize,
                    Path(f"/proc/self/fd/{clip}"),
                    seconds,
                    stop,
                    cpu,
                )
                if result:
                    name = "Cohere Transcribe 2" if cohere else "Parakeet"
                    engines.add(name + " " + ("CPU" if result["device"] == "cpu" else "GPU"))
                    words = result["words"]
                    if not words and seconds > 30 and not retry:
                        progress("Checking quiet speech in shorter sections.")
                        shorter(at, label, raw)
                        continue
                    lines.extend(meeting_asr.missing(words, detected, at, seconds, label))
                    lines.extend(meeting_asr.lines(words, nearby, at, label, labeled=labeled))
                    continue
                if cohere:
                    cohere = False
                    parakeet = meeting_asr.available()
                    progress("Cohere stopped. Continuing with the automatic recognizer.")
                    if seconds > 30:
                        shorter(at, label, raw)
                    else:
                        queue.appendleft((at, label, raw))
                    continue
                if seconds > 30 and not retry:
                    progress("Checking speech in shorter sections.")
                    shorter(at, label, raw)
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
