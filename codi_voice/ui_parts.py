"""GTK widgets for the desktop and its explicit review dialogs."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

ICON = Path(__file__).resolve().parents[1] / "codi-voice.svg"
if not ICON.is_file():
    ICON = ICON.parent / "assets/codi-voice.svg"


def setup_styles():
    provider = Gtk.CssProvider()
    provider.load_from_path(str(Path(__file__).with_name("style.css")))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def row(gap=12):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=gap)


def column(gap=12):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=gap)


def add(box, item, expand=False):
    box.pack_start(item, expand, expand, 0)
    return item


def label(text="", style="", *, wrap=False, align=0):
    item = Gtk.Label(label=text, xalign=align)
    if style:
        item.set_name(style)
    item.set_line_wrap(wrap)
    if wrap:
        item.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        item.set_max_width_chars(28)
    return item


def icon(name, size=25):
    img = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON)
    img.set_pixel_size(size)
    return img


def style_button(b, text, symbol):
    b.set_label(text)
    b.set_always_show_image(bool(symbol))
    if symbol:
        b.set_image(icon(symbol))
    b.set_use_underline(False)
    b.set_focus_on_click(False)


def button(text, fn, symbol=None, style=None, *, toggle=False):
    b = Gtk.ToggleButton() if toggle else Gtk.Button()
    if style:
        b.set_name(style)
    style_button(b, text, symbol)
    b.connect("clicked", lambda *_: fn())
    return b


def pad(widget, n):
    widget.set_margin_start(n)
    widget.set_margin_end(n)
    widget.set_margin_top(n)
    widget.set_margin_bottom(n)
    return widget


def editor(placeholder="", editable=True, style=""):
    from .touch import text_scroll

    overlay = Gtk.Overlay()
    scroll = Gtk.ScrolledWindow()
    scroll.get_style_context().add_class("editor-panel")
    # NEVER propagates the last wrapped line width to the toplevel. A large
    # reading pane would force the window wider when the sidebar returned.
    scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(80)
    text = Gtk.TextView()
    text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    text.set_editable(editable)
    text.set_cursor_visible(editable)
    text.set_accepts_tab(False)

    def focus(*_):
        active = text.has_focus()
        style = scroll.get_style_context()
        if active:
            style.add_class("editor-focus")
        else:
            style.remove_class("editor-focus")
        if not editable:
            text.set_cursor_visible(active)

    text.connect("notify::has-focus", focus)
    text.set_pixels_below_lines(4)
    text.set_left_margin(15)
    text.set_right_margin(15)
    text.set_top_margin(13)
    text.set_bottom_margin(13)
    if style:
        text.set_name(style)
    if editable:
        scroll.set_name("entry")
        text.set_name("draft")
    scroll.add(text)
    text_scroll(text, scroll)
    overlay.add(scroll)
    note = label(placeholder, "placeholder", wrap=True)
    note.set_valign(Gtk.Align.START)
    note.set_halign(Gtk.Align.FILL)
    pad(note, 16)
    note.set_no_show_all(True)
    note.show()
    overlay.add_overlay(note)
    overlay.set_overlay_pass_through(note, True)
    text.get_buffer().connect("changed", lambda buf: note.set_visible(buf.get_char_count() == 0))
    text.get_accessible().set_name(placeholder or ("Draft" if editable else "Read-only text"))
    text.get_accessible().set_description(placeholder or "Tab moves to the next control.")
    return overlay, text, note


def read(widget):
    buf = widget.get_buffer()
    return buf.get_text(*buf.get_bounds(), True)


def put(widget, text, *, end=False):
    buf = widget.get_buffer()
    buf.set_text(text)
    pos = buf.get_end_iter() if end else buf.get_start_iter()
    buf.place_cursor(pos)
    if getattr(widget, "position_after_layout", False):
        # A GTK scroll-to-mark animation can outlive the editor while switching
        # clients. Position the new document once, after layout, without animation.
        ticket = object()
        widget.pending_position = ticket

        def position():
            if widget.pending_position is ticket and widget.get_mapped():
                adj = widget.get_vadjustment()
                adj.set_value(adj.get_upper() if end else adj.get_lower())
            return False

        GLib.idle_add(position, priority=GLib.PRIORITY_LOW)
    else:
        widget.scroll_to_mark(buf.get_insert(), 0, True, 0, 1 if end else 0)


class MicrophoneKey:
    """F8 toggles once. Ignore repeated presses and paired X11 repeat events."""

    def __init__(self, window):
        self.down = False
        self.released = 0
        window.connect("key-release-event", self.release)
        window.connect("focus-out-event", self.reset)

    def reset(self, *_):
        self.down = False
        self.released = 0
        return False

    def release(self, _, event):
        if event.keyval == Gdk.KEY_F8:
            self.down = False
            self.released = event.time
        return False

    def first(self, event):
        if event.state & Gtk.accelerator_get_default_mod_mask():
            return False
        repeat = self.down or bool(self.released and self.released == event.time)
        self.down = True
        return not repeat


class Preview(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.set_name("preview")
        self.frame = self.point = None
        self.on_pick = None
        self.on_adjust = self.on_review = None
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect("draw", self.paint)
        self.connect("button-press-event", self.pick)
        self.connect("key-press-event", self.key)

    def keyboard(self, adjust, review=None):
        self.set_can_focus(True)
        self.on_adjust, self.on_review = adjust, review
        self.get_accessible().set_name("Window preview" if review else "Review marker position")
        self.get_accessible().set_description(
            "Move the marker with the arrow keys. Hold Shift for smaller steps. "
            + ("Press Enter to open review." if review else "Tab to review the actions. Escape cancels.")
        )

    def key(self, _, event):
        if not self.frame or not self.on_adjust:
            return False
        key = event.keyval
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if self.on_review and not modifiers and key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.on_review()
            return True
        delta = {Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1), Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0)}
        if key not in delta or modifiers not in (0, Gdk.ModifierType.SHIFT_MASK):
            return False
        step = 1 if modifiers else 25
        x, y = (self.point.x, self.point.y) if self.point else (500, 500)
        dx, dy = delta[key]
        a, b = (max(0, min(1000, v + step * d)) for v, d in ((x, dx), (y, dy)))
        if (a, b) != (x, y):
            self.on_adjust(a, b)
        return True

    def display(self, frame, point):
        self.frame, self.point = frame, point
        self.queue_draw()

    def layout(self):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        im = self.frame.pixbuf
        scale = min(w / im.get_width(), h / im.get_height())
        iw, ih = scale * im.get_width(), scale * im.get_height()
        return (w - iw) / 2, (h - ih) / 2, iw, ih, scale

    def paint(self, widget, ctx):
        if self.frame is None:
            return
        x, y, iw, ih, scale = self.layout()
        ctx.save()
        ctx.translate(x, y)
        ctx.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(ctx, self.frame.pixbuf, 0, 0)
        ctx.paint()
        ctx.restore()
        if self.has_focus():
            ctx.save()
            for color, width in [((1, 1, 1), 7), ((0, 0.18, 0.43), 3)]:
                ctx.set_source_rgb(*color)
                ctx.set_line_width(width)
                ctx.rectangle(4, 4, self.get_allocated_width() - 8, self.get_allocated_height() - 8)
                ctx.stroke()
            ctx.restore()
        if self.point:
            px = x + self.point.x * iw / 1000
            py = y + self.point.y * ih / 1000
            for color, width in [((1, 1, 1), 8), ((0.92, 0.24, 0.12), 4)]:
                ctx.set_source_rgb(*color)
                ctx.set_line_width(width)
                ctx.arc(px, py, 18, 0, 6.28319)
                ctx.stroke()
            ctx.arc(px, py, 3, 0, 6.28319)
            ctx.fill()

    def pick(self, _, event):
        if self.frame is None or not self.on_pick:
            return
        x, y, iw, ih, _ = self.layout()
        if x <= event.x < x + iw and y <= event.y < y + ih:
            self.on_pick(round((event.x - x) / iw * 1000), round((event.y - y) / ih * 1000))


def dialog(owner, title, action, risk=False, width=750, height=-1):
    dlg = Gtk.Dialog(title=title, transient_for=owner, modal=True, destroy_with_parent=True)
    dlg.set_default_size(width, height)
    dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
    ok = dlg.add_button(action, Gtk.ResponseType.OK)
    ok.set_name("risk" if risk else "primary")
    dlg.set_default_response(Gtk.ResponseType.CANCEL)
    body = dlg.get_content_area()
    body.set_spacing(16)
    body.set_border_width(22)
    return dlg, body, ok


def confirm(owner, title, text, action, *, risk=False):
    dlg, body, _ = dialog(owner, title, action, risk)
    add(body, label(text, wrap=True))
    dlg.show_all()
    ok = dlg.run() == Gtk.ResponseType.OK
    dlg.destroy()
    return ok
