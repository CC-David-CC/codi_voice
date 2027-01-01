"""Personal recording preferences. Never switch microphone or retention on a bad read."""

from __future__ import annotations

from . import archive, config, meeting_asr, paths, policy, voices

SIZES = {str(n): f"{n}%" for n in (100, 125, 150, 175, 200)}
DEFAULTS = {
    "reading": "100",
    "contrast": False,
    "reduce_motion": False,
    "quick": False,
    "partial": True,
    "corrections": True,
    "push_to_talk": False,
    "cpu": False,
    "say": True,
    "talk_history": False,
    "voice": voices.DEFAULT,
    "speed": "1.0",
    "chat_say": False,
    "nemotron": True,
    "meeting_engine": "auto",
    "microphone": "",
    "output": "",
    "meeting_days": 0,
    "other_days": 0,
}

REVIEW = "Review Audio and Recordings in Settings, then save before recording or importing."
ACCESS = "Check access to settings.json and reopen Codi before recording or importing."


def validate(saved):
    if not isinstance(saved, dict):
        raise ValueError("Invalid settings format.")
    values = DEFAULTS.copy()
    for key, default in DEFAULTS.items():
        if key not in saved:
            continue
        value = saved[key]
        if type(value) is not type(default):
            raise ValueError("Invalid setting type.")
        if type(default) is int and value not in archive.RETENTION:
            raise ValueError("Invalid recording lifetime.")
        if type(default) is str and (len(value) > 512 or not all(c.isprintable() for c in value)):
            raise ValueError("Invalid settings text.")
        if key == "meeting_engine" and value not in meeting_asr.CHOICES:
            raise ValueError("Unknown transcription model.")
        if key == "reading" and value not in SIZES:
            raise ValueError("Unknown reading size.")
        if key == "voice" and value not in voices.PRESETS:
            raise ValueError("Unknown voice.")
        if key == "speed" and value not in voices.SPEEDS:
            raise ValueError("Unknown speech rate.")
        values[key] = value
    if values["voice"] not in voices.choices():
        values["voice"] = voices.DEFAULT
    if not policy.allowed("talk_history"):
        values["talk_history"] = False
    for field in ("meeting_days", "other_days"):
        values[field] = policy.current.retention(values[field])
    return values


class Settings:
    def __init__(self):
        if policy.current.shared:
            raise PermissionError("Shared does not load personal settings.")
        self.document = config.Document(paths.SETTINGS, 65536)
        try:
            saved = self.document.load()
            if self.document.raw is not None and (
                not isinstance(saved, dict) or not DEFAULTS.keys() & saved.keys()
            ):
                raise ValueError("No recognized preferences.")
            self.values = validate(saved)
        except ValueError, TypeError, RecursionError:
            self.document.repair = True
            self.values = validate({"say": False})

    @property
    def warning(self):
        if self.document.blocked:
            return ACCESS
        return REVIEW if self.document.repair else ""

    def save(self, new):
        if policy.current.shared:
            raise PermissionError("Shared does not save personal settings.")
        known = validate(new)
        self.document.save(known)
        self.values = known
