"""End a stale desktop session without exposing it under a new policy."""

from __future__ import annotations

from gi.repository import GLib, Gtk

from . import policy
from .ui_parts import ICON, add, button, column, label, pad

_choosers = set()


def choose(chooser):
    """Track native dialogs too, including those without a GTK toplevel."""
    if not policy.fresh(force=True):
        return False
    _choosers.add(chooser)
    try:
        return chooser.run() == Gtk.ResponseType.ACCEPT and policy.fresh(force=True)
    finally:
        _choosers.discard(chooser)


class Watch:
    def __init__(self, window):
        self.window = window
        self.stopped = False
        self.notice = None
        self.timer = GLib.timeout_add(400, self.poll)
        window.connect("destroy", self.close)
        window.connect("show", self.shown)

    def shown(self, widget):
        if self.stopped:
            widget.hide()

    def close(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None

    def poll(self):
        if policy.fresh(force=True):
            return True
        self.timer = None
        self.present()
        return False

    def present(self):
        if self.stopped:
            if self.notice:
                self.notice.present()
            return
        self.stopped = True
        self.close()
        w = self.window
        w.set_sensitive(False)
        w.hide()
        for chooser in tuple(_choosers):
            chooser.hide()
        for item in Gtk.Window.list_toplevels():
            if item == w or not item.get_visible():
                continue
            parent = item.get_transient_for()
            while parent and parent != w:
                parent = parent.get_transient_for()
            if parent == w:
                item.set_sensitive(False)
                if isinstance(item, Gtk.Dialog):
                    item.response(Gtk.ResponseType.CANCEL)
                item.hide()
        if policy.current.shared:
            w.clear()
            w.closed()
            detail = "This shared turn has ended. Ask the person who manages this device for help."
        else:
            detail = (
                "Recording and connected clients are stopping. Saved work stays on this device. "
                "Closing discards unsaved drafts. Work already sent to an assistant may continue."
            )
            if not w.shutdown():
                detail = (
                    "The last meeting edit could not be saved. Check storage and reopen Projects. "
                    "Closing discards unsaved drafts. Work already sent to an assistant may continue."
                )
        notice = self.notice = Gtk.ApplicationWindow(
            application=w.get_application(), title="Codi Voice • Restart required", modal=True
        )
        notice.set_icon_from_file(str(ICON))
        notice.set_default_size(640, -1)
        notice.set_position(Gtk.WindowPosition.CENTER)
        body = pad(column(18), 25)
        notice.add(body)
        add(body, label("Restart required", "title"))
        for text in (policy.CHANGED, detail):
            line = add(body, label(text, wrap=True))
            line.set_max_width_chars(44)
            line.set_width_chars(32)
        add(body, button("Close Codi Voice", notice.close, style="primary"))
        notice.connect("destroy", self.dismiss)
        notice.show_all()
        notice.present()

    def dismiss(self, *_):
        self.notice = None
        self.window.destroy()
