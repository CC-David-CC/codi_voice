#!/usr/bin/python3 -IBS
"""Stage, verify and activate signed Codi Voice releases. Uses only the standard library."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path

BASE = Path("/opt/codi-voice")
VERSIONS = BASE / "releases"
ACTIVE = BASE / "current"
TRUST = Path("/etc/codi-voice/releases.gpg")
POLICY = Path("/etc/codi-voice/policy.json")
BIN = Path("/usr/local/bin/codi-voice")
DESKTOP = Path("/usr/local/share/applications/codi-voice.desktop")
TARGET = "ubuntu-26.04-x86-64-v3-cpython314"
METADATA = ("manifest.json", "manifest.sig")
MAX_MANIFEST = 8 << 20
MAX_SIZE = 10 << 30
MAX_FILES = 25000
DIRECTORY = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
REGULAR = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
EXECUTABLES = {
    "launch",
    "engines/ocr/usr/bin/tesseract",
    "engines/nemo/nemo-speech",
    "engines/pulse/codi-pcm",
    "engines/whisper/whisper-cli",
    "engines/llama/llama-server",
}
REQUIRED = EXECUTABLES | {
    "bootstrap.py",
    "codi-voice.desktop",
    "app/codi_voice/__init__.py",
    "app/codi_voice/__main__.py",
    "app/codi_voice/policy.py",
    "app/codi_voice/policy_schema.py",
    "app/codi-voice.svg",
    "sbom.cdx.json",
    "inputs/build.json",
    "inputs/native.json",
    "models/ggml-small.en-q5_1.bin",
    "models/en_US-ljspeech-medium.onnx",
}


class Invalid(ValueError):
    pass


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def digest(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise Invalid("Specify the complete SHA-256 digest of the approved release manifest.")
    return value


def name_ok(name):
    if not isinstance(name, str) or not 0 < len(name) <= 500 or len(name.split("/")) > 32:
        return False
    if name not in REQUIRED and name.split("/")[0] not in {"app", "python", "engines", "models", "inputs"}:
        return False
    return all(
        part not in {"", ".", "..", "__pycache__"}
        and not part.endswith((".pyc", ".pth"))
        and part.isprintable()
        and "\\" not in part
        and len(part.encode()) <= 240
        for part in name.split("/")
    )


def manifest(data, approved):
    if len(data) > MAX_MANIFEST or hashlib.sha256(data).hexdigest() != digest(approved):
        raise Invalid("Manifest does not match the approved digest.")
    obj = json.loads(data)
    if (
        not isinstance(obj, dict)
        or set(obj) != {"format", "app", "version", "target", "files"}
        or data != canonical(obj)
    ):
        raise Invalid("Expected a canonical release manifest.")
    if (
        type(obj["format"]) is not int
        or obj["format"] != 1
        or obj["app"] != "codi-voice"
        or obj["target"] != TARGET
    ):
        raise Invalid("Incompatible release target or format.")
    if not isinstance(obj["version"], str) or not re.fullmatch(
        r"\d{1,4}\.\d{1,4}\.\d{1,4}", obj["version"], re.ASCII
    ):
        raise Invalid("Invalid release version.")
    files = obj["files"]
    if not isinstance(files, dict) or len(files) > MAX_FILES or not REQUIRED <= files.keys():
        raise Invalid("Invalid release inventory or missing required files.")
    total = 0
    for name, item in files.items():
        if not name_ok(name) or any(str(p) in files for p in Path(name).parents):
            raise Invalid("Invalid or conflicting file path in release.")
        if not isinstance(item, dict) or set(item) != {"bytes", "sha256"} or type(item["bytes"]) is not int:
            raise Invalid("Invalid file record.")
        digest(item["sha256"])
        total += item["bytes"]
        if item["bytes"] < int(name in REQUIRED) or total > MAX_SIZE:
            raise Invalid("Invalid release size.")
    return obj


def trusted(path, *, folder=False):
    """Require real root-owned directories at every step to the given trusted path."""
    for node in (*reversed(path.parents), path):
        info = node.lstat()
        valid_type = stat.S_ISDIR(info.st_mode) if node != path or folder else stat.S_ISREG(info.st_mode)
        if not valid_type or info.st_uid != 0 or info.st_mode & 0o022:
            raise Invalid(f"Untrusted administrator path {node}")


def ensure(path):
    if path.exists():
        trusted(path, folder=True)
        return
    ensure(path.parent)
    path.mkdir(mode=0o755)
    path.chmod(0o755)


@contextmanager
def opened(parent, name):
    """Source paths can be removable media. Never follow a link while copying."""
    fd = os.dup(parent)
    try:
        parts = name.split("/")
        for part in parts[:-1]:
            child = os.open(part, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(parts[-1], REGULAR, dir_fd=fd), "rb") as reader:
            info = os.fstat(reader.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Invalid("Expected a regular file with no other links.")
            yield reader, info
    finally:
        os.close(fd)


def read_small(parent, name, size):
    with opened(parent, name) as (stream, info):
        if not 0 < info.st_size <= size:
            raise Invalid(f"Check {name} size.")
        value = stream.read(size + 1)
        if len(value) != info.st_size:
            raise Invalid(f"Check {name} size.")
        return value


def signature(data, sig):
    trusted(TRUST)
    if not TRUST.stat().st_size:
        raise Invalid("No release keys installed.")
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        root = Path(temp)
        for name, content in zip(METADATA, (data, sig), strict=True):
            (root / name).write_bytes(content)
        result = subprocess.run(
            [
                "/usr/bin/gpgv",
                "--homedir",
                temp,
                "--keyring",
                str(TRUST),
                str(root / METADATA[1]),
                str(root / METADATA[0]),
            ],
            timeout=30,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=temp,
            env={"PATH": "/usr/bin:/bin", "LANG": "C"},
        )
        if result.returncode:
            raise Invalid("This release lacks a valid signature from the administrator keyring.")


def signed(parent, approved):
    data = read_small(parent, METADATA[0], MAX_MANIFEST)
    sig = read_small(parent, METADATA[1], 128 * 1024)
    if hashlib.sha256(data).hexdigest() != digest(approved):
        raise Invalid("Manifest does not match the approved digest.")
    signature(data, sig)
    return manifest(data, approved), data, sig


def mode(name):
    return 0o555 if name in EXECUTABLES else 0o444


def sync_dir(path):
    fd = os.open(path, DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def complete(stream, name):
    stream.flush()
    os.fchmod(stream.fileno(), mode(name))
    os.fsync(stream.fileno())


def transfer(parent, name, expected, target=None):
    """Read each payload once and verify exactly the data written to the new tree."""
    with opened(parent, name) as (source, info):
        if info.st_size != expected["bytes"]:
            raise Invalid(f"Unexpected file size for {name}")
        if not target and (info.st_uid != 0 or stat.S_IMODE(info.st_mode) != mode(name)):
            raise Invalid(f"Incorrect owner or permissions for {name}")
        if target:
            (target / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (target / name).open("xb") if target else nullcontext(None) as out:
            checksum = hashlib.sha256()
            remaining = info.st_size
            while remaining:
                block = source.read(min(remaining, 1024 * 1024))
                if not block:
                    raise Invalid(f"Incomplete file {name}")
                remaining -= len(block)
                checksum.update(block)
                if out:
                    out.write(block)
            if source.read(1) or checksum.hexdigest() != expected["sha256"]:
                raise Invalid(f"Checksum failed for {name}")
            if out:
                complete(out, name)


def paths(files):
    return {str(f) for name in files for f in Path(name).parents}


def verify(approved):
    root = VERSIONS / digest(approved)
    trusted(root, folder=True)
    fd = os.open(root, DIRECTORY)
    try:
        obj, _, _ = signed(fd, approved)
        files = obj["files"]
        folders = paths(files)
        allowed = set(files) | set(METADATA)

        def fail(exc):
            raise exc

        for folder, _dirs, children in root.walk(on_error=fail, follow_symlinks=False):
            info = folder.lstat()
            if (
                folder.relative_to(root).as_posix() not in folders
                or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != 0
                or stat.S_IMODE(info.st_mode) != 0o755
            ):
                raise Invalid("Unexpected or writable release directory.")
            for child in children:
                path = folder / child
                name = path.relative_to(root).as_posix()
                info = path.lstat()
                if (
                    not stat.S_ISREG(info.st_mode)
                    or name not in allowed
                    or info.st_uid != 0
                    or stat.S_IMODE(info.st_mode) != mode(name)
                ):
                    raise Invalid("Unexpected file, owner or permissions in installed release.")
        for name, entry in files.items():
            transfer(fd, name, entry)
        return obj
    finally:
        os.close(fd)


def stage(source, approved):
    dest = VERSIONS / digest(approved)
    if dest.exists() or dest.is_symlink():
        raise Invalid("This digest is already staged. Run verify before activation.")
    fd = os.open(source, DIRECTORY)
    try:
        obj, data, sig = signed(fd, approved)
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=VERSIONS) as temp:
            folder = Path(temp) / "payload"
            folder.mkdir(mode=0o700)
            for name, content in zip(METADATA, (data, sig), strict=True):
                with (folder / name).open("xb") as out:
                    out.write(content)
                    complete(out, name)
            for name, entry in obj["files"].items():
                transfer(fd, name, entry, folder)
            for sub in sorted(paths(obj["files"]), key=len, reverse=True):
                (folder / sub).chmod(0o755)
                sync_dir(folder / sub)
            folder.rename(dest)
            sync_dir(VERSIONS)
            return obj
    finally:
        os.close(fd)


def current():
    if not ACTIVE.is_symlink():
        raise Invalid("No active release link.")
    value = os.readlink(ACTIVE)
    if not value.startswith("releases/") or ACTIVE.lstat().st_uid != 0:
        raise Invalid("The active path was not created by this installer.")
    return digest(value.removeprefix("releases/"))


def check_policy(obj):
    """Use the independently provisioned validator, never code from a staged build."""
    helper = Path(__file__).absolute().with_name("policy_schema.py")
    trusted(helper)
    expected = obj["files"]["app/codi_voice/policy_schema.py"]["sha256"]
    if hashlib.sha256(helper.read_bytes()).hexdigest() != expected:
        raise Invalid("Provision the matching, reviewed policy validator before activation.")
    sys.path.append(str(helper.parent))
    try:
        from policy_schema import MAX_POLICY, parse
    finally:
        sys.path.pop()
    trusted(POLICY)
    with POLICY.open("rb") as cfg:
        parse(cfg.read(MAX_POLICY + 1))


def activate(approved, obj):
    check_policy(obj)
    if ACTIVE.exists() or ACTIVE.is_symlink():
        current()
    links = {BIN: ACTIVE / "launch", DESKTOP: ACTIVE / "codi-voice.desktop"}
    for link, target in links.items():
        ensure(link.parent)
        if link.exists() or link.is_symlink():
            if not link.is_symlink() or link.lstat().st_uid != 0 or os.readlink(link) != str(target):
                raise Invalid(f"Refusing to replace an unrelated path at {link}.")
    for link, target in links.items():
        if not link.is_symlink():
            link.symlink_to(target)
            sync_dir(link.parent)
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        new = Path(temp) / "current"
        new.symlink_to(Path("releases") / digest(approved))
        new.replace(ACTIVE)
        sync_dir(BASE)


def platform_check():
    info = platform.freedesktop_os_release()
    if (
        info["ID"] != "ubuntu"
        or info["VERSION_ID"] != "26.04"
        or platform.machine() != "x86_64"
        or sys.version_info[:2] != (3, 14)
    ):
        raise Invalid("Use Ubuntu 26.04 on x86-64 with system Python 3.14.")
    arches = subprocess.check_output(
        ["/lib64/ld-linux-x86-64.so.2", "--help"], env={"LC_ALL": "C"}, text=True
    )
    if "x86-64-v3 (supported, searched)" not in arches:
        raise Invalid("This release requires an x86-64-v3 processor.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    install = actions.add_parser("stage", help="copy and verify a signed build without switching versions")
    install.add_argument("directory", type=Path)
    install.add_argument("digest")
    actions.add_parser("verify", help="check the whole installed release").add_argument(
        "digest", nargs="?", default="current"
    )
    actions.add_parser(
        "activate", help="verify and select a new or previously staged release"
    ).add_argument("digest")
    args = parser.parse_args()
    if os.geteuid() != 0 or not (
        sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
    ):
        parser.error("Administrators must run this trusted script with /usr/bin/python3 -I -B -S.")
    os.umask(0o077)
    trusted(Path(__file__).absolute())
    platform_check()
    ensure(BASE)
    lock = os.open(BASE, DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ensure(VERSIONS)
        selected = (
            current() if args.action == "verify" and args.digest == "current" else digest(args.digest)
        )
        if args.action == "stage":
            obj = stage(args.directory, selected)
        else:
            obj = verify(selected)
            if args.action == "activate":
                activate(selected, obj)
        print(f"{args.action} OK  {obj['version']}  {selected}  {len(obj['files'])} verified files")
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RecursionError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Release rejected. {exc}") from None
