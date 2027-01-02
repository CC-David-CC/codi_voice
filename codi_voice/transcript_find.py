"""Navigate the current meeting without editing it or owning the selection."""

from __future__ import annotations

import re

from gi.repository import GLib, Gtk

from . import speakers
from .ui_parts import add, button, label, read


class TranscriptFind(Gtk.Box):
    def __init__(self, view, header):
        super().__init__(spacing=8)
        self.view = view
        self.header = header
        self.buf = view.get_buffer()
        self.tag = self.buf.create_tag("found-text", background="#ffe08b", foreground="#293421")
        self.mark = self.buf.create_mark(None, self.buf.get_start_iter(), True)
        self.entry = add(self, Gtk.SearchEntry(), True)
        self.entry.set_name("transcript-find")
        self.entry.set_placeholder_text("Find a word, name or time")
        self.entry.get_accessible().set_name("Find in transcript")
        self.entry.set_width_chars(9)
        self.unclear = add(self, button("Unclear", self.review, style="scope", toggle=True))
        self.unclear.get_accessible().set_description(
            "Find speech gaps, overlapping, mixed and unlabeled speech"
        )
        self.count = add(self, label("", "meta"))
        self.previous = add(self, button("Previous", lambda: self.move(-1), "go-up-symbolic"))
        self.next = add(self, button("Next", lambda: self.move(1), "go-down-symbolic"))
        add(self, button("Done", self.close, style="plain"))
        self.pending = None
        self.revealed = False
        self.matches = []
        self.index = 0
        self.entry.connect("changed", self.schedule)
        self.entry.connect("activate", lambda *_: self.move(1))
        self.entry.connect("stop-search", lambda *_: self.close())
        self.buf.connect("changed", self.schedule)
        header.add_named(self, "find")

    def active(self):
        return self.header.get_visible_child() == self

    def open(self):
        if not self.active():
            self.header.set_visible_child(self)
            self.scan()
        self.entry.grab_focus()

    def close(self):
        if not self.active():
            return
        self.header.set_visible_child_name("title")
        self.unclear.set_active(False)
        self.entry.set_text("")
        self.scan()

    def review(self):
        self.entry.set_sensitive(not self.unclear.get_active())
        self.scan()
        if self.active() and not self.unclear.get_active():
            self.entry.grab_focus()

    def reveal(self, start, end):
        """Show a research result without owning the X11 text selection."""
        self.close()
        self.buf.remove_tag(self.tag, *self.buf.get_bounds())
        pos = self.buf.get_iter_at_offset(start)
        self.buf.apply_tag(self.tag, pos, self.buf.get_iter_at_offset(end))
        self.buf.place_cursor(pos)
        self.buf.move_mark(self.mark, pos)
        self.revealed = True
        self.view.grab_focus()
        # GTK estimates line heights until the new transcript has been laid out.
        # Recenter after wrapping and speaker tags settle. Never select text.
        self.view.scroll_to_mark(self.mark, 0.04, True, 0, 0.45)
        remaining = 8

        def center():
            nonlocal remaining
            cursor = self.buf.get_iter_at_mark(self.buf.get_insert())
            if not self.revealed or not self.view.get_mapped() or cursor.get_offset() != start:
                return False
            area = self.view.get_visible_rect()
            location = self.view.get_iter_location(cursor)
            target = location.y - (area.height - location.height) * 0.45
            adj = self.view.get_vadjustment()
            target = min(max(0, target), max(0, adj.get_upper() - adj.get_page_size()))
            if remaining < 8 and abs(adj.get_value() - target) < 2:
                return False
            adj.set_value(target)
            remaining -= 1
            return remaining > 0

        GLib.timeout_add(52, center)

    def schedule(self, *_):
        if self.revealed:
            self.revealed = False
            self.buf.remove_tag(self.tag, *self.buf.get_bounds())
        if self.active():
            if self.pending:
                GLib.source_remove(self.pending)
            self.pending = GLib.timeout_add(100, self.scan)

    def scan(self):
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = None
        query = self.entry.get_text()
        self.matches = []
        self.index = 0
        uncertain = self.unclear.get_active()
        if uncertain:
            self.matches = [
                m.span("label") for m in speakers.HEADER.finditer(read(self.view)) if not m["number"]
            ]
        elif query:
            pattern = re.compile(re.escape(query), re.IGNORECASE)
            self.matches = [m.span() for m in pattern.finditer(read(self.view))]
        self.previous.set_sensitive(len(self.matches) > 1)
        self.next.set_sensitive(len(self.matches) > 1)
        self.count.set_text("No matches" if query or uncertain else "")
        self.move(0)
        return False

    def move(self, delta):
        if self.pending:
            self.scan()
            return
        self.buf.remove_tag(self.tag, *self.buf.get_bounds())
        if not self.matches:
            return
        self.index = (self.index + delta) % len(self.matches)
        self.count.set_text(f"{self.index + 1} of {len(self.matches)}")
        start, end = self.matches[self.index]
        hit = self.buf.get_iter_at_offset(start)
        self.buf.apply_tag(self.tag, hit, self.buf.get_iter_at_offset(end))
        self.buf.move_mark(self.mark, hit)
        self.view.scroll_to_mark(self.mark, 0.08, True, 0.0, 0.5)
