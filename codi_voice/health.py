"""Local installation checks. Report values come only from fixed categories.

Do not enumerate recordings, devices, servers, windows or environment variables.
Do not include exception messages. A support request can travel beyond this PC.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
from dataclasses import dataclass
from types import MappingProxyType

from . import __version__, cohere_asr, paths, policy, settings
from .capture_state import RESERVE

GROUPS = {
    "runtime": "Desktop libraries",
    "sound": "Audio tools",
    "recognition": "Dictation and speech recognition",
    "speech": "Read aloud",
    "local": "Local answers and notes",
    "screen": "Window questions and pointing",
    "labels": "Meeting speaker labels",
    "chat": "Chat connection library",
    "personal": "Private app folders",
    "settings": "Saved preferences",
    "space": "Space for recording",
    "parakeet": "Parakeet for English meetings",
    "cohere": "Cohere Transcribe 2 for English meetings",
    "voices": "Additional voices",
    "activity": "Speech activity detection",
}
OPTIONAL = {"parakeet", "cohere", "voices", "activity"}


def present(path, *, program=False):
    try:
        st = path.lstat()
        return (
            stat.S_ISREG(st.st_mode)
            and st.st_size > 0
            and os.access(path, os.R_OK | (os.X_OK if program else 0))
        )
    except OSError:
        return False


def module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except OSError, ValueError, ImportError:
        return False


def requirements():
    """Common inventory for --doctor and the aggregate support view."""
    for group, executable in (
        ("recognition", paths.WHISPER),
        ("labels", paths.NEMO),
        ("local", paths.LLAMA),
        ("screen", paths.OCR),
        ("sound", paths.PCM),
    ):
        yield group, executable.name, present(executable, program=True)
    for group, files in (
        ("recognition", (paths.MODELS / "ggml-small.en-q5_1.bin", paths.MODELS / "ggml-base.en-q5_1.bin")),
        ("labels", (paths.NEMOTRON, paths.SEGMENTATION, paths.EMBEDDING)),
        ("local", (paths.MODEL,)),
        ("screen", (paths.PROJECTOR,)),
        ("speech", (paths.VOICE, paths.VOICE.with_suffix(".onnx.json"))),
    ):
        for file in files:
            yield group, file.name, present(file)
    for group, cmd in (("sound", "pactl"), ("screen", "xprop")):
        yield group, cmd, bool(shutil.which(cmd))
    for group, name in (
        ("speech", "piper_tts"),
        ("recognition", "numpy"),
        ("labels", "sherpa_onnx"),
        ("chat", "websockets"),
        ("runtime", "gi"),
        ("runtime", "cairo"),
        ("runtime", "cryptography"),
    ):
        yield group, name, module(name)


def storage():
    new = False
    for folder in (paths.DATA, paths.CACHE, paths.RUN, paths.WORK, paths.RECORDINGS, paths.SETTINGS.parent):
        try:
            info = folder.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or not os.access(folder, os.W_OK | os.R_OK | os.X_OK)
            ):
                return "check"
        except FileNotFoundError:
            new = True
        except OSError:
            return "check"
    return "new" if new else "ok"


def headroom():
    try:
        free = shutil.disk_usage(paths.RECORDINGS).free
    except FileNotFoundError:
        return "new"
    except OSError:
        return "check"
    if free < RESERVE:
        return "check"
    if free < RESERVE + 2 * 32000 * 14400:
        return "limited"
    return "ok"


def optional(*files):
    found = False
    for file in files:
        try:
            file.lstat()
            found = True
        except FileNotFoundError:
            continue
        except OSError:
            return "check"
    if not found:
        return "optional"
    return "ok" if all(present(f) for f in files) else "check"


def cohere_status():
    """Check presence and launch permissions. --doctor also checks the pinned digests."""
    root = cohere_asr.runtime()
    status = optional(paths.MODELS / cohere_asr.MODEL, *(root / name for name in cohere_asr.FILES))
    if status == "ok" and (
        root.is_symlink()
        or not present(root / "crispasr", program=True)
        or not present(cohere_asr.BWRAP, program=True)
    ):
        return "check"
    return status


@dataclass(frozen=True)
class Report:
    profile: str
    checks: dict

    def __post_init__(self):
        allowed = {"ok", "check", "new", "limited", "skipped", "optional"}
        checks = self.checks.copy()
        if (
            self.profile not in ("personal", "managed")
            or set(checks) != set(GROUPS)
            or not set(checks.values()) <= allowed
        ):
            raise ValueError("Unexpected setup result.")
        object.__setattr__(self, "checks", MappingProxyType(checks))

    @property
    def passed(self):
        return "check" not in self.checks.values()

    def text(self):
        return (
            json.dumps(
                {
                    "schema": 1,
                    "app": "Codi Voice",
                    "version": __version__,
                    "profile": self.profile,
                    "checks": dict(self.checks),
                },
                indent=2,
            )
            + "\n"
        )


def inspect():
    """Static checks only. No data writes, account access, model loading or capture."""
    if policy.current.shared:
        raise PermissionError("Shared sessions have no personal setup report.")
    statuses = {key: "ok" for key in GROUPS}
    for group, _, ok in requirements():
        if not ok:
            statuses[group] = "check"
    statuses["personal"] = storage()
    if statuses["personal"] == "check":
        statuses["settings"] = "skipped"
        statuses["space"] = "skipped"
    else:
        statuses["settings"] = "check" if settings.Settings().warning else "ok"
        statuses["space"] = headroom()
    statuses["parakeet"] = optional(paths.PARAKEET)
    statuses["cohere"] = cohere_status()
    statuses["voices"] = optional(paths.MULTIVOICE, paths.MULTIVOICE.with_suffix(".onnx.json"))
    statuses["activity"] = optional(paths.VAD)
    return Report(policy.current.profile, statuses)
