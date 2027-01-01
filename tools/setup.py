#!/usr/bin/python3
"""Install the desktop app, pinned models and runtimes in the user's account."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codi_voice.paths import (
    CACHE,
    DATA,
    HOME,
    MODELS,
    SEGMENTATION,
    TOOLS,
    prepare,
    private,
    write_private,
)

BIN = HOME / ".local/bin"
APP = DATA / "app"
ENV = DATA / "venv"
MANIFEST = json.loads((ROOT / "tools/artifacts.json").read_text())
CACHE_FILES = CACHE / "downloads"


def execute(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def valid(file, expected):
    if not file.is_file() or file.is_symlink():
        return False
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == expected


def fetch(entry, offline_dir):
    name, digest, url = entry
    dst = (CACHE_FILES if name.endswith((".tar.gz", ".tar.bz2")) else MODELS) / name
    if valid(dst, digest):
        return dst
    part = dst.with_name(dst.name + ".partial")
    print(f"Preparing {name}", flush=True)
    if part.is_symlink():
        raise RuntimeError(f"Unexpected link at {part}")
    if offline_dir:
        src = offline_dir / name
        if not valid(src, digest):
            raise RuntimeError(f"Checksum failed or missing {src}")
        shutil.copyfile(src, part)
    else:
        execute(
            "curl",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "-fL",
            "--connect-timeout",
            "20",
            "--retry",
            "3",
            "-C",
            "-",
            "-o",
            part,
            url,
        )
    if not valid(part, digest):
        part.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 mismatch for {name}")
    part.replace(dst)
    return dst


def extract(src, dest):
    dest.mkdir()
    with tarfile.open(src) as archive:
        archive.extractall(dest, filter="data")
    children = list(dest.iterdir())
    if len(children) != 1 or not children[0].is_dir():
        raise RuntimeError(f"Unexpected archive structure for {src.name}")
    return children[0]


def prepare_speakers(archives):
    dest = private(SEGMENTATION.parent)
    source = archives[dest.name + ".tar.bz2"]
    # Only materialize the model and its license from the verified upstream archive.
    with tarfile.open(source, "r:bz2") as archive, tempfile.TemporaryDirectory(dir=dest) as tmp:
        for name in ("LICENSE", SEGMENTATION.name):
            member = archive.getmember(f"{dest.name}/{name}")
            if not member.isfile():
                raise RuntimeError(f"Invalid speaker model archive member {name}")
            out = Path(tmp) / name
            with archive.extractfile(member) as src, out.open("wb") as f:
                shutil.copyfileobj(src, f)
            out.replace(dest / name)


def build_engines(archives):
    tag = "-".join(e[1][:14] for e in MANIFEST if e[0].endswith(".tar.gz"))
    stamp = TOOLS / "build-id"
    if (
        stamp.exists()
        and stamp.read_text().strip() == tag
        and all((TOOLS / p).is_file() for p in ("llama/llama-server", "whisper/whisper-cli"))
    ):
        return
    with tempfile.TemporaryDirectory(prefix="build-", dir=DATA) as tmp:
        stage = Path(tmp)
        llama = extract(archives["llama.tar.gz"], stage / "bin")
        whisper = extract(archives["whisper-src.tar.gz"], stage / "src")
        # Keep the optional SDK in the build directory. No system package changes.
        env = os.environ.copy()
        sdk_flags = []
        sdk = stage / "sdk/usr"
        if not all(
            (
                shutil.which("glslc"),
                Path("/usr/include/vulkan/vulkan.h").exists(),
                Path("/usr/include/spirv/unified1/spirv.h").exists(),
            )
        ):
            execute(
                "apt-get", "download", "libvulkan-dev", "glslc", "libshaderc1", "spirv-headers", cwd=stage
            )
            for pkg in stage.glob("*.deb"):
                execute("dpkg-deb", "-x", pkg, stage / "sdk")
            env.update(
                VULKAN_SDK=str(sdk),
                PATH=f"{sdk}/bin:{env['PATH']}",
                CMAKE_PREFIX_PATH=str(sdk),
                LD_LIBRARY_PATH=f"{sdk}/lib/x86_64-linux-gnu",
            )
            sdk_flags.extend(
                [
                    f"-DVulkan_INCLUDE_DIR={sdk}/include",
                    f"-DVulkan_GLSLC_EXECUTABLE={sdk}/bin/glslc",
                    "-DVulkan_LIBRARY=/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
                ]
            )
        env["CMAKE_BUILD_PARALLEL_LEVEL"] = "4"
        build = stage / "build"
        execute(
            "cmake",
            "-S",
            whisper,
            "-B",
            build,
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON",
            "-DWHISPER_BUILD_TESTS=OFF",
            "-DWHISPER_BUILD_EXAMPLES=ON",
            "-DGGML_NATIVE=ON",
            "-DGGML_OPENMP=ON",
            "-DGGML_VULKAN=ON",
            "-DGGML_CCACHE=OFF",
            *sdk_flags,
            env=env,
        )
        execute("cmake", "--build", build, "--target", "whisper-cli", "-j", "4", env=env)
        for src, name in ((llama, "llama"), (build / "bin", "whisper")):
            shutil.copytree(src, TOOLS / name, symlinks=True, dirs_exist_ok=True)
        for path in (TOOLS / "llama/llama-server", TOOLS / "whisper/whisper-cli"):
            execute(
                path,
                "--help",
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=dict(os.environ, LD_LIBRARY_PATH=str(path.parent)),
            )
        write_private(stamp, tag + "\n")


def prepare_ocr():
    """Keep the Ubuntu OCR binary and its English data private to this app."""
    dest = TOOLS / "ocr"
    if not (dest / "usr/bin/tesseract").is_file():
        with tempfile.TemporaryDirectory(prefix="ocr-", dir=DATA) as temp:
            stage = Path(temp)
            execute(
                "apt-get",
                "download",
                "tesseract-ocr",
                "libtesseract5",
                "tesseract-ocr-eng",
                "libleptonica6",
                "libgif7",
                cwd=stage,
            )
            for package in stage.glob("*.deb"):
                execute("dpkg-deb", "-x", package, stage / "root")
            shutil.copytree(stage / "root", dest, dirs_exist_ok=True, symlinks=True)
    data = dest / "usr/share/tesseract-ocr/5/tessdata"
    if not (data / "eng.traineddata").is_file():
        raise RuntimeError("English OCR data is missing.")
    execute(
        dest / "usr/bin/tesseract",
        "--version",
        stdout=subprocess.DEVNULL,
        env=dict(os.environ, LD_LIBRARY_PATH=str(dest / "usr/lib/x86_64-linux-gnu")),
    )


def python_env():
    if not (ENV / "bin/python").exists():
        execute("uv", "venv", "--system-site-packages", "--python", "/usr/bin/python3", ENV)
    execute("uv", "pip", "install", "--python", ENV / "bin/python", "-r", ROOT / "requirements.txt")
    execute(
        ENV / "bin/python",
        "-c",
        "import gi, cairo, websockets, piper_tts, sherpa_onnx; gi.require_version('Gtk','3.0')",
    )


def launchers():
    appdir = DATA.parent / "applications"
    appdir.mkdir(parents=True, exist_ok=True)
    BIN.mkdir(parents=True, exist_ok=True)
    private(APP)
    shutil.copytree(
        ROOT / "codi_voice",
        APP / "codi_voice",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    icon = APP / "codi-voice.svg"
    shutil.copyfile(ROOT / "assets/codi-voice.svg", icon)
    script = BIN / "codi-voice"
    write_private(
        script,
        "#!/bin/sh\nset -eu\numask 077\nunset PYTHONPATH PYTHONHOME\n"
        f"cd {shlex.quote(str(APP))}\n"
        f'exec {shlex.quote(str(ENV / "bin/python"))} -s -m codi_voice "$@"\n',
    )
    script.chmod(0o700)
    for source in (ROOT / "assets").glob("*.desktop.in"):
        entry = source.read_text().replace("@COMMAND@", str(script)).replace("@ICON@", str(icon))
        path = appdir / source.name.removesuffix(".in")
        write_private(path, entry)
        path.chmod(0o644)
        if shutil.which("desktop-file-validate"):
            execute("desktop-file-validate", path)
    if shutil.which("update-desktop-database"):
        execute("update-desktop-database", appdir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, help="use verified local model and engine archives")
    parser.add_argument("--prepare-only", action="store_true", help="install dependencies only")
    parser.add_argument("--app-only", action="store_true", help="refresh an existing installation")
    args = parser.parse_args()
    if os.geteuid() == 0 or platform.machine() != "x86_64" or sys.platform != "linux":
        parser.error("Run as a regular user on x86-64 Linux.")
    os.umask(0o077)
    prepare()
    for p in (MODELS, TOOLS, CACHE_FILES):
        private(p)
    if not args.app_only:
        python_env()
        archives = {e[0]: fetch(e, args.artifacts) for e in MANIFEST}
        prepare_speakers(archives)
        build_engines(archives)
        prepare_ocr()
        print("Offline models and engines are ready.")
    if not args.prepare_only:
        if not (ENV / "bin/python").exists():
            parser.error("Run setup without --app-only first.")
        launchers()
        print("Open Codi Voice in the applications menu.")


if __name__ == "__main__":
    main()
