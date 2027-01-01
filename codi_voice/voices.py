"""Local Piper presets. No speaker names, cloning, enrollment or runtime downloads."""

from __future__ import annotations

from . import paths

DEFAULT = "lj"
PRESETS = {
    DEFAULT: ("LJ Speech", None),
    "libri31": ("LibriTTS 31 · Low", 31),
    "libri8": ("LibriTTS 8 · Lower middle", 8),
    "libri24": ("LibriTTS 24 · Middle", 24),
    "libri10": ("LibriTTS 10 · Upper middle", 10),
    "libri13": ("LibriTTS 13 · High", 13),
}
SPEEDS = {"0.75": "0.75×", "0.9": "0.9×", "1.0": "1×", "1.15": "1.15×", "1.25": "1.25×", "1.5": "1.5×"}


def ready():
    return all(
        p.is_file() and not p.is_symlink()
        for p in (paths.MULTIVOICE, paths.MULTIVOICE.with_suffix(".onnx.json"))
    )


def choices():
    many = ready()
    return {k: name for k, (name, _) in PRESETS.items() if many or k == DEFAULT}


def resolve(key, speed):
    if key not in choices() or speed not in SPEEDS:
        raise ValueError("Choose an installed voice and speaking rate in Settings.")
    _, speaker = PRESETS[key]
    return (paths.VOICE if speaker is None else paths.MULTIVOICE), speaker, 1 / float(speed)
