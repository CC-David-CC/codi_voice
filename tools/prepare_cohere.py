#!/usr/bin/env python3
"""Install the optional pinned English meeting engine into a personal Codi installation."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codi_voice import cohere_asr as asr  # noqa: E402
from codi_voice import paths  # noqa: E402
from tools import setup  # noqa: E402

ARCHIVE = (
    asr.PACKAGE,
    asr.DIGEST,
    f"https://github.com/CrispStrobe/CrispASR/releases/download/v{asr.VERSION}/{asr.PACKAGE}",
)
MODEL = (
    asr.MODEL,
    asr.MODEL_DIGEST,
    f"https://huggingface.co/cstr/cohere-transcribe-2.0-GGUF/resolve/{asr.REVISION}/{asr.MODEL}",
)


def install(package, destination):
    if not setup.valid(package, asr.DIGEST):
        raise ValueError("CrispASR archive checksum failed.")
    if destination.is_symlink():
        raise ValueError("A regular engine directory is required.")
    if destination.exists():
        if all(setup.valid(destination / name, digest) for name, digest in asr.FILES.items()) and os.access(
            destination / "crispasr", os.X_OK
        ):
            return
        raise ValueError(
            "The existing CrispASR directory changed. Preserve it separately before repairing."
        )
    with tempfile.TemporaryDirectory(dir=destination.parent) as raw:
        root = Path(raw)
        unpacked = setup.extract(package, root / "unpacked")
        stage = root / "ready"
        stage.mkdir(mode=0o700)
        for name, digest in asr.FILES.items():
            source = unpacked / name
            if not setup.valid(source, digest):
                raise ValueError(f"Unexpected content in {name}")
            target = stage / name
            with source.open("rb") as src, target.open("xb") as dst:
                os.fchmod(dst.fileno(), 0o700 if name == "crispasr" else 0o600)
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if not setup.valid(target, digest):
                raise ValueError(f"Could not verify {name}")
        paths.sync_directory(stage)
        paths.publish(stage, destination)
        paths.sync_directory(destination.parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--offline", type=Path, help="Folder with the pinned model and Linux Vulkan archive"
    )
    args = parser.parse_args()
    if os.geteuid() == 0 or platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("Use your regular Linux x86-64 account.")
    if not asr.BWRAP.is_file():
        parser.error("Install the Ubuntu bubblewrap package first.")
    os.umask(0o077)
    paths.prepare()
    for directory in (paths.MODELS, paths.TOOLS, setup.CACHE_FILES):
        paths.private(directory)
    model = paths.MODELS / asr.MODEL
    if model.is_symlink() or model.exists() and not setup.valid(model, asr.MODEL_DIGEST):
        raise ValueError("An unexpected model file already exists. Keep it separately before installing.")
    install(setup.fetch(ARCHIVE, args.offline), asr.runtime())
    setup.fetch(MODEL, args.offline)
    if not asr.available():
        raise ValueError("Could not verify the optional engine.")
    print("Cohere Transcribe 2 Q8 is installed. Select it in Settings → General → Meeting speech.")


if __name__ == "__main__":
    main()
