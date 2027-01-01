"""One finger scrolls, a stationary tap edits or opens a link.

GTK text views can begin a selection on the first emulated mouse event.
Claim the gesture before that happens, including on X11 touchscreens which
leave a persistent pointer. A deliberate selection uses GTK's native handler.
"""

from __future__ import annotations

import math
import time

from gi.repository import Gdk, GLib, Gtk


def selecting(widget):
    root = widget.get_toplevel()
    control = getattr(root, "select_text", None)
    return bool(control and control.get_active())


class Swipe:
    def __init__(self, widget, adjustment, tap=None, *, units=1.0):
        self.widget = widget
        self.adjustment = adjustment
        self.units = units
        self.tap = tap
        self.timer = None
        self.origin = None
        self.dragging = False
        self.gesture = gesture = Gtk.GestureDrag.new(widget)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.set_button(1)
        gesture.set_exclusive(True)
        gesture.connect("drag-begin", self.begin)
        gesture.connect("drag-update", self.move)
        gesture.connect("drag-end", self.end)
        gesture.connect("cancel", self.cancel)
        widget.connect("unmap", self.cancel)
        widget.connect("scroll-event", self.cancel)
        widget.connect("key-press-event", self.cancel)

    def cancel(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        self.origin = None
        self.dragging = False
        return False

    def begin(self, gesture, x, y):
        self.cancel()
        event = gesture.get_last_event(gesture.get_current_sequence())
        if selecting(self.widget) or (event and event.get_state().state & Gdk.ModifierType.SHIFT_MASK):
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        if not gesture.set_state(Gtk.EventSequenceState.CLAIMED):
            return
        self.origin = (x, y)
        self.start = self.adjustment.get_value()
        self.velocity = 0
        self.last = time.monotonic()
        self.distance = 0

    def scroll(self, value):
        a = self.adjustment
        a.set_value(min(max(a.get_lower(), a.get_upper() - a.get_page_size()), max(a.get_lower(), value)))

    def move(self, gesture, x, y):
        if self.origin is None:
            return
        if not self.dragging and abs(x) < 10 and abs(y) < 10:
            return
        self.dragging = True
        now = time.monotonic()
        dt = max(0.008, now - self.last)
        speed = (self.distance - y) / dt
        self.velocity = 0.6 * max(-3500, min(3500, speed)) + 0.4 * self.velocity
        self.last = now
        self.distance = y
        self.scroll(self.start - y / self.units)

    def end(self, gesture, x, y):
        if self.origin is None:
            return
        pos = self.origin
        self.origin = None
        if not self.dragging and abs(x) < 10 and abs(y) < 10:
            if self.tap:
                self.tap(*pos)
            return
        appearance = getattr(self.widget.get_toplevel(), "appearance", None)
        if (appearance and appearance.reduced) or not self.widget.get_settings().get_property(
            "gtk-enable-animations"
        ):
            return
        if time.monotonic() - self.last < 0.09 and abs(self.velocity) > 200:
            self.last = time.monotonic()
            self.timer = GLib.timeout_add(16, self.glide)

    def glide(self):
        now = time.monotonic()
        dt = min(0.06, now - self.last)
        self.last = now
        self.scroll(self.adjustment.get_value() + self.velocity * dt / self.units)
        self.velocity *= math.exp(-6 * dt)
        if abs(self.velocity) < 45 or self.origin is not None:
            self.timer = None
            return False
        return True


def text_scroll(view, scroll):
    # A second kinetic controller on the enclosing GtkScrolledWindow can steal
    # the release from this one, including the tap on a timestamp.
    scroll.set_kinetic_scrolling(False)
    view.tap_action = None

    def tap(x, y):
        if not view.get_mapped():
            return
        coords = view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        exact, pos = view.get_iter_at_location(*coords)
        if exact and view.tap_action and view.tap_action(view, pos):
            return
        view.grab_focus()
        buf = view.get_buffer()
        _, caret, trailing = view.get_iter_at_position(*coords)
        if trailing:
            caret.forward_chars(trailing)
        buf.place_cursor(caret)

    view.swipe = Swipe(view, scroll.get_vadjustment(), tap)
