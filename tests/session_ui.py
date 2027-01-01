"""Run two real launchers on one scratch desktop. Never interact with the host display."""

import os
import re
import subprocess
import sys
import time

from gi.repository import Gdk, Gio, GLib

from codi_voice import paths, session_gate
from tests.access_ui import send_keys

SHARED = "Codi Voice • Shared"
PERSONAL = "Codi Voice"
CHANGED = "Codi Voice • Restart required"
APP = [sys.executable, "-m", "codi_voice"]


def prop(*args):
    return subprocess.run(["xprop", *args], capture_output=True, text=True, timeout=3).stdout


def clients():
    windows = {}
    for xid in re.findall(r"0x[0-9a-fA-F]+", prop("-root", "_NET_CLIENT_LIST")):
        values = prop("-id", xid, "_NET_WM_PID", "_NET_WM_NAME")
        owner = re.search(r"_NET_WM_PID.*?= (\d+)", values)
        name = re.search(r'_NET_WM_NAME.*?= "(.*?)"', values)
        if owner and name:
            windows[int(owner[1])] = name[1], int(xid, 16)
    return windows


def check(pump):
    assert os.environ["DISPLAY"] == os.environ["CODI_TEST_DISPLAY"]
    assert os.environ["DISPLAY"] not in (":0", ":0.0")
    assert paths.HOME.parent.name.startswith("codi-x11.")
    assert not os.getenv("CODI_TEST_LOCAL_MODEL")
    # A failed launch must never reach a host audio server, credential or model.
    env = dict(os.environ, PULSE_SERVER=f"unix:{paths.RUN.parent}/no-device", G_DEBUG="fatal-criticals")
    jobs = []

    def spawn(*flags, app=APP):
        child = subprocess.Popen(
            [*app, *flags],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        jobs.append(child)
        return child

    def done(child, code=0):
        _, error = child.communicate(timeout=10)
        assert child.returncode == code and "CRITICAL" not in error and "Traceback" not in error, (
            child.returncode,
            error[-660:],
        )

    def shown(*processes):
        until = time.monotonic() + 8
        while time.monotonic() < until:
            visible = clients()
            if all(p.pid in visible for p in processes):
                return [visible[p.pid][0] for p in processes]
            for p in processes:
                if p.poll() is not None:
                    raise AssertionError((p.returncode, p.stderr.read()[-400:]))
            pump(0.06)
        raise AssertionError(("window missing", list(visible.values())))

    def close(child, code=0):
        # Bring only a verified child to the foreground on this private display.
        name, xid = clients()[child.pid]
        assert name in (SHARED, PERSONAL, session_gate.BUSY, CHANGED)
        g = Gdk.Display.get_default()
        from gi.repository import GdkX11

        surface = GdkX11.X11Window.foreign_new_for_display(g, xid)
        surface.focus(Gdk.CURRENT_TIME)
        pump(0.16)
        assert g.get_default_screen().get_active_window().get_xid() == xid
        send_keys("Escape" if code else "alt+F4")
        done(child, code)

    def blocked(*flags):
        child = spawn(*flags)
        assert shown(child) == [session_gate.BUSY]
        close(child, 2)

    try:
        pad = spawn("--shared")
        assert shown(pad) == [SHARED]
        done(spawn("--shared"))
        blocked("--dictate")
        blocked("--chats")
        done(spawn("--probe-assistants"), 2)
        done(spawn("--stop"))
        assert shown(pad) == [SHARED]
        assert not paths.DATA.exists() and not paths.SETTINGS.exists()
        close(pad)
        print(
            "Shared first. Personal recording, chats and assistant probes refused without opening personal data."
        )
        desk = spawn("--notes")
        assert shown(desk) == [PERSONAL]
        done(spawn("--screen"))
        blocked("--shared")
        assert shown(desk) == [PERSONAL]
        assert not list(paths.RECORDINGS.iterdir())
        close(desk)
        print("Personal first. Shared refused, same-mode relay worked, exit released the login.")

        # Redirect only our scratch child processes. The production launcher
        # has no alternate path for the system policy.
        test_app = [
            sys.executable,
            "-c",
            """
import os, sys
from pathlib import Path
from codi_voice import __main__, policy
read = policy.load
policy.load = lambda: read(Path.home() / 'desk-policy/policy.json', owner=os.getuid())
sys.exit(__main__.main())
""",
        ]
        config = paths.HOME / "desk-policy" / "policy.json"
        config.parent.mkdir(mode=0o700)
        old = '{"version": 1, "profile": "managed"}'
        config.write_text(old)
        desk = spawn("--notes", app=test_app)
        assert shown(desk) == ["Codi Voice • Managed"]
        done(spawn("--notes", app=test_app))
        config.write_text('{"version": 1, "profile": "managed", "allow": ["microphone"]}')
        done(spawn("--notes", app=test_app), 2)
        pump(0.15)
        assert shown(desk) == [CHANGED]
        config.write_text(old)
        done(spawn("--notes", app=test_app), 2)
        assert shown(desk) == [CHANGED]
        close(desk)
        print("Changed policy blocked a second launcher, even after restoring the original permissions.")
        for turn in range(4):
            a, b = spawn("--shared"), spawn("--notes")
            names = shown(a, b)
            assert names in ([session_gate.BUSY, PERSONAL], [SHARED, session_gate.BUSY]), names
            refusal, active = (a, b) if names[0] == session_gate.BUSY else (b, a)
            close(refusal, 2)
            if turn % 2:
                active.kill()
                done(active, -9)
            else:
                close(active)
        print(
            "Simultaneous launch admitted exactly one mode in four trials. Forced exits released the lease."
        )
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

        def claim(method, signature, *values):
            return bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                method,
                GLib.Variant(signature, values),
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                2500,
                None,
            ).unpack()[0]

        legacy = session_gate.APP_ID + ".Managed"
        assert claim("RequestName", "(su)", legacy, 4) == 1
        try:
            blocked("--shared")
        finally:
            assert claim("ReleaseName", "(s)", legacy) == 1
        print("An earlier managed client on the test bus also blocked Shared.")
    finally:
        for child in jobs:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)
