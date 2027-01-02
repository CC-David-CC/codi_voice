"""Private per-user data. A voice session never reuses an agent's home."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from tempfile import mkstemp

APP = "codi-voice"
HOME = Path.home()
DATA = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / APP
CACHE = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / APP
RUN = Path(os.environ.get("XDG_RUNTIME_DIR", CACHE)) / APP
WORK = DATA / "workspace"
RECORDINGS = DATA / "recordings"
# Only the managed bootstrap sets this in an isolated interpreter. User data
# stays separate across logins and never moves on application rollback.
RELEASE = getattr(sys, "_codi_release", None)
MODELS = (RELEASE or DATA) / "models"
TOOLS = (RELEASE or DATA) / "engines"
PCM = TOOLS / "pulse" / "codi-pcm"
SETTINGS = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / APP / "settings.json"
MODEL = MODELS / "Qwen3.5-4B-Q4_K_M.gguf"
PROJECTOR = MODELS / "mmproj-Qwen3.5-4B-Q8_0.gguf"
VOICE = MODELS / "en_US-ljspeech-medium.onnx"
MULTIVOICE = MODELS / "en_US-libritts-high.onnx"
VAD = MODELS / "silero_vad.onnx"
VAD_DIGEST = "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"
SEGMENTATION = MODELS / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
EMBEDDING = MODELS / "wespeaker_en_voxceleb_resnet34_LM.onnx"
NEMOTRON = MODELS / "Nemotron-3-Diarization.q8_0.gguf"
PARAKEET = MODELS / "parakeet-tdt-0.6b-v2.q8_0.gguf"
PARAKEET_DIGEST = "2c40c3216832fe8d794e6cad873beefa357baae79e11a59e98f7f696827a04a4"
NEMO = TOOLS / "nemo" / "nemo-speech"
WHISPER = TOOLS / "whisper" / "whisper-cli"
LLAMA = TOOLS / "llama" / "llama-server"
OCR = TOOLS / "ocr/usr/bin/tesseract"


def private(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise RuntimeError(f"Choose a private folder for {path.name}")
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)
    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise PermissionError("A private app folder is inaccessible.")
    return path


def prepare() -> None:
    for path in (DATA, CACHE, RUN, WORK, RECORDINGS, SETTINGS.parent):
        private(path)


def sync_directory(path: Path) -> None:
    """Make a completed rename or unlink durable on the local filesystem."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(source, target, *, directory=-100):
    """Rename a completed file exactly once, with no chance to replace a prior file."""
    # RENAME_NOREPLACE also works on Linux filesystems without hard links.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(directory, os.fsencode(source), directory, os.fsencode(target), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def write_private(path: Path, text: str | bytes) -> None:
    """Atomic replace with a private, newly allocated file."""
    fd, name = mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8") if isinstance(text, str) else text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)
