"""Pick a window first. A focus change may prevent capture, never retarget it."""

from __future__ import annotations

import subprocess
import time

from gi.repository import GLib, Gtk, Pango

from . import desktop, presence
from .ui_parts import add, button, column, dialog, label, pad


def choose(w, then=None):
    if w.busy or w.closing or w.mode != "Screen" or presence.away():
        return
    guard = presence.Guard()
    own = w.get_window().get_xid()
    dlg, body, ok = dialog(
        w, "Choose a window", "Capture window", width=882, height=510 if w.compact else 620
    )
    if w.compact:
        dlg.get_style_context().add_class("compact")
    add(body, label("Which window should I read?", "title"))
    note = add(
        body,
        label(
            "Choose a visible app. Check for private details first. Only its visible rectangle will be captured, including any overlays.",
            "meta",
            wrap=True,
        ),
    )
    note.set_max_width_chars(58)
    scroll = add(body, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    listing = Gtk.ListBox()
    listing.set_activate_on_single_click(False)
    listing.set_name("recordings")
    listing.get_accessible().set_name("Windows available to capture")
    scroll.add(listing)
    listing.connect("row-activated", lambda *_: dlg.response(Gtk.ResponseType.OK))
    ok.set_sensitive(False)
    listing.connect("row-selected", lambda _, r: ok.set_sensitive(r is not None))

    def refresh():
        for item in listing.get_children():
            item.destroy()
        try:
            choices = desktop.windows(own)
        except RuntimeError, OSError, subprocess.SubprocessError:
            choices = []
        first = None
        for target, title in choices:
            item = Gtk.ListBoxRow()
            item.target = target
            box = pad(column(4), 12)
            item.add(box)
            shown = add(box, label(title, "recorded"))
            shown.set_ellipsize(Pango.EllipsizeMode.END)
            width, height = target.bounds[2:]
            add(box, label(f"{target.app}    ·    {width} × {height}", "meta"))
            listing.add(item)
            if not first or (w.frame and target.xid == w.frame.target.xid):
                first = item
        if first:
            listing.select_row(first)
            note.set_text(
                "Check the selected app for private details. Its visible rectangle includes overlays. The snapshot stays local unless you explicitly share it."
            )
        else:
            note.set_text(
                "No eligible windows. Open or restore an app on this desktop and tap Refresh. The desktop, panel and private prompts are excluded."
            )
        listing.show_all()
        ok.set_sensitive(bool(first))

    add(body, button("Refresh open windows", refresh, "view-refresh-symbolic"))
    refresh()
    dlg.show_all()
    try:
        if dlg.run() != Gtk.ResponseType.OK or guard.expired():
            return
        item = listing.get_selected_row()
        if not item:
            return
        target = item.target
    finally:
        dlg.destroy()
    capture(w, target, then)


def capture(w, target, then):
    guard = presence.Guard()
    w.set_busy(True)
    w.pending_capture = request = object()
    w.frame = w.point = None
    w.dialogue["Screen"].clear()
    w.hide()
    began = time.monotonic()
    stable = None

    def finish(message, frame=None):
        w.pending_capture = False
        w.frame = frame
        w.set_busy(False)
        w.present()
        w.refresh()
        w.info(message)
        if frame is not None and then:

            def ready():
                if w.mode == "Screen" and w.frame is frame and not w.busy and not w.closing:
                    then()
                return False

            GLib.idle_add(ready)
        return False

    def step():
        nonlocal stable
        if w.closing or w.pending_capture is not request:
            return False
        if guard.expired():
            return finish("The session changed. Choose the window again.")
        if time.monotonic() - began > 2.6:
            return finish(
                "The selected window did not come forward. Bring it into view, then choose it again."
            )
        try:
            current = desktop.active(w.get_window().get_xid())
        except RuntimeError, OSError, subprocess.SubprocessError:
            stable = None
            return True
        if (current.xid, current.app, current.owner) != (target.xid, target.app, target.owner):
            stable = None
            return True
        if stable != current:
            stable = current
            return True
        try:
            frame = desktop.capture(w.get_window().get_xid(), expected=current)
        except RuntimeError, OSError, subprocess.SubprocessError, GLib.Error:
            return finish("The window changed before the snapshot. Choose it again.")
        return finish(f"Captured {current.app}. Ask about this preview or tap a point.", frame)

    def focus():
        if w.closing or w.pending_capture is not request:
            return False
        if guard.expired():
            return finish("The session changed. Choose the window again.")
        try:
            desktop.bring_forward(target)
        except RuntimeError, OSError, GLib.Error, subprocess.SubprocessError:
            return finish("That window is no longer available. Pick another one.")
        GLib.timeout_add(110, step)
        return False

    GLib.timeout_add(75, focus)
