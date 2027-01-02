"""Touch, keyboard and local speech selection from an unmodified window snapshot."""

from __future__ import annotations

from gi.repository import Gdk, GLib, Gtk, Pango

from . import control_lookup, desktop, numbered, policy, presence
from .ui_parts import Preview, add, button, column, dialog, label, pad, row, style_button


class Picture(Preview):
    """Badge graphics never enter the snapshot used by vision or by click review."""

    def __init__(self, select):
        super().__init__()
        self.select = select
        self.choices = ()
        self.start = 0
        self.focused = None
        self.pressed = None
        self.get_accessible().set_name("Numbered window preview. Choose a control from the adjacent list.")
        self.set_size_request(240, 145)
        self.add_events(Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.connect("button-release-event", self.release)

    def show_page(self, frame, choices, start):
        self.choices, self.start = choices, start
        self.pressed = self.focused = None
        self.display(frame, None)

    def layout_badges(self):
        if not self.frame:
            return ()
        x, y, iw, ih, _ = self.layout()
        t = self.frame.target
        boxes = numbered.badges(self.choices, t.bounds[2] * t.scale, t.bounds[3] * t.scale, iw, ih)
        return tuple((x + u, y + v) for u, v in boxes)

    def hit(self, x, y):
        for n, (u, v) in enumerate(self.layout_badges(), 1 + self.start):
            if (x - u) ** 2 + (y - v) ** 2 <= 22**2:
                return n
        return None

    def pick(self, _, event):
        if event.button == 1 and self.is_sensitive():
            self.pressed = (self.hit(event.x, event.y), event.x, event.y)

    def release(self, _, event):
        pressed, self.pressed = self.pressed, None
        if not pressed or event.button != 1 or not self.is_sensitive():
            return
        n, x, y = pressed
        if n and self.hit(event.x, event.y) == n and (x - event.x) ** 2 + (y - event.y) ** 2 < 16**2:
            self.select(n)

    def paint(self, widget, cr):
        super().paint(widget, cr)
        badges = self.layout_badges()
        if not badges:
            return
        x, y, iw, ih, _ = self.layout()
        t = self.frame.target
        sx = iw / (t.bounds[2] * t.scale)
        sy = ih / (t.bounds[3] * t.scale)
        cr.save()
        for n, (box, (u, v)) in enumerate(zip(self.choices, badges, strict=True), self.start + 1):
            left, top, width, height = box.rect
            a, b, w, h = x + left * sx, y + top * sy, width * sx, height * sy
            for color, thick in [((1, 1, 1), 5), ((0.02, 0.28, 0.32), 2)]:
                cr.set_source_rgb(*color)
                cr.set_line_width(thick)
                cr.rectangle(a, b, w, h)
                cr.stroke()
                if not (a <= u <= a + w and b <= v <= b + h):
                    cr.move_to(u, v)
                    cr.line_to(a + w / 2, b + h / 2)
                    cr.stroke()
            if self.focused == n:
                cr.set_source_rgba(0.65, 0.96, 0.29, 0.35)
                cr.rectangle(a, b, w, h)
                cr.fill()
        cr.select_font_face("DejaVu Sans", 0, 1)
        cr.set_font_size(20)
        for n, (u, v) in enumerate(badges, self.start + 1):
            cr.set_source_rgb(0.03, 0.16, 0.19)
            cr.arc(u, v, 22, 0, 6.284)
            cr.fill()
            cr.set_source_rgb(*((1, 0.78, 0.19) if self.focused == n else (0.79, 1, 0.61)))
            cr.arc(u, v, 19, 0, 6.284)
            cr.fill()
            cr.set_source_rgb(0.03, 0.16, 0.19)
            dx, dy, tw, th, *_ = cr.text_extents(str(n))
            cr.move_to(u - dx - tw / 2, v - dy - th / 2)
            cr.show_text(str(n))
        cr.restore()


class Numbers:
    def __init__(self, w):
        self.w = w
        self.guard = None
        self.frame = None
        self.items = ()
        self.page = 0
        self.buttons = []
        compact = w.compact
        shell = column()
        shell.set_name("panel")
        w.pages.add_named(shell, "numbers")
        panel = add(shell, pad(column(8 if compact else 14), 12 if compact else 20), True)
        top = add(panel, row(8))
        self.back = add(top, button("Back", self.close, "go-previous-symbolic"))
        self.title = add(top, label("Numbered controls", "title"), True)
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        self.clock = add(top, label("00:00", "status"))
        self.meter = add(top, Gtk.ProgressBar())
        self.meter.set_size_request(95, -1)
        self.meter.get_accessible().set_name("Microphone level")
        self.mic = add(
            top, button("Say a number", w.toggle_mic, "audio-input-microphone-symbolic", "primary")
        )
        body = add(panel, row(12), True)
        self.picture = add(body, Picture(self.pick), True)
        side = add(body, column(7))
        side.set_size_request(305 if compact else 365, -1)
        self.scroll = add(side, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_min_content_height(105)
        self.scroll.get_accessible().set_name("Available numbered controls")
        self.listing = column(4)
        self.scroll.add(self.listing)
        self.nav = add(side, row(6))
        self.prev = add(self.nav, button("", lambda: self.turn(-1), "go-previous-symbolic", "key"))
        self.prev.get_accessible().set_name("Previous controls")
        self.count = add(self.nav, label("", "meta", align=0.5), True)
        self.next = add(self.nav, button("", lambda: self.turn(1), "go-next-symbolic", "key"))
        self.next.get_accessible().set_name("Next controls")
        bottom = add(panel, row(8))
        self.hint = add(bottom, label("", "status", wrap=True), True)
        self.hint.set_max_width_chars(38 if compact else 60)
        self.field = add(bottom, Gtk.Entry())
        self.field.set_width_chars(4)
        self.field.set_max_width_chars(5)
        self.field.set_max_length(3)
        self.field.set_placeholder_text("No.")
        self.field.set_input_purpose(Gtk.InputPurpose.DIGITS)
        self.field.get_accessible().set_name("Control number")
        self.field.connect("activate", lambda *_: self.entry())
        self.review = add(bottom, button("Review", self.entry, style="primary"))

    @property
    def active(self):
        return self.frame is not None

    def valid(self):
        return (
            self.active
            and self.frame is self.w.frame
            and self.w.mode == "Screen"
            and not self.guard.expired()
            and control_lookup.allowed()
        )

    def reset(self):
        self.frame = self.guard = None
        self.items = ()
        self.field.set_text("")
        self.title.set_text("Numbered controls")
        self.hint.set_text("")
        self.picture.show_page(None, (), 0)
        for b in self.buttons:
            b.destroy()
        self.buttons = []

    def close(self):
        if not self.w.busy:
            self.reset()
            self.w.refresh()
            self.w.numbers_button.grab_focus()
            self.w.info("Back to the original snapshot.")

    def open(self):
        w = self.w
        if w.busy or w.mode != "Screen" or not w.frame or not control_lookup.allowed() or presence.away():
            return
        frame = w.frame
        if not frame.target.owner:
            w.info("This snapshot is read-only. Its window owner could not be verified.")
            return
        w.reader.close()
        self.reset()
        w.info("Looking for controls in the selected window…")

        def display(choices):
            if not choices:
                w.info(control_lookup.UNAVAILABLE)
                return
            # Scan results describe the screen in front of Codi right now.
            # Never draw them on an older image.
            desktop.same_snapshot(frame)
            self.frame = frame
            self.guard = presence.Guard()
            self.items = choices
            self.title.set_text("Controls · " + frame.target.app)
            self.populate(0)
            w.info("Select a number to review one click. Nothing has been sent.")
            GLib.idle_add(self.focus_first)

        control_lookup.lookup(w, frame, display)

    def focus_first(self):
        if self.valid() and self.buttons and not self.w.busy:
            self.buttons[0].grab_focus()
        return False

    def entry(self):
        value = self.field.get_text().strip()
        if not value.isascii() or not value.isdigit():
            self.w.info("Enter a control number.")
            return
        self.pick(numbered.number(value))

    def receive(self, text):
        if not self.valid() or self.w.busy:
            return
        request = numbered.words(text)
        if request in ("hide numbers", "back to screen"):
            self.close()
        elif request in ("next page", "previous page"):
            self.turn(1 if request.startswith("next") else -1)
        else:
            self.pick(numbered.number(text))

    def turn(self, delta):
        if self.valid() and not self.w.busy:
            to = self.page + delta
            if 0 <= to * numbered.PAGE < len(self.items):
                self.populate(to)
                self.focus_first()

    def populate(self, page):
        self.page = page
        start = page * numbered.PAGE
        items = self.items[start : start + numbered.PAGE]
        self.picture.show_page(self.frame, items, start)
        self.field.set_text("")
        self.count.set_text(f"{start + 1}–{start + len(items)} of {len(self.items)}")
        self.prev.set_sensitive(page > 0)
        self.next.set_sensitive(start + len(items) < len(self.items))
        self.nav.set_visible(len(self.items) > numbered.PAGE)
        self.hint.set_text(
            "Tap a badge or say “Number three”. Check the marker before clicking."
            if policy.allowed("microphone")
            else "Tap a badge or enter its number. Check the marker before clicking."
        )
        for b in self.buttons:
            b.destroy()
        self.buttons = []
        for n, item in enumerate(items, start + 1):
            b = add(self.listing, Gtk.Button())
            b.set_name("number-choice")
            b.set_focus_on_click(False)
            line = row(8)
            b.add(line)
            add(line, label(str(n), "number-tag", align=0.5)).set_size_request(43, -1)
            name = add(line, label(item.name, "number-label"), True)
            name.set_ellipsize(Pango.EllipsizeMode.END)
            name.set_max_width_chars(14 if self.w.compact else 17)
            b.get_accessible().set_name(f"Control {n}, {item.kind}, {item.name}")
            b.get_accessible().set_description("Review the marked point before clicking.")
            b.connect("clicked", lambda _, index=n: self.pick(index))
            b.connect(
                "notify::has-focus", lambda btn, _, index=n: self.mark(index if btn.has_focus() else None)
            )
            self.buttons.append(b)
        self.listing.show_all()
        self.scroll.get_vadjustment().set_value(0)

    def mark(self, n):
        self.picture.focused = n
        self.picture.queue_draw()

    def sync(self):
        w = self.w
        if not self.active:
            return
        if not self.valid():
            self.reset()
            return
        for c in (self.back, self.picture, self.scroll, self.nav, self.field, self.review):
            c.set_sensitive(not w.busy)
        self.mic.set_visible(policy.allowed("microphone"))
        self.mic.set_sensitive(not w.busy or w.recording and not w.finish.is_set())
        self.clock.set_visible(w.recording)
        self.meter.set_visible(w.recording)
        style_button(
            self.mic,
            "Finish" if w.recording else "Say a number",
            "media-playback-stop-symbolic" if w.recording else "audio-input-microphone-symbolic",
        )

    def readings(self, t, value):
        self.clock.set_text(t)
        self.meter.set_fraction(value)

    def pick(self, n):
        w = self.w
        if not self.valid() or w.busy:
            return
        if type(n) is not int or not 1 <= n <= len(self.items):
            w.info(f"Choose one number from 1 to {len(self.items)}. No click sent.")
            self.field.select_region(0, -1)
            return
        if (n - 1) // numbered.PAGE != self.page:
            self.populate((n - 1) // numbered.PAGE)
        self.mark(n)
        self.field.set_text("")
        frame, choices = self.frame, self.items
        control = choices[n - 1]
        t = frame.target
        point = control.point(t.bounds[2] * t.scale, t.bounds[3] * t.scale)
        area = w.get_display().get_monitor_at_window(w.get_window()).get_workarea()
        dlg, body, ok = dialog(
            w,
            "Review numbered control",
            "Click once",
            risk=True,
            width=min(1360, area.width - 55),
            height=min(810, area.height - 60),
        )
        if w.compact:
            dlg.get_style_context().add_class("compact")
        title = add(body, label(f"{n}   ·   {control.name}", "title"))
        title.set_ellipsize(Pango.EllipsizeMode.END)
        image = add(body, Preview(), True)
        image.set_size_request(160, 100)
        image.get_accessible().set_name(f"Marked position in {t.app}")
        image.display(frame, point)
        note = add(
            body,
            label(
                f"{t.app} · {control.kind} at {point.x / 10:g}% across, {point.y / 10:g}% down. Check the red circle. Cancel to pick another number.",
                "status",
                wrap=True,
            ),
        )
        note.set_max_width_chars(67)
        ok.get_accessible().set_description(
            f"One click on control {n} in {t.app} after checking the snapshot again."
        )
        guard = presence.Guard()

        def current():
            if (
                guard.expired()
                or not self.valid()
                or self.frame is not frame
                or self.items is not choices
                or w.closing
            ):
                dlg.response(Gtk.ResponseType.CANCEL)
            return True

        watcher = GLib.timeout_add(150, current)
        try:
            dlg.show_all()
            dlg.get_widget_for_response(Gtk.ResponseType.CANCEL).grab_focus()
            confirmed = dlg.run() == Gtk.ResponseType.OK
        finally:
            GLib.source_remove(watcher)
            dlg.destroy()
        if (
            not confirmed
            or guard.expired()
            or not self.valid()
            or self.frame is not frame
            or self.items is not choices
            or w.busy
            or w.closing
        ):
            return

        def act(fresh):
            if guard.expired() or frame is not w.frame or not control_lookup.allowed() or fresh != choices:
                raise RuntimeError("Controls changed. Capture the window again. No click sent.")
            desktop.reviewed_click(frame, point)
            w.frame = w.point = None
            w.info(f"Sent one click for number {n}. Capture again to see the result.")

        # Consume the entire set before checking it again. A failed attempt
        # cannot become a delayed click or fall back to a plain coordinate.
        self.reset()
        w.info("Checking the selected control and window again…")
        control_lookup.lookup(w, frame, act)

    def shortcut(self, event):
        if not self.valid() or self.w.busy:
            return False
        key = event.keyval
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        if mods == Gdk.ModifierType.CONTROL_MASK and key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.entry()
            return True
        if mods:
            return False
        if key == Gdk.KEY_Escape:
            self.close()
        elif key in (Gdk.KEY_Page_Down, Gdk.KEY_Page_Up):
            self.turn(1 if key == Gdk.KEY_Page_Down else -1)
        elif key == Gdk.KEY_F11:
            self.w.info("Back returns to the snapshot and questions.")
        elif not self.field.has_focus() and (
            Gdk.KEY_0 <= key <= Gdk.KEY_9 or Gdk.KEY_KP_0 <= key <= Gdk.KEY_KP_9
        ):
            self.field.grab_focus()
            self.field.set_text(str(key - (Gdk.KEY_KP_0 if key >= Gdk.KEY_KP_0 else Gdk.KEY_0)))
            self.field.set_position(-1)
        else:
            return False
        return True
