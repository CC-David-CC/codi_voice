"""Offline inference using only the release and a blank disposable home."""

from __future__ import annotations

import contextlib
import io
import os
import runpy
import socket
import subprocess
import sys
import threading
import wave
from pathlib import Path


def main():
    assert os.getenv("CODI_MANAGED_TEST") == "yes" and Path.home() == Path("/home/tester")
    assert {n for _, n in socket.if_nameindex()} == {"lo"}
    root = Path("/opt/codi-voice/current").resolve(strict=True)
    start = runpy.run_path(str(root / "bootstrap.py"))["start"]
    sys.argv = ["codi-voice", "--policy"]
    with contextlib.redirect_stdout(io.StringIO()):
        assert start() == 0
    import cairo
    import gi
    import numpy as np

    from codi_voice import diarize, engine, meeting_asr, paths, policy

    assert Path(np.__file__).is_relative_to(root)
    assert paths.RELEASE == root and paths.MODELS == root / "models" and policy.current.managed
    gi.require_version("Gtk", "3.0")
    gi.require_version("Vte", "2.91")
    from gi.repository import Gtk, Vte

    assert Gtk.get_major_version() == 3 and Vte.Terminal
    assert paths.RECORDINGS.is_relative_to(Path.home())
    paths.prepare()
    subprocess.run([paths.PCM, "check"], check=True, timeout=5)
    speech = paths.CACHE / "sample.wav"
    clip = paths.CACHE / "16k.wav"
    engine.Speaker().synthesize(
        "The project is called Aurora. Morgan will review the design on Friday. The camera belongs to David.",
        speech,
    )
    with wave.open(str(speech), "rb") as w:
        samples = np.frombuffer(w.readframes(w.getnframes()), "<i2")
        n = len(samples) * 16000 // w.getframerate()
        pcm = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples)
    with wave.open(str(clip), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        w.writeframes(pcm.astype("<i2").tobytes())
    stop = threading.Event()
    text = engine.transcribe(clip, stop, cpu=True)
    assert "friday" in text.lower()
    print("Verified GUI bindings, audio client, local synthesis and Whisper.", flush=True)
    if paths.PARAKEET.exists():
        words = meeting_asr.attempt(clip, n / 16000, stop, "cpu")
        assert "friday" in str(words).lower()
        print("Verified Parakeet.", flush=True)
    assert diarize._nemotron(clip, stop, "cpu")
    assert diarize._cluster(clip, stop, None, 1)
    print("Verified Nemotron and isolated WeSpeaker worker.", flush=True)
    im = cairo.ImageSurface(cairo.FORMAT_RGB24, 480, 100)
    ctx = cairo.Context(im)
    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    ctx.set_source_rgb(0, 0, 0)
    ctx.select_font_face("DejaVu Sans")
    ctx.set_font_size(55)
    ctx.move_to(8, 75)
    ctx.show_text("Save draft")
    png = io.BytesIO()
    im.write_to_png(png)
    usr = paths.OCR.parents[1]
    result = subprocess.run(
        [paths.OCR, "stdin", "stdout", "--psm", "11", "-l", "eng", "tsv"],
        check=True,
        timeout=10,
        input=png.getvalue(),
        capture_output=True,
        env={
            "PATH": os.defpath,
            "TESSDATA_PREFIX": str(usr / "share/tesseract-ocr/5/tessdata"),
            "LD_LIBRARY_PATH": str(usr / "lib/x86_64-linux-gnu"),
        },
    )
    assert b"Save" in result.stdout and b"draft" in result.stdout
    print("Verified offline text recognition.", flush=True)
    model = engine.LocalModel()
    try:
        answer = model.chat(
            "What two words are displayed? Return only the visible text.",
            [],
            stop,
            cpu=True,
            screenshot=png.getvalue(),
        )
        assert "save" in answer.lower() and "draft" in answer.lower(), answer[:80]
    finally:
        model.close()
    print("Verified local CPU vision over a private Unix socket.", flush=True)


if __name__ == "__main__":
    main()
