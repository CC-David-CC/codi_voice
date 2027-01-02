"""Check the personal installer against a fresh Xfce panel in a private session."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run():
    with tempfile.TemporaryDirectory(prefix="codi-panel.") as temp:
        env = {k: v for k, v in os.environ.items() if k in ("LANG", "PATH", "LC_ALL")}
        env.update(
            HOME=temp,
            XDG_RUNTIME_DIR=temp,
            XDG_SESSION_TYPE="x11",
            XDG_CONFIG_HOME=temp + "/config",
            XDG_CACHE_HOME=temp + "/cache",
            XDG_DATA_HOME=temp + "/data",
            GDK_BACKEND="x11",
            GIO_USE_VFS="local",
            GSETTINGS_BACKEND="memory",
            NO_AT_BRIDGE="1",
            XDG_CURRENT_DESKTOP="XFCE",
        )
        subprocess.run(
            [
                "xvfb-run",
                "-a",
                "-s",
                "-screen 0 1440x900x24 -nolisten tcp",
                "dbus-run-session",
                "--",
                sys.executable,
                __file__,
                "--private",
            ],
            check=True,
            timeout=45,
            cwd=ROOT,
            env=env,
        )


def test():
    assert os.environ["DISPLAY"].startswith(":")
    assert Path.home().name.startswith("codi-panel.") and os.environ["XDG_RUNTIME_DIR"] == str(Path.home())
    sys.path.insert(0, str(ROOT))
    from codi_voice import panel, paths, policy
    from tools import setup

    assert policy.load().profile == "personal"
    assert all(p.is_relative_to(Path.home()) for p in (paths.DATA, paths.CACHE, setup.BIN, setup.APP))
    paths.prepare()
    base = "/panels/panel-1"
    order = base + "/plugin-ids"

    def prop(name, kind, value):
        panel.query("-p", name, "-n", "-t", kind, "-s", str(value))

    def array(name, *values):
        panel.query("-p", name, "-n", "-a", *(s for i in values for s in ["-t", "int", "-s", str(i)]))

    array("/panels", 1)
    array(order, 1, 2, 3)
    for n, name in enumerate(("tasklist", "separator", "clock"), start=1):
        prop(f"/plugins/plugin-{n}", "string", name)
    prop("/plugins/plugin-2/expand", "bool", "true")
    prop(base + "/size", "uint", 54)
    prop(base + "/position", "string", "p=6;x=0;y=0")
    prop("/configver", "int", 2)

    def ready():
        return (
            panel.run(
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.DBus",
                "--object-path",
                "/org/freedesktop/DBus",
                "--method",
                "org.freedesktop.DBus.NameHasOwner",
                "org.xfce.Panel",
            )
            == "(true,)"
        )

    def wait_panel():
        time.sleep(0.75)
        for _ in range(40):
            if ready():
                return
            time.sleep(0.1)
        raise AssertionError("The disposable Xfce panel did not start.")

    wm = subprocess.Popen(["xfwm4", "--compositor=off"], stderr=subprocess.DEVNULL)
    time.sleep(0.65)
    p = subprocess.Popen(["xfce4-panel"], stderr=subprocess.DEVNULL)
    try:
        wait_panel()
        assert panel.ids(order) == [1, 2, 3]
        setup.launchers()
        wait_panel()
        folder = Path(os.environ["XDG_CONFIG_HOME"]) / "xfce4/panel"
        assert panel.ids(order) == [1, 2, 4, 3]
        assert panel.query("-p", "/plugins/plugin-4/disable-tooltips") == "true"
        assert "--quick-dictate" in (folder / "launcher-4" / panel.ITEM).read_text()
        setup.launchers(True)
        assert panel.ids(order) == [1, 2, 4, 3]
        assert len(list(folder.glob("launcher-*/*.desktop"))) == 1
        panel.write_ids(order, [1, 2, 3])
        setup.launchers()
        assert panel.ids(order) == [1, 2, 3]
        print("Verified first install, utility order, tooltip suppression, no duplicate and user removal.")
    finally:
        subprocess.run(["xfce4-panel", "--quit"], check=False, timeout=4)
        if p.poll() is None:
            p.wait(timeout=4)
        wm.terminate()
        wm.wait(timeout=3)
        time.sleep(0.25)


if __name__ == "__main__":
    if sys.argv[1:] == ["--private"]:
        test()
    else:
        run()
