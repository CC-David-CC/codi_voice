#!/usr/bin/python3
"""Collect verified inputs on a connected builder, then compile with networking disabled."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def sha256(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def receipt(engines, target):
    here = Path(__file__).resolve().parent
    hashes = {}
    for file in sorted(engines.rglob("*")):
        if not file.resolve(strict=True).is_relative_to(engines.resolve()):
            raise ValueError("Unexpected external link in the native build.")
        if file.is_file():
            hashes[file.relative_to(engines).as_posix()] = sha256(file)
    return {
        "target": target,
        "engines": hashes,
        "recipe": {
            name: sha256(here / name)
            for name in ("setup.py", "offline.py", "ubuntu-26.04.json", "artifacts.json", "codi-pcm.c")
        },
        "compiler": subprocess.check_output(["cc", "-dumpfullversion"], text=True).strip(),
        "cmake": subprocess.check_output(["cmake", "--version"], text=True).splitlines()[0],
    }


def fetch(setup, inputs):
    files = setup.private(inputs / "files")
    wheels = setup.private(inputs / "wheels")
    ubuntu = setup.private(inputs / "debs")
    for entry in setup.MANIFEST:
        setup.fetch(entry, None, output=files)
    missing = [
        f"{pkg}={ver}"
        for pkg, (file, ver, _, digest) in setup.DEBS.items()
        if not setup.valid(ubuntu / file, digest)
    ]
    if missing:
        setup.execute("apt-get", "download", *missing, cwd=ubuntu)
    for pkg, (name, _, _, digest) in setup.DEBS.items():
        if not setup.valid(ubuntu / name, digest):
            raise ValueError(f"Check the locked Ubuntu artifact for {pkg}.")
    setup.execute(
        "/usr/bin/python3",
        "-I",
        "-m",
        "pip",
        "--isolated",
        "download",
        "--only-binary=:all:",
        "--require-hashes",
        "--disable-pip-version-check",
        "--dest",
        wheels,
        "-r",
        setup.LOCK,
    )
    print("Inputs collected. Parakeet is a separate optional local conversion.")


def build(setup, inputs, dest, parakeet):
    import codi_admin as admin

    from codi_voice import paths

    if dest.exists() or dest.is_symlink():
        raise ValueError("Use a new output directory for the compiled runtime.")
    admin.platform_check()
    paths.prepare()
    for folder in (setup.MODELS, setup.TOOLS, setup.CACHE_FILES):
        setup.private(folder)
    print("Checking pinned models and archives…", flush=True)
    archives = {entry[0]: setup.fetch(entry, inputs / "files") for entry in setup.MANIFEST}
    setup.prepare_speakers(archives)
    if parakeet:
        setup.fetch((paths.PARAKEET.name, paths.PARAKEET_DIGEST, None), inputs / "files")
    setup.build_pcm(mirror=inputs)
    setup.prepare_ocr(mirror=inputs)
    setup.build_engines(archives, mirror=inputs)
    setup.build_nemo(archives, mirror=inputs)
    ready = setup.private(setup.DATA.parent / "ready")
    for folder in (setup.TOOLS, setup.MODELS):
        folder.rename(ready / folder.name)
    (ready / "native.json").write_text(
        json.dumps(receipt(ready / "engines", admin.TARGET), sort_keys=True, indent=2) + "\n"
    )
    ready.rename(dest)
    print("Built local engines and models. Review the build log before packaging.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "build"))
    parser.add_argument("inputs", type=Path, help="local files, debs and wheels directory")
    parser.add_argument("--output", type=Path, help="new compiled runtime directory")
    parser.add_argument(
        "--parakeet", action="store_true", help="require a verified preconverted Parakeet model"
    )
    args = parser.parse_args()
    if (
        os.geteuid() == 0
        or sys.version_info[:2] != (3, 14)
        or platform.machine() != "x86_64"
        or sys.platform != "linux"
    ):
        parser.error("Use a regular build account on 64-bit Ubuntu with Python 3.14.")
    if (args.action == "build") != bool(args.output) or (args.parakeet and not args.output):
        parser.error("Use --output and optional --parakeet only with build.")
    os.umask(0o077)
    args.inputs = args.inputs.absolute()
    if not args.output:
        args.inputs.mkdir(parents=True, mode=0o700, exist_ok=True)
    parent = args.output.absolute().parent if args.output else args.inputs
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    with TemporaryDirectory(dir=parent, prefix=".codi-build-") as directory:
        work = Path(directory)
        os.environ.update(
            XDG_DATA_HOME=str(work / "data"),
            XDG_RUNTIME_DIR=str(work / "run"),
            XDG_CACHE_HOME=str(work / "cache"),
            XDG_CONFIG_HOME=str(work / "config"),
        )
        import setup

        if args.action == "fetch":
            fetch(setup, args.inputs)
        else:
            build(setup, args.inputs, args.output.absolute(), args.parakeet)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Could not prepare the release. {exc}") from None
