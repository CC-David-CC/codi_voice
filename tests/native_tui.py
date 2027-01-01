"""Exercise the real TUI and app server with a pseudoterminal on QA only."""

import fcntl
import os
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

from codi_voice import native, paths, servers
from codi_voice.workspace import Scope


def session(product, shown=None, send=False):
    assert os.environ.get("CODI_QA") == "1" and str(paths.HOME) == "/home/tester"
    root = paths.HOME / "Projects"
    extra = paths.HOME / "Extra"
    root.mkdir(exist_ok=True)
    extra.mkdir(exist_ok=True)
    scope = Scope(str(root), (str(extra),))
    conn = servers.Connection(servers.Machine.local(), product)
    actions = []

    def on_event(link, event, item):
        actions.append(event)
        if event == "error":
            print(item, flush=True)

    link = native.TerminalLink(conn, scope, shown, threading.Event(), on_event)
    args, home = link.command(binary=Path("/opt/app-server-under-test"))
    master, slave = os.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 36, 128, 0, 0))
    env = dict(os.environ, CODEX_HOME=str(home), TERM="xterm-256color", COLORTERM="truecolor", NO_COLOR="1")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os,sys,fcntl,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);os.execv(sys.argv[1],sys.argv[1:])",
            *args,
        ],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        cwd=paths.WORK,
        env=env,
        start_new_session=True,
    )
    os.close(slave)
    data = b""
    start = time.monotonic()
    sent = 0
    ready = 0
    checked = False
    migrated = False
    try:
        while time.monotonic() - start < 50:
            if select.select([master], [], [], 0.05)[0]:
                try:
                    block = os.read(master, 65536)
                except OSError:
                    break
                data += block
                if b"\x1b[6n" in block:
                    os.write(master, b"\x1b[1;1R")
                if b"\x1b]11;?" in block:
                    os.write(master, b"\x1b]11;rgb:0000/0000/0000\x1b\\")
                if b"\x1b]10;?" in block:
                    os.write(master, b"\x1b]10;rgb:ffff/ffff/ffff\x1b\\")
            if proc.poll() is not None:
                break
            if "attached" in actions:
                if not ready:
                    ready = time.monotonic()
                if time.monotonic() - ready > 1.2:
                    if not send and b"local fixture" in data:
                        break
                    if send and not sent:
                        os.write(master, b"Check this synthetic session.")
                        time.sleep(0.19)
                        os.write(master, b"\r")
                        sent = time.monotonic()
                    if sent and b"local fixture" in data:
                        break
            elif time.monotonic() - start > 2 and not checked and b"trust" in data.lower():
                os.write(master, b"\r")
                checked = True
            elif not migrated and b"no longer available" in data:
                time.sleep(0.3)
                os.write(master, b"\r")
                migrated = True
        clean = re.sub(rb"\x1b(\[[0-9;?<>:]*[a-zA-Z~]|\].*?(\x07|\x1b\\))", b"", data).decode(
            "utf8", "ignore"
        )
        assert "local fixture" in clean, repr(clean[-245:])
        assert bool(sent) == send
        if shown:
            assert link.binding.attached.key == shown.key
        assert link.binding.attached and not link.error, link.error
        print(
            "Verified",
            product,
            "native terminal attached",
            link.binding.attached.cwd,
            "existing",
            bool(shown),
            flush=True,
        )
        return link.binding.attached
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        os.close(master)
        link.close()
        conn.close()
