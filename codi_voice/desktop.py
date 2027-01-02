"""User-initiated, one-window X11 capture and reviewed single actions."""

from __future__ import annotations

import ctypes as c
import re
import subprocess
from dataclasses import dataclass

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkPixbuf, GdkX11, Gtk

from . import policy
from .bridge import Point

PRIVATE_CLASSES = (
    "polkit",
    "screensaver",
    "keepass",
    "pinentry",
    "1password",
    "lightdm",
    "bitwarden",
    "gcr-prompter",
    "seahorse",
    "codi-voice",
    "codivoice",
)


@dataclass(frozen=True)
class Target:
    xid: int
    owner: str
    app: str
    bounds: tuple[int, int, int, int]
    scale: int = 1

    @property
    def label(self):
        """Present reverse-DNS Craft classes as editor names in the review strip."""
        name = self.app.rsplit(".", 1)[-1]
        if name == "Xfce4-terminal":
            return "Terminal"
        if name.endswith("craft") and name.isascii() and name.islower() and name.isalpha():
            stem = name[:-5]
            return (stem.upper() if stem in {"cad", "pdf"} else stem.capitalize()) + "Craft"
        return self.app

    @property
    def terminal(self):
        return any(v in self.app.lower() for v in ("terminal", "konsole", "kitty", "xterm", "alacritty"))


def properties(*args):
    return subprocess.run(
        ["xprop", *args], timeout=2, check=False, capture_output=True, text=True, errors="replace"
    ).stdout


def active(own=None) -> Target:
    d = Gdk.Display.get_default()
    if not isinstance(d, GdkX11.X11Display):
        raise RuntimeError("Window capture and paste require an X11 session.")  # noqa: TRY004 - environment error
    match = re.search(r"0x[0-9a-fA-F]+", properties("-root", "_NET_ACTIVE_WINDOW"))
    if not match:
        raise RuntimeError("Switch to an app window and try again.")
    xid = int(match[0], 16)
    if not xid or xid == own:
        raise RuntimeError("Select a different app window first.")
    return inspect_window(xid)


def inspect_window(xid):
    d = Gdk.Display.get_default()
    w = GdkX11.X11Window.foreign_new_for_display(d, xid)
    if w is None or not w.is_viewable():
        raise RuntimeError("The active window is unavailable.")
    attrs = properties("-id", str(xid), "_NET_WM_PID", "WM_CLASS", "_NET_WM_WINDOW_TYPE")
    classes = [name for name in re.findall(r'"([^"]*)"', attrs) if name.strip()]
    pid = re.search(r"_NET_WM_PID.*?=\s*(\d+)", attrs)
    if not classes or any(v in attrs.lower() for v in PRIVATE_CLASSES):
        raise RuntimeError("Choose a normal application window.")
    if any(v in attrs for v in ("_TYPE_DESKTOP", "_TYPE_DOCK", "_TYPE_SPLASH")):
        raise RuntimeError("Choose an application window instead of the desktop or panel.")
    _, x, y = w.get_origin()
    _, _, width, height = w.get_geometry()
    root = Gdk.get_default_root_window()
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(root.get_width(), x + width), min(root.get_height(), y + height)
    if x2 - x1 < 80 or y2 - y1 < 50:
        raise RuntimeError("Bring the window fully into view.")
    # Window geometry and root captures use GDK logical units. XTest uses physical pixels.
    scale = root.get_scale_factor()
    if scale < 1 or scale != w.get_scale_factor():
        raise RuntimeError("Display scaling changed. Capture the window again.")
    return Target(xid, pid[1] if pid else "", classes[-1][:35], (x1, y1, x2 - x1, y2 - y1), scale)


def windows(own):
    """List eligible windows on the current desktop without capturing any pixels."""
    policy.require("screen")
    if not isinstance(Gdk.Display.get_default(), GdkX11.X11Display):
        raise RuntimeError("Choose an X11 desktop for window capture.")
    choices = []
    for win in reversed(Gdk.Screen.get_default().get_window_stack() or []):
        xid = win.get_xid()
        if xid == own or not win.is_viewable():
            continue
        if win.get_type_hint() not in (Gdk.WindowTypeHint.NORMAL, Gdk.WindowTypeHint.DIALOG):
            continue
        try:
            target = inspect_window(xid)
            title = properties("-id", str(xid), "_NET_WM_NAME").partition(" = ")[2]
            choices.append((target, single_line(title).strip('"')[:180] or target.app))
        except RuntimeError, OSError, subprocess.SubprocessError:
            continue
    return choices


def bring_forward(target):
    """Focus only the exact selected window. Never simulate a click to focus."""
    current = inspect_window(target.xid)
    if current.owner != target.owner or current.app != target.app:
        raise RuntimeError("The selected window changed. Choose it again.")
    w = GdkX11.X11Window.foreign_new_for_display(Gdk.Display.get_default(), target.xid)
    if w is None or not w.is_viewable():
        raise RuntimeError("That window closed. Pick another window.")
    w.focus(Gtk.get_current_event_time() or Gdk.CURRENT_TIME)
    Gdk.Display.get_default().flush()


@dataclass
class Frame:
    target: Target
    pixbuf: GdkPixbuf.Pixbuf

    def png(self):
        ok, data = self.pixbuf.save_to_bufferv("png", [], [])
        if not ok:
            raise RuntimeError("Cannot encode the window preview.")
        return bytes(data)


def capture(own=None, *, expected=None):
    policy.require("screen")
    target = active(own)
    if expected is not None and target != expected:
        raise RuntimeError("The selected window lost focus. Choose it again.")
    src = Gdk.pixbuf_get_from_window(Gdk.get_default_root_window(), *target.bounds)
    if not src or active(own) != target:
        raise RuntimeError("Window changed during capture. Try again.")
    scale = min(1.0, 1200 / src.get_width(), 800 / src.get_height())
    if scale < 1:
        src = src.scale_simple(
            round(src.get_width() * scale), round(src.get_height() * scale), GdkPixbuf.InterpType.BILINEAR
        )
    policy.audit("screen_capture")
    return Frame(target, src)


def single_line(text):
    return " ".join("".join(ch for ch in text if ch.isprintable() or ch.isspace()).split())


def copy(text):
    cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    cb.set_text(text, -1)


def _location(target, point):
    left, top, width, height = target.bounds
    scale = target.scale
    if (
        scale < 1
        or type(point.x) is not int
        or type(point.y) is not int
        or not (0 <= point.x <= 1000 and 0 <= point.y <= 1000)
    ):
        raise ValueError("Invalid point")
    return (
        left * scale + min(width * scale - 1, round(width * scale * point.x / 1000)),
        top * scale + min(height * scale - 1, round(height * scale * point.y / 1000)),
    )


def _at_pointer(target, px, py):
    """The active window can be covered by a popup that never takes keyboard focus."""
    display = Gdk.Display.get_default()
    root = Gdk.get_default_root_window()
    window = GdkX11.X11Window.foreign_new_for_display(display, target.xid)
    if window is None or not window.is_viewable() or root.get_scale_factor() != target.scale:
        return False
    pointer = display.get_default_seat().get_pointer()
    actual = pointer.get_window_at_position()[0]
    top = actual.get_toplevel() if actual and not actual.is_destroyed() else None
    if not top or top.get_xid() != target.xid:
        return False
    x, y = _pointer_state()
    return (round(x * target.scale), round(y * target.scale)) == (px, py)


def _pointer_state():
    pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
    # Integer logical positions would round odd physical pixels at 2×.
    _, x, y, state = Gdk.get_default_root_window().get_device_position_double(pointer)
    mods = Gdk.ModifierType
    held = (
        mods.SHIFT_MASK
        | mods.CONTROL_MASK
        | mods.MOD1_MASK
        | mods.MOD4_MASK
        | mods.SUPER_MASK
        | mods.BUTTON1_MASK
        | mods.BUTTON2_MASK
        | mods.BUTTON3_MASK
        | mods.BUTTON4_MASK
        | mods.BUTTON5_MASK
    )
    if state & held:
        raise RuntimeError("Release modifier keys and pointer buttons first. No click sent.")
    return x, y


def _x_input(target: Target, point: Point | None, *, session=None, action=None, guard=None):
    x11 = c.CDLL("libX11.so.6")
    xtest = c.CDLL("libXtst.so.6")

    def libfn(lib, name, ret, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = ret, args
        return f

    ptr, integer, ul = c.c_void_p, c.c_int, c.c_ulong
    disp = libfn(x11, "XOpenDisplay", ptr, c.c_char_p)(None)
    if not disp:
        raise RuntimeError("Could not reach the X11 display.")
    try:
        key = libfn(xtest, "XTestFakeKeyEvent", integer, ptr, c.c_uint, integer, ul)
        code = libfn(x11, "XKeysymToKeycode", c.c_ubyte, ptr, ul)
        motion = libfn(xtest, "XTestFakeMotionEvent", integer, ptr, integer, integer, integer, ul)
        btn = libfn(xtest, "XTestFakeButtonEvent", integer, ptr, c.c_uint, integer, ul)
        sync = libfn(x11, "XSync", integer, ptr, integer)
        if active() != target:
            raise RuntimeError("The active app changed. Nothing sent.")
        if point is None:
            _pointer_state()
            if session is not None:
                from . import cli_keys

                if session != cli_keys.foreground(target):
                    raise RuntimeError("The terminal session changed. Nothing sent.")
                if action is not None and not session.permitted(action):
                    raise RuntimeError("This terminal shortcut is unavailable.")
            if action is None:
                policy.require("paste")
                keys = [0xFFE3] + ([0xFFE1] if target.terminal else []) + [0x76]
            elif session is not None and guard is not None and action in ("Enter", "Ctrl+C"):
                keys = [0xFF0D] if action == "Enter" else [0xFFE3, 0x63]
            else:
                raise RuntimeError("Unavailable shortcut.")
            codes = [code(disp, k) for k in keys]
            if not all(codes):
                raise RuntimeError("Keyboard shortcut unavailable.")
            if session is not None:
                # GTK often focuses a tiny child of the active VTE window.
                tree = subprocess.run(
                    ["xwininfo", "-id", str(target.xid), "-children"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=1,
                    errors="replace",
                ).stdout
                children = {int(v, 16) for v in re.findall(r"^\s+(0x[\da-fA-F]+)\s", tree, re.M)}
                focus, revert = ul(), integer()
                libfn(x11, "XGetInputFocus", integer, ptr, c.POINTER(ul), c.POINTER(integer))(
                    disp, c.byref(focus), c.byref(revert)
                )
                if focus.value != target.xid and focus.value not in children:
                    raise RuntimeError("The terminal lost keyboard focus. Nothing sent.")
            # A disappearing onscreen keyboard can leave a key physically
            # up but repeating on the virtual device. Never borrow that key.
            held = (c.c_ubyte * 32)()
            libfn(x11, "XQueryKeymap", integer, ptr, c.POINTER(c.c_ubyte))(disp, held)
            if any(held[k // 8] & (1 << (k % 8)) for k in codes):
                raise RuntimeError("Release the shortcut keys and try again.")
            if session is not None and (active() != target or cli_keys.foreground(target) != session):
                raise RuntimeError("The terminal session changed. Nothing sent.")
            if guard is not None and guard.expired():
                raise RuntimeError("Unlock the session and try again.")
            pressed = []
            try:
                for k in codes:
                    if not key(disp, k, 1, 0):
                        raise RuntimeError("The desktop could not send the shortcut.")
                    pressed.append(k)
            finally:
                for k in reversed(pressed):
                    key(disp, k, 0, 0)
        else:
            px, py = _location(target, point)
            _pointer_state()
            if not motion(disp, -1, px, py, 0):
                raise RuntimeError("Could not position the pointer. No click was sent.")
            sync(disp, 0)
            policy.require("control")
            if active() != target or not _at_pointer(target, px, py):
                raise RuntimeError(
                    "Point blocked or moved. Release keys, clear overlays and capture again. No click sent."
                )
            btn(disp, 1, 1, 0)
            btn(disp, 1, 0, 0)
        sync(disp, 0)
    finally:
        libfn(x11, "XCloseDisplay", integer, ptr)(disp)


def terminal_key(target, session, action, guard):
    """One reviewed tap in a verified local CLI, never interpreted from speech."""
    if not session or action not in ("Enter", "Ctrl+C") or not session.permitted(action):
        raise RuntimeError("This terminal shortcut is unavailable.")
    _x_input(target, None, session=session, action=action, guard=guard)
    policy.audit("interrupt" if action == "Ctrl+C" else "terminal", session.product)


def paste(target: Target, text, *, session=None, guard=None):
    policy.require("paste")
    if not target.owner or target != active():
        raise RuntimeError("Window changed. Use Copy or return to the intended app first.")
    msg = single_line(text) if target.terminal else text
    if not msg.strip():
        raise RuntimeError("Nothing to paste.")
    copy(msg)
    Gdk.Display.get_default().sync()
    if session is None and guard is None:
        _x_input(target, None)
    else:
        _x_input(target, None, session=session, guard=guard)
    policy.audit("paste")


def same_snapshot(frame: Frame):
    """Check the unmarked snapshot and identity before using local metadata."""
    policy.require("control")
    fresh = capture(expected=frame.target)
    if fresh.target != frame.target or not frame.target.owner:
        raise RuntimeError("The window changed. Capture it again.")
    if fresh.pixbuf.get_pixels() != frame.pixbuf.get_pixels():
        raise RuntimeError("The screen changed. Capture it again and check the marker.")


def reviewed_click(frame: Frame, point: Point):
    """Do not remap coordinates across a window resize or changed content."""
    if not point.can_confirm:
        raise RuntimeError("Tap the preview to place this marker before confirming.")
    same_snapshot(frame)
    _x_input(frame.target, point)
    policy.audit("click")
