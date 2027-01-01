"""Bound the number of GTK rows and keep storage work off the main loop."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from gi.repository import GLib, Gtk

from .ui_parts import add, button, label, row


class Pages:
    """Render a slice, keeping application identities independent of row numbers."""

    def __init__(self, box, what, display, limit=48):
        self.target = box
        self.what = what
        self.display = display
        self.limit = limit
        self.controls = None
        self.items = ()
        self.page = 0
        self.last = 0

    def build(self):
        bar = self.controls = add(self.target, row(6))
        bar.set_name("page-buttons")
        self.back = add(bar, button("‹", lambda: self.move(self.page - 1), style="key"))
        self.back.get_accessible().set_name("Previous " + self.what)
        self.caption = add(bar, label("", "meta", align=0.5), True)
        self.next = add(bar, button("›", lambda: self.move(self.page + 1), style="key"))
        self.next.get_accessible().set_name("Next " + self.what)
        bar.show_all()
        bar.set_no_show_all(True)

    def reset(self, items, index=0):
        self.items = items
        self.last = max(0, (len(items) - 1) // self.limit)
        if not self.controls and self.last:
            self.build()
        if self.controls:
            self.controls.set_visible(bool(self.last))
        self.move(min(index // self.limit, self.last))

    def move(self, page):
        if not 0 <= page <= self.last:
            return
        self.page = page
        first = self.page * self.limit
        end = min(first + self.limit, len(self.items))
        if self.controls:
            self.back.set_sensitive(self.page > 0)
            self.next.set_sensitive(self.page < self.last)
            self.caption.set_text(f"{first + 1}–{end} of {len(self.items)}")
            self.caption.get_accessible().set_name(f"{self.what} {first + 1} to {end} of {len(self.items)}")
        self.display(self.items[first:end])


@dataclass
class Request:
    work: object
    done: object
    failed: object
    stop: threading.Event = field(default_factory=threading.Event)


class Latest:
    """One running task, one replacement at most. Canceled deliveries cannot update GTK."""

    def __init__(self, owner):
        self.mutex = threading.Lock()
        self.active = False
        self.closed = False
        self.current = self.next = None
        owner.connect("destroy", self.close)

    def close(self, *_):
        self.closed = True
        self.cancel()

    def cancel(self):
        with self.mutex:
            if self.current:
                self.current.stop.set()
            self.next = self.current = None

    def run(self, work, done, failed):
        if self.closed:
            return
        self.cancel()
        with self.mutex:
            self.current = self.next = Request(work, done, failed)
            if self.active:
                return
            self.active = True
        threading.Thread(target=self.process, daemon=True, name="meeting-browser").start()

    def process(self):
        while True:
            with self.mutex:
                item, self.next = self.next, None
                if item is None:
                    self.active = False
                    return
            try:
                result = item.work(item.stop)
            except Exception:
                # Each request owns its error UI. A malformed row or a failed
                # device must not strand the next request or leak project text.
                result = None
            if not item.stop.is_set():
                GLib.idle_add(self.deliver, item, result)

    def deliver(self, item, result):
        if not self.closed and self.current is item and not item.stop.is_set():
            self.current = None
            if result is None:
                item.failed()
            else:
                item.done(result)
        return False


def replace_rows(listing, rows, entry, prefer=None):
    for child in listing.get_children():
        child.destroy()
    selected = None
    for title, detail, identity in rows:
        item = entry(listing, title, detail, identity)
        if not selected or prefer is not None and identity == prefer:
            selected = item
    listing.show_all()
    container = listing.get_ancestor(Gtk.ScrolledWindow)
    if container:
        container.get_vadjustment().set_value(0)
    if selected:
        listing.select_row(selected)
    return selected
