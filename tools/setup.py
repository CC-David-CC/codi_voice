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
from codi_voice import panel
from codi_voice.paths import (
    CACHE,
    DATA,
    HOME,
    MODELS,
    NEMO,
    PCM,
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
LOCK = ROOT / "tools/runtime-requirements.txt"
DEBS = json.loads((ROOT / "tools/ubuntu-26.04.json").read_text())


def execute(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def valid(file, expected):
    if not file.is_file() or file.is_symlink():
        return False
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == expected


def fetch(entry, offline_dir, *, output=None):
    name, digest, url = entry
    dest = CACHE_FILES if name.endswith((".tar.gz", ".tar.bz2", ".nemo")) else MODELS
    dst = (output or dest) / name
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


def packages_in(stage, packages, mirror=None):
    if mirror is None:
        execute("apt-get", "download", *packages, cwd=stage)
        return
    for name in packages:
        filename, _, _, digest = DEBS[name]
        src = mirror / "debs" / filename
        if not valid(src, digest):
            raise RuntimeError(f"Missing or unverified Ubuntu package {name}.")
        dest = stage / filename
        shutil.copyfile(src, dest)
        if not valid(dest, digest):
            raise RuntimeError(f"Ubuntu package changed while reading {name}.")


def build_env(stage, packages=(), *, mirror=None):
    """Use Ubuntu development packages in a disposable build tree."""
    env = os.environ.copy()
    sdk = stage / "sdk/usr"
    flags = []
    if mirror or not all(
        (
            shutil.which("glslc"),
            Path("/usr/include/vulkan/vulkan.h").exists(),
            Path("/usr/include/spirv/unified1/spirv.h").exists(),
        )
    ):
        packages = (*packages, "libvulkan-dev", "glslc", "libshaderc1", "spirv-headers")
        env.update(VULKAN_SDK=str(sdk), PATH=f"{sdk}/bin:{env['PATH']}")
        flags.extend(
            [
                f"-DVulkan_INCLUDE_DIR={sdk}/include",
                f"-DVulkan_GLSLC_EXECUTABLE={sdk}/bin/glslc",
                "-DVulkan_LIBRARY=/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            ]
        )
    if packages:
        packages_in(stage, packages, mirror)
        for pkg in stage.glob("*.deb"):
            execute("dpkg-deb", "-x", pkg, stage / "sdk")
        env.update(
            CMAKE_PREFIX_PATH=str(sdk),
            LD_LIBRARY_PATH=f"{sdk}/lib/x86_64-linux-gnu",
            CPLUS_INCLUDE_PATH=f"{sdk}/include",
            C_INCLUDE_PATH=f"{sdk}/include",
        )
    env["CMAKE_BUILD_PARALLEL_LEVEL"] = "4"
    return env, flags


def build_pcm(*, offline=False, mirror=None):
    """Build the small PulseAudio client that pins each stream to one target."""
    private(PCM.parent)
    source = ROOT / "tools/codi-pcm.c"
    tag = hashlib.sha256(source.read_bytes()).hexdigest()
    stamp = PCM.parent / "source.sha256"
    if PCM.is_file() and not PCM.is_symlink() and stamp.is_file() and stamp.read_text().strip() == tag:
        execute(PCM, "check")
        return
    with tempfile.TemporaryDirectory(dir=PCM.parent) as tmp:
        stage = Path(tmp)
        include = Path("/usr/include")
        if mirror or not (include / "pulse/pulseaudio.h").exists():
            if offline:
                raise RuntimeError(
                    "Update the sound client first with python3 tools/setup.py --audio-only."
                )
            packages_in(stage, ("libpulse-dev",), mirror)
            [package] = stage.glob("libpulse-dev_*.deb")
            execute("dpkg-deb", "-x", package, stage / "sdk")
            include = stage / "sdk/usr/include"
        binary = stage / "codi-pcm"
        execute(
            "cc",
            "-O2",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fstack-protector-strong",
            "-D_FORTIFY_SOURCE=3",
            "-fPIE",
            "-pie",
            "-Wl,-z,relro,-z,now",
            "-I" + str(include),
            source,
            "-l:libpulse.so.0",
            "-o",
            binary,
        )
        binary.chmod(0o700)
        execute(binary, "check")
        os.replace(binary, PCM)
        write_private(stamp, tag + "\n")


def cpu_flags(mirror, stage):
    if mirror is None:
        return ["-DGGML_NATIVE=ON"]
    return [
        "-DGGML_NATIVE=OFF",
        "-DGGML_AVX512=OFF",
        f"-DCMAKE_C_FLAGS=-march=x86-64-v3 {shlex.quote(f'-ffile-prefix-map={stage}=.')}",
        f"-DCMAKE_CXX_FLAGS=-march=x86-64-v3 {shlex.quote(f'-ffile-prefix-map={stage}=.')}",
    ]


def build_nemo(archives, *, mirror=None):
    tag = "-".join(e[1][:14] for e in MANIFEST if e[0].startswith("nemo-"))
    stamp = NEMO.parent / "build-id"
    files = ("nemo-speech", "libnemo_speech_asr.so", "libsentencepiece.so.0")
    if (
        stamp.is_file()
        and stamp.read_text().strip() == tag
        and all((stamp.parent / f).is_file() for f in files)
    ):
        return
    with tempfile.TemporaryDirectory(prefix="nemo-", dir=DATA) as tmp:
        stage = Path(tmp)
        source = extract(archives["nemo-src.tar.gz"], stage / "source")
        llama = extract(archives["nemo-llama-src.tar.gz"], stage / "ggml")
        # NeMo-Speech patches a copy of its own pinned llama.cpp submodule.
        submodule = source / "llama.cpp"
        if submodule.is_dir():
            submodule.rmdir()
        llama.rename(submodule)
        env, flags = build_env(stage, ("libsentencepiece0", "libsentencepiece-dev"), mirror=mirror)
        build = stage / "build"
        execute(
            "cmake",
            "-S",
            source,
            "-B",
            build,
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_SKIP_RPATH=ON",
            "-DBUILD_SHARED_LIBS=OFF",
            *cpu_flags(mirror, stage),
            "-DGGML_VULKAN=ON",
            "-DGGML_CUDA=OFF",
            "-DNEMO_SPEECH_BUILD_DIAR=ON",
            "-DNEMO_SPEECH_BUILD_ASR=ON",
            "-DNEMO_SPEECH_BUILD_TTS=OFF",
            "-DNEMO_SPEECH_BUILD_MIC_CAPTURE=OFF",
            "-DBUILD_TESTING=OFF",
            *flags,
            env=env,
        )
        execute("cmake", "--build", build, "--target", "nemo-speech", "-j", "4", env=env)
        sdk = stage / "sdk/usr"
        bundle = private(stage / "runtime")
        for name in files:
            root = sdk / "lib/x86_64-linux-gnu" if name.startswith("libsentence") else build / "bin"
            shutil.copy2(root / name, bundle / name)
        for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
            shutil.copyfile(source / name, bundle / name)
        shutil.copyfile(submodule / "LICENSE", bundle / "LICENSE-llama.cpp")
        shutil.copyfile(sdk / "share/doc/libsentencepiece0/copyright", bundle / "LICENSE-sentencepiece")
        execute(
            bundle / NEMO.name,
            "diarize",
            "--help",
            env=dict(os.environ, LD_LIBRARY_PATH=str(bundle)),
            stdout=subprocess.DEVNULL,
        )
        private(NEMO.parent)
        for src in bundle.iterdir():
            src.replace(NEMO.parent / src.name)
        write_private(stamp, tag + "\n")


def build_engines(archives, *, mirror=None):
    tag = "-".join(e[1][:14] for e in MANIFEST if e[0] in {"llama.tar.gz", "whisper-src.tar.gz"})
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
        env, sdk_flags = build_env(stage, mirror=mirror)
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
            *cpu_flags(mirror, stage),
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


def prepare_ocr(*, mirror=None):
    """Keep the Ubuntu OCR binary and its English data private to this app."""
    dest = TOOLS / "ocr"
    if not (dest / "usr/bin/tesseract").is_file():
        with tempfile.TemporaryDirectory(prefix="ocr-", dir=DATA) as temp:
            stage = Path(temp)
            packages_in(
                stage,
                ("tesseract-ocr", "libtesseract5", "tesseract-ocr-eng", "libleptonica6", "libgif7"),
                mirror,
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
    execute(
        "uv",
        "pip",
        "install",
        "--python",
        ENV / "bin/python",
        "--require-hashes",
        "--only-binary",
        ":all:",
        "-r",
        LOCK,
    )
    execute(
        ENV / "bin/python",
        "-c",
        "import gi, cairo, websockets, piper_tts, sherpa_onnx; gi.require_version('Gtk','3.0')",
    )


def launcher(app, python):
    # Resolve a candidate against the caller's directory before entering the
    # private app directory. Only the validation command accepts a file path.
    return (
        "#!/bin/sh\nset -eu\numask 077\nunset PYTHONPATH PYTHONHOME\n"
        'if [ "$#" = 1 ]; then\n'
        '    case "$1" in --check-policy=?*) set -- --check-policy "${1#*=}";; esac\n'
        "fi\n"
        'if [ "$#" = 2 ] && [ "$1" = --check-policy ]; then\n'
        '    case "$2" in /*|-*|"") ;; *) set -- "$1" "$PWD/$2";; esac\n'
        "fi\n"
        f"cd {shlex.quote(str(app))}\n"
        f'exec {shlex.quote(str(python))} -s -m codi_voice "$@"\n'
    )


def launchers(panel_mic=None):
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
    write_private(script, launcher(APP, ENV / "bin/python"))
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
    print("Quick Dictation microphone", panel.configure(appdir / panel.ITEM, panel_mic))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, help="use verified local model and engine archives")
    parser.add_argument("--prepare-only", action="store_true", help="install dependencies only")
    parser.add_argument("--audio-only", action="store_true", help="build the fixed-device sound client")
    parser.add_argument(
        "--panel-mic",
        action=argparse.BooleanOptionalAction,
        help="pin Quick Dictation on Xfce (default once per personal installation). Use --no-panel-mic to skip.",
    )
    parser.add_argument("--app-only", action="store_true", help="refresh an existing installation")
    parser.add_argument(
        "--speech-only",
        action="store_true",
        help="add verified LibriTTS voices and local speech detection to an existing install",
    )
    args = parser.parse_args()
    if os.geteuid() == 0 or platform.machine() != "x86_64" or sys.platform != "linux":
        parser.error("Run as a regular user on x86-64 Linux.")
    os.umask(0o077)
    prepare()
    for p in (MODELS, TOOLS, CACHE_FILES):
        private(p)
    if args.audio_only:
        if args.app_only or args.prepare_only or args.speech_only:
            parser.error("Use --audio-only separately.")
        build_pcm()
        return
    build_pcm(offline=args.app_only)
    if args.speech_only:
        if args.app_only or args.prepare_only:
            parser.error("Use --speech-only separately.")
        for entry in MANIFEST:
            if entry[0].startswith("en_US-libritts-") or entry[0] == "silero_vad.onnx":
                fetch(entry, args.artifacts)
        print("Verified LibriTTS voices and local speech detection. Restart Codi Voice.")
        return
    if not args.app_only:
        python_env()
        archives = {e[0]: fetch(e, args.artifacts) for e in MANIFEST}
        prepare_speakers(archives)
        build_engines(archives)
        build_nemo(archives)
        prepare_ocr()
        print("Offline models and engines are ready.")
    if not args.prepare_only:
        if not (ENV / "bin/python").exists():
            parser.error("Run setup without --app-only first.")
        launchers(args.panel_mic)
        print("Open Codi Voice in the applications menu.")


if __name__ == "__main__":
    main()
