"""An opt-in passive X11 grab of one named key chord, scoped to this process."""

from __future__ import annotations

import ctypes as c
import subprocess

from gi.repository import Gdk, GdkX11, GLib, Gtk

from . import desktop, policy, presence

CHORD = "Ctrl+Shift+F8"


class Cookie(c.Structure):
    _fields_ = [("sequence", c.c_uint)]


def function(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class Binding:
    """Own a separate connection. Closing it releases all variants atomically."""

    def __init__(self, pressed, released, failed):
        policy.require("global_shortcut")
        policy.require("microphone")
        if not isinstance(Gdk.Display.get_default(), GdkX11.X11Display):
            raise RuntimeError("Push-to-talk requires X11.")
        okay, keys = Gdk.Keymap.get_for_display(Gdk.Display.get_default()).get_entries_for_keyval(
            Gdk.KEY_F8
        )
        if not okay:
            raise RuntimeError("F8 isn’t available on this keyboard.")
        self.key = keys[0].keycode
        self.pressed, self.released, self.failed = pressed, released, failed
        self.down = False
        self.watch = self.debounce = 0
        ptr = c.c_void_p
        lib = c.CDLL("libxcb.so.1")
        self.free = function(c.CDLL(None), "free", None, ptr)
        connect = function(lib, "xcb_connect", ptr, c.c_char_p, ptr)
        self.connection_error = function(lib, "xcb_connection_has_error", c.c_int, ptr)
        self.disconnect = function(lib, "xcb_disconnect", None, ptr)
        self.next = function(lib, "xcb_poll_for_event", ptr, ptr)
        fileno = function(lib, "xcb_get_file_descriptor", c.c_int, ptr)
        grab = function(
            lib,
            "xcb_grab_key_checked",
            Cookie,
            ptr,
            c.c_uint8,
            c.c_uint32,
            c.c_uint16,
            c.c_uint8,
            c.c_uint8,
            c.c_uint8,
        )
        check = function(lib, "xcb_request_check", ptr, ptr, Cookie)
        self.connection = conn = connect(None, None)
        try:
            if not conn or self.connection_error(conn):
                raise RuntimeError("Cannot reach the X11 keyboard.")
            root = Gdk.get_default_root_window().get_xid()
            modifiers = int(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
            # Caps Lock and the common Num Lock mapping (Mod2).
            for locks in (0, 2, 16, 18):
                error = check(conn, grab(conn, 0, root, modifiers | locks, self.key, 1, 1))
                if error:
                    self.free(error)
                    raise RuntimeError(CHORD + " is already in use. Push-to-talk is off.")
            self.watch = GLib.io_add_watch(
                fileno(conn),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
                self._event,
            )
        except Exception:
            self.close()
            raise

    def _event(self, _, condition):
        if self.connection and condition & GLib.IOCondition.IN:
            while self.connection and (event := self.next(self.connection)):
                try:
                    kind, key = c.string_at(event, 2)
                    if key != self.key or kind not in (2, 3):
                        continue
                    if self.debounce:
                        GLib.source_remove(self.debounce)
                        self.debounce = 0
                    if kind == 2:  # KeyPress
                        if not self.down:
                            self.down = True
                            self.pressed()
                    elif self.down:
                        # Core repeat may send release/press pairs at the same instant.
                        self.debounce = GLib.timeout_add(70, self._up)
                finally:
                    self.free(event)
        if (
            self.connection
            and not self.connection_error(self.connection)
            and not condition & (GLib.IOCondition.HUP | GLib.IOCondition.ERR)
        ):
            return True
        self.watch = 0
        self.close()
        self.failed()
        return False

    def _up(self):
        self.debounce = 0
        if self.down:
            self.down = False
            self.released()
        return False

    def close(self):
        for source in (self.watch, self.debounce):
            if source:
                GLib.source_remove(source)
        self.watch = self.debounce = 0
        if self.connection:
            self.disconnect(self.connection)
            self.connection = None
        self._up()


def modal():
    return any(w.get_visible() and w.get_modal() for w in Gtk.Window.list_toplevels())


class PushToTalk:
    def __init__(self, owner):
        self.owner = owner
        self.binding = None
        self.armed = False
        self.capturing = None
        self.waiting = 0
        self.monitor = 0

    def close(self):
        self.cancel()
        if self.binding:
            self.binding.close()
            self.binding = None

    def configure(self):
        self.close()
        w = self.owner
        if w.options["push_to_talk"] and policy.allowed("global_shortcut") and policy.allowed("microphone"):
            try:
                self.binding = Binding(self.press, self.release, self.failed)
            except (ValueError, AttributeError, RuntimeError, OSError) as e:
                w.options["push_to_talk"] = False
                w.info(
                    str(e)
                    if isinstance(e, RuntimeError)
                    else "The shortcut could not start. Push-to-talk is off."
                )
        if policy.allowed("microphone"):
            w.hint.set_text(
                (CHORD + "  Hold to dictate" if self.binding else "F8  Microphone") + "     Esc  Stop"
            )

    def failed(self):
        self.binding = None
        self.owner.options["push_to_talk"] = False
        self.owner.hint.set_text("F8  Microphone     Esc  Stop")
        self.owner.info("The shortcut disconnected. Press F8 in Codi or reopen Settings.")

    def foreground(self):
        # A passive key grab defers GTK focus notification until KeyRelease.
        # Ask the window manager which mapped, visible window is in front.
        w = self.owner
        if (
            not w.get_mapped()
            or not w.get_visible()
            or not w.get_window()
            or w.get_window().get_state() & Gdk.WindowState.ICONIFIED
        ):
            return False
        active = Gdk.Screen.get_default().get_active_window()
        return bool(active and active.get_xid() == w.get_window().get_xid())

    def press(self):
        w = self.owner
        if (
            w.closing
            or w.busy
            or self.armed
            or presence.away()
            or modal()
            or not policy.allowed("global_shortcut")
        ):
            return
        guard = presence.Guard()
        if not self.foreground():
            try:
                previous = desktop.active(w.get_window().get_xid())
            except RuntimeError, OSError, GLib.Error, subprocess.SubprocessError:
                return
            w.original = previous if policy.allowed("paste") else None
        w.choose("Dictate")
        if w.mode != "Dictate" or w.busy:
            return
        self.armed = True
        w.present()
        deadline = GLib.get_monotonic_time() + 850000

        def visible():
            if w.closing or not self.armed or w.busy or modal() or guard.expired():
                self.waiting = 0
                self.armed = False
                return False
            if self.foreground():
                self.waiting = 0
                w.toggle_mic()
                if w.recording:
                    self.capturing = w.capture_state
                    self.monitor = GLib.timeout_add(130, self.check_focus)
                return False
            if GLib.get_monotonic_time() >= deadline:
                self.waiting = 0
                self.armed = False
                return False
            return True

        self.waiting = GLib.timeout_add(30, visible)

    def release(self):
        if self.armed:
            w = self.owner
            if self.capturing is w.capture_state and w.recording and w.mode == "Dictate":
                w.toggle_mic()
            self.cancel()

    def cancel(self):
        if self.monitor:
            GLib.source_remove(self.monitor)
            self.monitor = 0
        if self.waiting:
            GLib.source_remove(self.waiting)
            self.waiting = 0
        self.capturing = None
        self.armed = False

    def check_focus(self):
        if self.armed and self.foreground() and not modal():
            return True
        self.monitor = 0
        self.blur()
        return False

    def blur(self):
        if self.armed and self.capturing is self.owner.capture_state and (not self.foreground() or modal()):
            self.cancel()
            if self.owner.recording:
                self.owner.abort()
