"""Run one bounded, read-only control scan while the selected window is active."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from pathlib import Path

from . import desktop, numbered, paths, policy, presence

CHANGED = "The selected window changed. Capture it again. No click sent."
UNAVAILABLE = "No numbered controls available. Tap the preview to mark a point, or try another window."


def allowed():
    return policy.allowed("screen") and policy.allowed("control") and not policy.current.shared


def scan(request):
    command = (
        [sys.executable, "-I", "-B", "-S", str(paths.RELEASE / "bootstrap.py"), "--control-worker"]
        if paths.RELEASE
        else [sys.executable, "-s", "-B", "-m", "codi_voice.control_scan"]
    )
    try:
        proc = subprocess.run(
            command,
            cwd=Path(__file__).resolve().parents[1],
            timeout=2.6,
            check=True,
            input=json.dumps(request).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        return numbered.decode(proc.stdout, *request[1][2:])
    except OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError:
        return ()


def lookup(w, frame, complete):
    """Use show_other's request identity, cancellation and lock checks for every poll."""
    if not allowed() or not frame or not frame.target.owner or w.busy or w.mode != "Screen":
        return
    target = frame.target
    result = []

    def check():
        if (
            not allowed()
            or w.mode != "Screen"
            or w.frame is not frame
            or presence.away()
            or desktop.active() != target
        ):
            raise RuntimeError(CHANGED)

    def read(request):
        try:
            result.append(scan(request))
        except Exception:
            result.append(())

    def poll():
        if not result:
            return poll
        check()
        complete(result[0])
        return None

    def start():
        check()
        raw = desktop.properties("-id", str(target.xid), "_NET_FRAME_EXTENTS")
        edges = re.fullmatch(r"\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\s*", raw.partition("=")[2])
        border = tuple(map(int, edges.groups())) if edges else (0, 0, 0, 0)
        request = (target.owner, tuple(v * target.scale for v in target.bounds), border, target.scale)
        threading.Thread(target=read, args=(request,), daemon=True).start()
        return poll

    w.show_other(320, start)
