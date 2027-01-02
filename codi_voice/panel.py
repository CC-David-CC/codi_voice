"""One-time, per-user Xfce panel integration for the personal installer."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from . import paths, policy

ITEM = "codi-voice-quick.desktop"
CHANNEL = "xfce4-panel"


def run(*args):
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
        env=dict(os.environ, LC_ALL="C.UTF-8"),
    ).stdout.strip()


def query(*args):
    return run("xfconf-query", "-c", CHANNEL, *args)


def ids(prop):
    raw = query("-p", prop)
    rows = [line.strip() for line in raw.splitlines() if line.strip()]
    count = re.fullmatch(r"Value is an array with (\d+) items?:", rows[0]) if rows else None
    if count:
        rows.pop(0)
        if int(count[1]) != len(rows):
            raise ValueError("Incomplete panel data.")
    if not all(row.isascii() and row.isdecimal() for row in rows):
        raise ValueError("Unrecognized panel data.")
    values = [int(row) for row in rows]
    if not values or len(values) != len(set(values)) or any(v > 65535 for v in values):
        raise ValueError("Unrecognized panel data.")
    return values


def place(current, kinds, new):
    """Prefer the start of the utilities group, keeping the user's order intact."""
    result = list(current)
    for i, plugin in enumerate(result):
        if kinds[plugin] == "separator" and kinds.get("expand-" + str(plugin)) == "true":
            after = i + 1
            if after < len(result) and kinds[result[after]] == "codiserver-workspace-button":
                after += 1
            result.insert(after, new)
            return result
    index = next(
        (i for i, k in enumerate(result) if kinds[k] in {"systray", "clock", "actions"}), len(result)
    )
    result.insert(index, new)
    return result


def write_ids(prop, values):
    parts = [item for v in values for item in ("-t", "int", "-s", str(v))]
    query("-p", prop, "-a", *parts)


def install(entry, root):
    panels = ids("/panels")
    paths_by_panel = {p: f"/panels/panel-{p}/plugin-ids" for p in panels}
    members = {p: ids(key) for p, key in paths_by_panel.items()}
    used = {k for values in members.values() for k in values}
    properties = query("-l")
    used.update(int(v) for v in re.findall(r"/plugins/plugin-(\d+)", properties))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir() or root.is_symlink() or root.stat().st_uid != os.getuid():
        raise ValueError("No writable personal Xfce panel.")
    for folder in root.glob("launcher-*"):
        if folder.is_symlink() or not folder.name[9:].isdecimal():
            continue
        n = int(folder.name[9:])
        used.add(n)
        if not any(n in seq for seq in members.values()):
            continue
        for item in folder.glob("*.desktop"):
            if item.is_symlink() or not item.is_file() or item.stat().st_size > 65536:
                continue
            text = item.read_text(errors="replace")
            if "X-Codi-Voice-Quick=true" in text or entry.as_uri() in text:
                return "already present"
    kinds = {i: query("-p", f"/plugins/plugin-{i}") for i in set().union(*members.values())}
    for k, kind in list(kinds.items()):
        if kind == "separator" and f"/plugins/plugin-{k}/expand" in properties.splitlines():
            kinds["expand-" + str(k)] = query("-p", f"/plugins/plugin-{k}/expand")
    p = next(
        (p for p in panels if any(kinds[i] in {"tasklist", "docklike"} for i in members[p])), panels[0]
    )
    prop = paths_by_panel[p]
    plugin = max(used) + 1
    if plugin > 65535:
        raise ValueError("No free plugin ID.")
    base = f"/plugins/plugin-{plugin}"
    desired = place(members[p], kinds, plugin)
    folder = root / f"launcher-{plugin}"
    folder.mkdir(mode=0o700)
    item = folder / ITEM
    content = entry.read_text().rstrip() + "\nX-XFCE-Source=" + entry.as_uri() + "\n"
    created = False
    try:
        paths.write_private(item, content)
        if ids(prop) != members[p] or base in query("-l").splitlines():
            raise ValueError("Panel changed during setup.")
        query("-p", base, "-n", "-t", "string", "-s", "launcher")
        created = True
        # X11 can leave the launcher tooltip at the last touch position,
        # directly over the draft's Paste button until another tap.
        query("-p", base + "/disable-tooltips", "-n", "-t", "bool", "-s", "true")
        query("-p", base + "/items", "-n", "-a", "-t", "string", "-s", ITEM)
        if ids(prop) != members[p]:
            raise ValueError("Panel changed during setup.")
        write_ids(prop, desired)
        if ids(prop) != desired:
            raise ValueError("Panel order changed.")
    except Exception:
        # Never reset the panel or remove an item that became live.
        # If another panel picked up this ID, leave its live configuration alone.
        try:
            if not any(plugin in ids(path) for path in paths_by_panel.values()):
                if item.is_file() and not item.is_symlink() and item.read_text() == content:
                    if created and query("-p", base) == "launcher":
                        query("-p", base, "-r", "-R")
                    item.unlink()
                folder.rmdir()
        except OSError, ValueError, subprocess.SubprocessError:
            pass
        raise
    return "pinned"


def configure(entry, requested=None):
    """Remember a successful install so a user's later removal survives upgrades."""
    marker = paths.DATA / "panel-mic"
    if requested is False:
        paths.write_private(marker, "manual\n")
        return "left unchanged"
    if requested is None and marker.exists():
        return "kept your panel preference"
    if not os.environ.get("DISPLAY") or not all(shutil.which(v) for v in ("gdbus", "xfconf-query")):
        return "available in the applications menu"
    try:
        if policy.load().profile != "personal":
            return "left to your administrator"
        owner = run(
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
        if owner != "(true,)":
            return "available in the applications menu"
        panel = Path(os.environ.get("XDG_CONFIG_HOME", paths.HOME / ".config")) / "xfce4/panel"
        result = install(entry, panel)
        paths.write_private(marker, "pinned\n")
        if result == "pinned":
            # Xfce persists plugin-ids immediately, but the running panel
            # can keep its previous widget tree until it restarts.
            try:
                run("xfce4-panel", "--restart")
            except OSError, subprocess.SubprocessError:
                return "pinned. Restart the Xfce panel or sign in again to see it."
        return result
    except OSError, ValueError, RuntimeError, subprocess.SubprocessError:
        return "could not pin automatically. Add Quick Dictation from the menu."
