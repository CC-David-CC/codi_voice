#!/usr/bin/env python3
"""Prepare the optional English meeting recognizer from NVIDIA's pinned checkpoint.

This is a one-time installation tool. The desktop app never downloads weights.
The runtime uses the existing NeMo-Speech.cpp binary, without PyTorch.
"""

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
from codi_voice import paths  # noqa: E402
from tools import setup  # noqa: E402

CHECKPOINT = (
    "parakeet-tdt-0.6b-v2.nemo",
    "d99e39955c9d3d0350d8fb7c75e40c64a2b2eaeb003883d7c941fd2e8747b28c",
    "https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2/resolve/c00e38779b028d48624b08ab3d9909952db43901/parakeet-tdt-0.6b-v2.nemo",
)
SOURCE = next(item for item in setup.MANIFEST if item[0] == "nemo-src.tar.gz")


def install(source, dest, digest):
    """Validate the copied bytes before atomically replacing an existing model."""
    if not setup.valid(source, digest):
        raise ValueError("The recognizer has a different checksum. No model was installed.")
    if dest.is_symlink():
        raise ValueError("A regular model path is required.")
    if setup.valid(dest, digest):
        return
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        candidate = Path(temp) / dest.name
        with source.open("rb") as src, candidate.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            shutil.copyfileobj(src, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if not setup.valid(candidate, digest):
            raise ValueError("Failed to verify the staged model.")
        os.replace(candidate, dest)


def convert(checkpoint, archive, work, offline):
    """Convert inside an isolated mount and network namespace with verified wheels."""
    python = "/usr/bin/python3"
    env = work / "env"
    target = work / "output"
    target.mkdir(mode=0o700)
    setup.execute("uv", "venv", "--python", python, env)
    setup.execute(
        "uv",
        "pip",
        "install",
        *(["--offline"] if offline else []),
        "--python",
        env / "bin/python",
        "--no-build",
        "--torch-backend=cpu",
        "--require-hashes",
        "-r",
        ROOT / "tools/converter-requirements.txt",
    )
    src = setup.extract(archive, work / "src")
    setup.execute(
        "bwrap",
        "--die-with-parent",
        "--new-session",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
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
        "/etc",
        "/etc",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/home",
        "--ro-bind",
        env,
        "/venv",
        "--ro-bind",
        src,
        "/source",
        "--ro-bind",
        checkpoint,
        "/model/" + CHECKPOINT[0],
        "--bind",
        target,
        "/output",
        "--chdir",
        "/output",
        "--clearenv",
        "--setenv",
        "USER",
        "tester",
        "--setenv",
        "HOME",
        "/tmp/home",
        "--setenv",
        "PATH",
        "/venv/bin:/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "TMPDIR",
        "/output",
        "--setenv",
        "OMP_NUM_THREADS",
        "4",
        "--setenv",
        "TORCH_FORCE_WEIGHTS_ONLY_LOAD",
        "1",
        "--setenv",
        "HF_HUB_OFFLINE",
        "1",
        "--setenv",
        "NUMBA_CACHE_DIR",
        "/tmp/numba",
        "/venv/bin/python",
        "-I",
        "/source/convert_model.py",
        "/model/" + CHECKPOINT[0],
        "--outtype",
        "q8_0",
        "--outfile",
        "/output/" + paths.PARAKEET.name,
    )
    return target / paths.PARAKEET.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--gguf", type=Path, help="install only the byte-identical verified local conversion"
    )
    group.add_argument(
        "--offline",
        type=Path,
        help="source directory with checkpoint and nemo-src.tar.gz, using cached Python wheels",
    )
    args = parser.parse_args()
    if os.geteuid() == 0 or platform.machine() != "x86_64" or sys.platform != "linux":
        parser.error("Run as a regular user on x86-64 Linux.")
    os.umask(0o077)
    paths.private(paths.MODELS)
    if setup.valid(paths.PARAKEET, paths.PARAKEET_DIGEST):
        print("Verified Parakeet is already installed.")
        return
    if args.gguf:
        install(args.gguf, paths.PARAKEET, paths.PARAKEET_DIGEST)
    else:
        if not shutil.which("bwrap") or not shutil.which("uv"):
            parser.error("Install bubblewrap and uv before converting.")
        paths.private(setup.CACHE_FILES)
        if shutil.disk_usage(setup.CACHE_FILES).free < 10 * 1024**3:
            parser.error("Allow 10 GiB of free space for conversion.")
        checkpoint = setup.fetch(CHECKPOINT, args.offline)
        archive = setup.fetch(SOURCE, args.offline)
        with tempfile.TemporaryDirectory(dir=paths.CACHE) as work:
            candidate = convert(checkpoint, archive, Path(work), bool(args.offline))
            install(candidate, paths.PARAKEET, paths.PARAKEET_DIGEST)
    print("Verified Parakeet TDT 0.6B v2 for local meetings. Restart Codi Voice.")


if __name__ == "__main__":
    main()
