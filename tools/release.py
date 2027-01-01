#!/usr/bin/python3
"""Assemble an unsigned, offline Codi Voice release from a fresh build."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import codi_admin as admin
import offline
import setup

from codi_voice import __version__, paths

ROOT = HERE.parent
SEGMENT = "sherpa-onnx-pyannote-segmentation-3-0"
ENGINE_FILES = {
    "pulse": ("codi-pcm", "source.sha256"),
    "whisper": (
        "whisper-cli",
        "libwhisper.so.1",
        "libggml.so.1",
        "libggml-cpu.so.1",
        "libggml-base.so.1",
        "libggml-vulkan.so.1",
    ),
    "llama": (
        "llama-server",
        "libllama-server-impl.so",
        "libllama-common.so.1",
        "libmtmd.so.1",
        "libllama.so.1",
        "libggml.so.1",
        "libggml-base.so.1",
        "libggml-vulkan.so",
        "LICENSE",
    ),
    "nemo": (
        "nemo-speech",
        "libnemo_speech_asr.so",
        "libsentencepiece.so.0",
        "NOTICE",
        "LICENSE",
        "LICENSE-llama.cpp",
        "LICENSE-sentencepiece",
        "THIRD_PARTY_NOTICES.md",
    ),
    "ocr/usr": (
        "bin/tesseract",
        "lib/x86_64-linux-gnu/libtesseract.so.5",
        "lib/x86_64-linux-gnu/libleptonica.so.6",
        "lib/x86_64-linux-gnu/libgif.so.7",
        "share/tesseract-ocr/5/tessdata/eng.traineddata",
        "share/tesseract-ocr/5/tessdata/configs/tsv",
        *(
            f"share/doc/{lib}/copyright"
            for lib in ("tesseract-ocr", "tesseract-ocr-eng", "libtesseract5", "libleptonica6", "libgif7")
        ),
    ),
}


def checksum(file):
    if file.is_symlink() or not file.is_file():
        raise ValueError("Bundle data must be regular files.")
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def add(src, dest, *, within=None):
    if within:
        src = src.resolve(strict=True)
        if not src.is_relative_to(within.resolve(strict=True)):
            raise ValueError("Runtime link leaves the engine directory.")
    if src.is_symlink() or not src.is_file() or dest.exists():
        raise ValueError(f"Unexpected release input {src.name}.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def capture_runtime(runtime, inputs, out):
    build_inputs = json.loads((runtime / "native.json").read_bytes())
    if build_inputs != offline.receipt(runtime / "engines", admin.TARGET):
        raise ValueError("Rebuild the native runtime. The recipe, build environment or binaries changed.")
    add(runtime / "native.json", out / "inputs/native.json")
    models = {name: digest for name, digest, _ in setup.MANIFEST if ".tar." not in name}
    models.update(
        {
            SEGMENT + "/model.onnx": "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
            SEGMENT + "/LICENSE": "14d7016ad68e7394d6e6b78d96cc2ae431c905287b89674cfdf021e79e62b8ba",
        }
    )
    if (runtime / "models" / paths.PARAKEET.name).exists():
        models[paths.PARAKEET.name] = paths.PARAKEET_DIGEST
    for name, digest in models.items():
        add(runtime / "models" / name, out / "models" / name)
        if checksum(out / "models" / name) != digest:
            raise ValueError(f"Unexpected model or configuration {name}.")
    source = runtime / "engines"
    if (source / "pulse/source.sha256").read_text().strip() != checksum(HERE / "codi-pcm.c"):
        raise ValueError("Rebuild the audio client with this source.")
    for family, names in ENGINE_FILES.items():
        for name in names:
            add(source / family / name, out / "engines" / family / name, within=source / family)
    for file in sorted((source / "llama").glob("libggml-cpu-*.so")):
        add(file, out / "engines/llama" / file.name)
    if not (out / "engines/llama/libggml-cpu-x64.so").is_file():
        raise ValueError("Missing CPU backend.")
    for f in (out / "engines").rglob("*"):
        if (
            f.is_file()
            and checksum(f) != build_inputs["engines"][f.relative_to(out / "engines").as_posix()]
        ):
            raise ValueError("The native runtime changed while packaging.")
    archive = inputs / "files/whisper-src.tar.gz"
    if checksum(archive) != next(d for n, d, _ in setup.MANIFEST if n == archive.name):
        raise ValueError("The verified Whisper source is required.")
    with tarfile.open(archive) as src:
        [license_file] = [m for m in src if m.isfile() and re.fullmatch("[^/]+/LICENSE", m.name)]
        (out / "engines/whisper/LICENSE").write_bytes(src.extractfile(license_file).read())


def populate_python(inputs, stage, out):
    report = stage / "report.json"
    setup.execute(
        "/usr/bin/python3",
        "-I",
        "-m",
        "pip",
        "--isolated",
        "install",
        "--ignore-installed",
        "--disable-pip-version-check",
        "--no-compile",
        "--no-cache-dir",
        "--no-index",
        "--find-links",
        inputs / "wheels",
        "--only-binary=:all:",
        "--require-hashes",
        "--report",
        report,
        "--target",
        out / "python",
        "-r",
        setup.LOCK,
    )
    scripts = out / "python/bin"
    if scripts.exists():
        shutil.rmtree(scripts)
    wheels = []
    for row in json.loads(report.read_bytes())["install"]:
        pkg = row["metadata"]
        source = row["download_info"]
        uri = urlsplit(source["url"])
        wheel = Path(unquote(uri.path))
        if (
            uri.scheme != "file"
            or wheel.parent.resolve() != (inputs / "wheels").resolve()
            or wheel.suffix != ".whl"
        ):
            raise ValueError("The release requires local wheels.")
        digest = source["archive_info"]["hashes"]["sha256"]
        if checksum(wheel) != digest:
            raise ValueError("A wheel changed while installing.")
        name = re.sub(r"[-_.]+", "-", pkg["name"]).lower()
        wheels.append(dict(name=name, version=pkg["version"], file=wheel.name, sha256=digest))
    expected = {s.split()[0] for s in setup.LOCK.read_text().splitlines() if s and s[0].isalnum()}
    if {row["name"] + "==" + row["version"] for row in wheels} != expected:
        raise ValueError("Wheel installation did not match the complete runtime lock.")
    return sorted(wheels, key=lambda i: i["name"])


def source(out, wheels):
    for f in sorted((ROOT / "codi_voice").glob("*.py")):
        add(f, out / "app/codi_voice" / f.name)
    add(ROOT / "codi_voice/style.css", out / "app/codi_voice/style.css")
    add(ROOT / "assets/codi-voice.svg", out / "app/codi-voice.svg")
    for name in ("launch", "bootstrap.py"):
        add(HERE / "managed" / name, out / name)
    text = (
        (ROOT / "assets/codi-voice.desktop.in")
        .read_text()
        .replace("@COMMAND@", str(admin.BIN))
        .replace("@ICON@", str(admin.ACTIVE / "app/codi-voice.svg"))
    )
    (out / "codi-voice.desktop").write_text(text)
    for name in ("runtime-requirements.txt", "ubuntu-26.04.json", "artifacts.json"):
        add(HERE / name, out / "inputs" / name)
    inputs = dict(
        target=admin.TARGET,
        python=platform.python_version(),
        wheels=wheels,
        recipe={
            name: checksum(HERE / name)
            for name in (
                "offline.py",
                "setup.py",
                "release.py",
                "codi_admin.py",
                "managed/launch",
                "managed/bootstrap.py",
                "codi-pcm.c",
                "prepare_parakeet.py",
                "converter-requirements.txt",
            )
        },
        external=[
            "Python",
            "GTK 3",
            "GObject Introspection",
            "Pycairo",
            "X11",
            "VTE",
            "PulseAudio compatibility",
            "Vulkan loader and driver",
            "Ubuntu runtime libraries",
            "Optional app servers and SSH",
        ],
    )
    (out / "inputs/build.json").write_bytes(admin.canonical(inputs))


def inventory(out):
    files = {}
    for f in sorted(out.rglob("*")):
        if f.is_symlink():
            raise ValueError("Unexpected link in release.")
        if not f.is_dir():
            name = f.relative_to(out).as_posix()
            files[name] = {"bytes": f.stat().st_size, "sha256": checksum(f)}
    return files


def sbom(files, wheels):
    components = []

    def add_component(kind, name, digest, **values):
        components.append(
            {
                "type": kind,
                "bom-ref": kind + "/" + name,
                "name": name,
                "hashes": [{"alg": "SHA-256", "content": digest}],
                **values,
            }
        )

    for part in wheels:
        name, version = part["name"], part["version"]
        add_component(
            "library",
            name,
            part["sha256"],
            version=version,
            purl=f"pkg:pypi/{name}@{version}",
            properties=[dict(name="codi:wheel", value=part["file"])],
        )
    for name, item in sorted(files.items()):
        if name.endswith((".bin", ".gguf", ".onnx", ".traineddata")) and name.startswith(
            ("models/", "engines/")
        ):
            add_component("machine-learning-model", name, item["sha256"])
        elif name in admin.EXECUTABLES or (name.startswith("engines/") and ".so" in name):
            add_component("file", name, item["sha256"])
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "bom-ref": "codi-voice",
                "name": "Codi Voice",
                "version": __version__,
            }
        },
        "components": components,
    }


def assemble(runtime, inputs, dest):
    if dest.exists() or dest.is_symlink():
        raise ValueError("Choose a new release directory.")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".assemble-") as tmp:
        stage = Path(tmp)
        out = stage / "release"
        out.mkdir(mode=0o700)
        wheels = populate_python(inputs, stage, out)
        source(out, wheels)
        capture_runtime(runtime, inputs, out)
        files = inventory(out)
        bom = out / "sbom.cdx.json"
        bom.write_bytes(admin.canonical(sbom(files, wheels)))
        files[bom.name] = dict(bytes=bom.stat().st_size, sha256=checksum(bom))
        data = admin.canonical(
            dict(app="codi-voice", format=1, version=__version__, target=admin.TARGET, files=files)
        )
        approved = hashlib.sha256(data).hexdigest()
        admin.manifest(data, approved)
        (out / "manifest.json").write_bytes(data)
        out.rename(dest)
        print(f"Unsigned release {__version__} for {admin.TARGET}. {len(files)} files.")
        print(f"Manifest SHA-256  {approved}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("runtime", "inputs", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Use a regular build account.")
    os.umask(0o077)
    admin.platform_check()
    assemble(args.runtime.absolute(), args.inputs.absolute(), args.output.absolute())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Assembly failed. {exc}") from None
