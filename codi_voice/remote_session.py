"""Small stdlib helper sent over authenticated SSH. No installation or login files.

Only the SSH client's stdin keeps the optional foreground server alive. The
remote process can also attach to an existing private daemon via a short link.
"""

from __future__ import annotations

import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path


def emit(data):
    print(json.dumps(data), flush=True)


def info():
    home = Path.home()
    base = home / "Projects"
    candidates = []
    if base.is_dir():
        candidates = sorted(
            str(p)
            for p in base.iterdir()
            if p.is_dir() and not p.is_symlink() and not p.name.startswith(".") and p.name.isprintable()
        )[:200]
    return {"home": str(home), "projects": candidates, "exists": base.is_dir()}


def create_projects():
    base = Path.home() / "Projects"
    base.mkdir(mode=0o700, exist_ok=True)
    return info()


def validate(roots):
    for name in roots:
        p = Path(name)
        if (
            not p.is_dir()
            or not p.is_absolute()
            or str(p.resolve()) != name
            or not os.access(p, os.W_OK | os.X_OK)
        ):
            return False
    return bool(roots)


def require_private(path):
    stat = path.lstat()
    if path.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise ValueError("A private directory is required.")


def existing(daemon):
    if not daemon.is_socket():
        return None
    real = daemon.resolve(strict=True)
    require_private(daemon.parent)
    require_private(real.parent)
    if any(p.lstat().st_uid != os.getuid() for p in (daemon, real)):
        raise ValueError("The app server is owned by another account.")
    return real


def start(product, socket):
    launchers = ("qcodex-pilot", "qcodex") if product == "QCodex" else ("codex",)
    for name in launchers:
        exe = Path.home() / ".local" / "bin" / name
        if exe.is_file() and os.access(exe, os.X_OK):
            return subprocess.Popen(
                [str(exe), "app-server", "--listen", "unix://" + str(socket)],
                cwd=Path.home(),
                env={k: v for k, v in os.environ.items() if k not in ("CODEX_HOME", "QCODEX_HOME")},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    raise ValueError("Launcher unavailable.")


def serve(product, directory):
    if product not in ("Codex", "QCodex") or not re.fullmatch(r"/tmp/codi-voice-[a-f0-9]{24}", directory):
        raise ValueError("Invalid session.")
    profile = Path.home() / (".codex" if product == "Codex" else ".local/share/qcodex/codex-home")
    live = existing(profile / "app-server-control/app-server-control.sock")
    folder = Path(directory)
    folder.mkdir(mode=0o700)
    link = folder / "rpc"
    proc = None

    def stop(*_):
        raise SystemExit()

    try:
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, stop)
        if live:
            link.symlink_to(live)
        else:
            proc = start(product, link)
        deadline = time.monotonic() + 40
        announced = False
        while not proc or proc.poll() is None:
            if announced and not link.is_socket():
                return
            if not announced and link.is_socket():
                emit({"ready": product, "home": str(Path.home()), "temporary": proc is not None})
                announced = True
            if not announced and time.monotonic() >= deadline:
                return
            if select.select([sys.stdin], [], [], 0.6 if announced else 0.08)[0] and not os.read(
                sys.stdin.fileno(), 1024
            ):
                return
    finally:
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        if proc and proc.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2)
        with suppress(OSError):
            link.unlink(missing_ok=True)
            folder.rmdir()


def main(args):
    os.umask(0o077)
    if args == ["info"]:
        emit(info())
    elif args == ["create-projects", str(Path.home())]:
        emit(create_projects())
    elif args[0] == "validate":
        emit({"valid": validate(args[1:]), "home": str(Path.home())})
    elif args[0] == "serve" and len(args) == 3:
        serve(args[1], args[2])
    else:
        raise ValueError("Unknown operation.")


if __name__ == "__main__":
    main(sys.argv[1:])
