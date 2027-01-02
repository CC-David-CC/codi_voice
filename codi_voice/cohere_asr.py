"""Optional local Cohere Transcribe 2. Use an isolated process per resumable section."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from . import engine, meeting_asr, paths

WINDOW = 180
VERSION = "0.8.61"
PACKAGE = "crispasr-linux-x86_64-vulkan.tar.gz"
DIGEST = "479b57c950200bd191a06682e1b08a46b99c21768c23bc0984a88ca9a20b33c3"
MODEL = "cohere-transcribe-2-q8_0.gguf"
MODEL_DIGEST = "4f9e7fa9b5af1f4f993d6984f2218ffa38502a8578dc821f99aecefbea561820"
REVISION = "22225efed010d41d55c7b6e188111088fab07be4"
FILES = {
    "crispasr": "144a58d9f9293420c4c1117f55bec02de0439c676f80f9b673151c50a82c8046",
    "libc2pa_c.so": "903a9d66ac448ef488e3129a5e41807fe849c9d0384623c8881bb7223b683ba8",
    "libgfortran.so.5": "25f3cd71848ad527bf1d213697a850ae46a07491edcf482d2b8fc3bb69f14ac3",
    "libgomp.so.1": "428e207feecd9a9e1223efcf32c9eda093b68b87570b176e38d83d8a6f46916c",
    "libopenblas.so.0": "a8bd40c188fa20362bc1d5728a21370211c5203ddb7d689ebffe8aae0c57eb0a",
    "libquadmath.so.0": "e14ecaac30f9a972a7106b6331327c73e3283fd441970f8551e225f086e1d25f",
    "LICENSE": "aa918fb53ff1948e12cdae8136e045210fb6db222a1f6f0c14bad48e6de2100e",
    "THIRD_PARTY_NOTICES.txt": "57ce6c4c433489e76ed9e85b425a1f085a2e3d126d628dc60f9e4d4303b18ae0",
}
BWRAP = Path("/usr/bin/bwrap")


def runtime():
    return paths.TOOLS / ("crispasr-" + VERSION)


def installed():
    return BWRAP.is_file() and (paths.MODELS / MODEL).is_file() and (runtime() / "crispasr").is_file()


def available():
    try:
        root = runtime()
        if not installed() or root.is_symlink() or not os.access(root / "crispasr", os.X_OK):
            return False
        for name, expected in [*FILES.items(), (MODEL, MODEL_DIGEST)]:
            path = (paths.MODELS if name == MODEL else root) / name
            if path.is_symlink() or not path.is_file():
                return False
            info = path.stat()
            signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            if not meeting_asr._verified(path, signature, expected):
                return False
        return True
    except OSError:
        return False


def command(device):
    """Only the input descriptor reaches the private, network-free worker."""
    if device not in ("cpu", "vulkan"):
        raise ValueError("Unknown compute device.")
    cmd = [
        BWRAP,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        "/etc/ld.so.cache",
        "/etc/ld.so.cache",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--ro-bind",
        "/sys",
        "/sys",
        "--tmpfs",
        "/tmp",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PATH",
        "/usr/bin",
        "--setenv",
        "OPENBLAS_NUM_THREADS",
        "1",
        "--setenv",
        "OMP_NUM_THREADS",
        "6",
        "--ro-bind",
        paths.MODELS / MODEL,
        "/model.gguf",
        "--file",
        "0",
        "/tmp/input.wav",
        "--chdir",
        "/tmp",
    ]
    for name in FILES:
        if name == "crispasr" or name.startswith("lib"):
            cmd.extend(["--ro-bind", runtime() / name, "/app/" + name])
    if device == "vulkan":
        nodes = [
            p
            for p in sorted(Path("/dev/dri").glob("renderD[0-9]*"))
            if p.is_char_device() and not p.is_symlink() and os.access(p, os.R_OK | os.W_OK)
        ]
        if not nodes:
            raise OSError("No GPU render device.")
        for node in nodes:
            cmd.extend(["--dev-bind", node, node])
    # Fixed shell program. No user text, names or paths are interpolated.
    cmd.extend(
        [
            "--",
            "/bin/sh",
            "-ec",
            '/app/crispasr -m /model.gguf -f /tmp/input.wav -l en --transcript-mode verbatim -t 6 -ojf -of /tmp/result "$@" > /dev/null && exec /bin/cat /tmp/result.json',
            "asr",
            "--gpu-backend",
            device,
        ]
    )
    if device == "cpu":
        cmd.append("-ng")
    return cmd


def decode(data, seconds):
    """Reject any change of transcript or missing, unordered or fabricated word times."""
    if not isinstance(data, dict) or not isinstance(data.get("transcription"), list):
        raise ValueError("Missing transcription.")
    text = []
    words = []
    for segment in data["transcription"]:
        if (
            not isinstance(segment, dict)
            or not isinstance(segment.get("text"), str)
            or not isinstance(segment.get("words"), list)
        ):
            raise ValueError("Missing word times.")
        text.append(segment["text"])
        for word in segment["words"]:
            if not isinstance(word, dict) or not isinstance(word.get("offsets"), dict):
                raise ValueError("Invalid time.")
            a, b = word["offsets"].get("from"), word["offsets"].get("to")
            if type(a) is not int or type(b) is not int or not isinstance(word.get("text"), str):
                raise ValueError("Invalid word.")
            words.append(dict(word=word["text"], start=a / 1000, end=b / 1000))
    return meeting_asr.decode(dict(text=" ".join(text), words=words), seconds)


def attempt(path, seconds, stop, device):
    engine.check(stop)
    if not available():
        raise ValueError("The optional Cohere installation is unavailable.")
    engine.check(stop)
    with path.open("rb") as source:
        process = subprocess.Popen(
            command(device),
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin", "LANG": "C.UTF-8"},
        )
        deadline = time.monotonic() + max(45, seconds * 2 + 15)
        try:
            while True:
                engine.check(stop)
                if time.monotonic() > deadline:
                    raise TimeoutError("Speech recognition timed out.")
                try:
                    data, log = process.communicate(timeout=0.22)
                    break
                except subprocess.TimeoutExpired:
                    pass
        finally:
            engine.terminate(process)
    engine.check(stop)
    expected = b"backend Vulkan" if device == "vulkan" else b"backend CPU"
    if (
        process.returncode
        or len(data) > 8 * 1024**2
        or not any(expected in line and b"cohere_v2: encoder" in line for line in log.splitlines())
    ):
        raise RuntimeError("Cohere recognition failed.")
    return decode(json.loads(data), seconds)


def recognize(path, seconds, stop, cpu):
    for device in ("cpu",) if cpu else ("vulkan", "cpu"):
        try:
            words = attempt(path, seconds, stop, device)
            return dict(device=device, words=words)
        except OSError, ValueError, RuntimeError, OverflowError, TypeError:
            engine.check(stop)
    return None
