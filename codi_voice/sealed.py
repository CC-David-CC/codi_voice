"""One authenticated, encrypted message per local project backup.

The file contains a version, random salt, random IV, ciphertext and full tag.
Never parse or expose decrypted bytes before finalize() authenticates the file.
No keys or passphrases are saved alongside the backup.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import stat
import tempfile
from pathlib import Path

from . import paths, policy, wave_io
from .engine import check

MAGIC = b"CODI-BACKUP\x00\x01"
SALT = 16
IV = 12
TAG = 16
HEADER = len(MAGIC) + SALT + IV
BLOCK = 1024 * 1024
MAX_BODY = 16 * 1024**3
RESERVE = 128 * 1024**2
UNAVAILABLE = "Backups require Ubuntu's python3-cryptography package with Argon2id and AES-GCM support."
INVALID = "Cannot verify the backup. Check the passphrase and file, or use another copy."


def password(value):
    if not isinstance(value, str) or len(value) > 512 or "\x00" in value or len(value.strip()) < 15:
        raise ValueError("Use a unique passphrase of 15 to 512 characters.")
    return value.encode("utf-8")


def context(header, secret, tag=None):
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    except ImportError as exc:
        raise RuntimeError(UNAVAILABLE) from exc
    if len(header) != HEADER or not header.startswith(MAGIC):
        raise ValueError(INVALID)
    try:
        derive = Argon2id(
            salt=header[len(MAGIC) : -IV], length=32, iterations=3, lanes=4, memory_cost=65536
        )
        key = derive.derive(password(secret))
        algo = Cipher(algorithms.AES256(key), modes.GCM(header[-IV:], tag))
        ctx = algo.encryptor() if tag is None else algo.decryptor()
        ctx.authenticate_additional_data(header)
        return ctx
    except UnsupportedAlgorithm as exc:
        raise RuntimeError(UNAVAILABLE) from exc


def room(root, amount):
    if shutil.disk_usage(root).free < amount + RESERVE:
        raise ValueError(f"Free space needed here · {(amount + RESERVE + 1024**2 - 1) // 1024**2:,} MiB.")


def decrypt(stream, secret, stop, progress, out=None):
    check(stop)
    before = wave_io.identity(stream)
    remaining = total = before[2] - HEADER - TAG
    if not 0 < total <= MAX_BODY:
        raise ValueError(INVALID)
    stream.seek(0)
    header = stream.read(HEADER)
    stream.seek(-TAG, os.SEEK_END)
    tag = stream.read(TAG)
    if len(tag) != TAG:
        raise ValueError(INVALID)
    cipher = context(header, secret, tag)
    from cryptography.exceptions import InvalidTag

    stream.seek(HEADER)
    while remaining:
        check(stop)
        data = stream.read(min(BLOCK, remaining))
        if not data:
            raise ValueError(INVALID)
        plain = cipher.update(data)
        if out is not None:
            out.write(plain)
        remaining -= len(data)
        progress(total - remaining, total)
    try:
        last = cipher.finalize()
    except InvalidTag as exc:
        raise ValueError(INVALID) from exc
    if out is not None:
        out.write(last)
    if before != wave_io.identity(stream):
        raise ValueError("The backup changed while it was being checked. Open it again.")
    check(stop)


def unlock(path, secret, stop, progress):
    """Return a private, unnamed file at offset zero, only after full authentication."""
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BODY + HEADER + TAG:
            raise ValueError(INVALID)
        if stream.read(len(MAGIC)) != MAGIC:
            raise ValueError("Choose a Codi Voice version 1 backup.")
        room(paths.RECORDINGS, info.st_size)
        out = tempfile.TemporaryFile(dir=paths.RECORDINGS)
        try:
            decrypt(stream, secret, stop, progress, out)
            out.seek(0)
            return out
        except BaseException:
            out.close()
            raise


def publish(source, target):
    """Publish a complete file only if the destination name is still free."""
    # On Linux RENAME_NOREPLACE works on removable filesystems without hard links.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    cwd = -100
    if rename(cwd, os.fsencode(source), cwd, os.fsencode(target), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def create(path, secret, stop, produce, progress):
    """Encrypt while reading the original. Re-read, authenticate and publish once."""
    check(stop)
    if os.path.lexists(path):
        raise FileExistsError("Choose a new name for the backup.")
    header = MAGIC + os.urandom(SALT + IV)
    cipher = context(header, secret)
    check(stop)
    fd, scratch = tempfile.mkstemp(prefix=".codi-", suffix=".partial", dir=path.parent)
    identity = os.fstat(fd)
    published = False
    try:
        with os.fdopen(fd, "w+b") as stream:
            stream.write(header)
            size = 0

            def write(block):
                nonlocal size
                check(stop)
                size += len(block)
                if size > MAX_BODY:
                    raise ValueError("This backup exceeds the 16 GiB project limit.")
                stream.write(cipher.update(block))

            produce(write)
            stream.write(cipher.finalize())
            stream.write(cipher.tag)
            stream.flush()
            os.fsync(fd)
            decrypt(stream, secret, stop, progress)
            check(stop)
            if not os.path.samestat(os.fstat(fd), os.lstat(scratch)):
                raise RuntimeError("The backup location changed. Choose another folder.")
            policy.require_current()
            publish(scratch, path)
            published = True
        try:
            paths.sync_directory(path.parent)
        except OSError as exc:
            raise RuntimeError("Backup created. Verify it before disconnecting this drive.") from exc
        return path
    finally:
        # Do not unlink a replacement file after the final rename.
        if not published:
            try:
                if os.path.samestat(identity, os.lstat(scratch)):
                    Path(scratch).unlink(missing_ok=True)
            except FileNotFoundError:
                pass
