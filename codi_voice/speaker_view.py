"""Meeting-only speaker links and a local, per-transcript name editor."""

from __future__ import annotations

import uuid
from pathlib import Path

from gi.repository import Gdk, GLib, Gtk, Pango

from . import audio, speakers
from .ui_parts import add, column, dialog, label, put, read, row


class SpeakerNames:
    def __init__(self, window):
        self.owner = window
        self.view = window.draft
        self.pending = None
        self.sources = {}
        self.marks = {}
        self.saved = []
        buf = self.view.get_buffer()
        self.tag = buf.create_tag(
            "speaker-link", foreground="#126049", weight=Pango.Weight.BOLD, underline=Pango.Underline.SINGLE
        )
        self.time_tag = buf.create_tag("time-link", foreground="#325d78", underline=Pango.Underline.SINGLE)
        buf.connect("changed", self.schedule)
        buf.connect("delete-range", self.deleting)
        self.view.add_events(Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.view.connect("button-release-event", self.tap)

    def deleting(self, buf, start, end):
        # A mark whose bracket is deleted must not move to the next utterance.
        for uid, mark in list(self.marks.items()):
            if buf.get_iter_at_mark(mark).in_range(start, end):
                buf.delete_mark(mark)
                self.marks.pop(uid)
                self.sources.pop(uid)

    def bindings(self):
        buf = self.view.get_buffer()
        return {buf.get_iter_at_mark(mark).get_offset(): uid for uid, mark in self.marks.items()}

    def snapshot(self):
        return [dict(self.sources[uid], offset=offset) for offset, uid in self.bindings().items()]

    def restore(self, entries):
        buf = self.view.get_buffer()
        for mark in self.marks.values():
            buf.delete_mark(mark)
        self.sources.clear()
        self.marks.clear()
        for item in entries:
            if 0 <= item["offset"] < buf.get_char_count():
                self.bind(item)

    def bind(self, item):
        buf = self.view.get_buffer()
        uid = item["id"]
        self.sources[uid] = item
        self.marks[uid] = buf.create_mark(None, buf.get_iter_at_offset(item["offset"]), False)

    def append(self, text, tracks, *, entries=None):
        buf = self.view.get_buffer()
        if buf.get_char_count():
            buf.insert(buf.get_end_iter(), "\n\n")
        offset = buf.get_char_count()
        buf.insert(buf.get_end_iter(), text)
        if entries is None:
            entries = [
                {
                    "id": uuid.uuid4().hex,
                    "source": m["source"],
                    "time": m["time"],
                    "path": str(tracks[m["source"]]),
                    "offset": m.start(),
                }
                for m in speakers.TIMED.finditer(text)
                if m["source"] in tracks
            ]
        for item in entries:
            self.bind(dict(item, offset=offset + item["offset"]))
        buf.place_cursor(buf.get_end_iter())
        self.view.scroll_to_mark(buf.get_insert(), 0, True, 0, 1)

    def linked(self, match, keys):
        if (uid := keys.get(match.start())) is not None:
            source = self.sources[uid]
            if (source["time"], source["source"]) == (match["time"], match["source"]):
                return uid
        return None

    def preview(self, uid):
        item = self.sources.get(uid)
        if not item or self.owner.busy or self.owner.closing or self.owner.mode != "Meeting":
            return False
        source, when, path = item["source"], item["time"], Path(item["path"])
        offset = speakers.seconds(when)
        self.owner.run_job(
            f"Playing eight seconds from {source} at {when}.",
            lambda stop, _: audio.play(
                path, offset, stop, lambda _: None, seconds=8, device=self.owner.options["output"]
            ),
            lambda _: self.owner.info("Finished playing the recording excerpt."),
        )
        return False

    def schedule(self, *_):
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = None
        if self.owner.mode == "Meeting":
            self.pending = GLib.timeout_add(120, self.highlight)

    def highlight(self):
        self.pending = None
        if self.owner.closing or self.owner.mode != "Meeting":
            return False
        buf = self.view.get_buffer()
        buf.remove_tag(self.tag, *buf.get_bounds())
        buf.remove_tag(self.time_tag, *buf.get_bounds())
        text = read(self.view)
        for m in speakers.HEADER.finditer(text):
            start, end = m.span("label")
            buf.apply_tag(self.tag, buf.get_iter_at_offset(start), buf.get_iter_at_offset(end))
        keys = self.bindings()
        for m in speakers.TIMED.finditer(text):
            if self.linked(m, keys):
                start, end = m.span("time")
                buf.apply_tag(self.time_tag, buf.get_iter_at_offset(start), buf.get_iter_at_offset(end))
        return False

    def tap(self, view, event):
        buf = view.get_buffer()
        if event.button != 1 or self.owner.busy or self.owner.mode != "Meeting" or buf.get_has_selection():
            return False
        kind = view.get_window_type(event.window)
        if kind != Gtk.TextWindowType.TEXT:
            return False
        x, y = view.window_to_buffer_coords(kind, int(event.x), int(event.y))
        exact, pos = view.get_iter_at_location(x, y)
        if not exact:
            return False
        start = buf.get_iter_at_line(pos.get_line())
        end = start.copy()
        end.forward_to_line_end()
        line = buf.get_text(start, end, True)
        match = speakers.HEADER.match(line)
        if match and match.start("label") <= pos.get_line_offset() < match.end("label"):
            # Allow GtkTextView to finish its click before moving focus to a dialog.
            GLib.idle_add(self.edit, start.get_offset())
        elif (timed := speakers.TIMED.match(line)) and timed.start(
            "time"
        ) <= pos.get_line_offset() < timed.end("time"):
            keys = self.bindings()
            GLib.idle_add(self.preview, self.linked(timed, {0: keys.get(start.get_offset())}))
        return False

    def edit(self, offset=None):
        if self.owner.mode != "Meeting" or self.owner.busy or self.owner.closing:
            return False
        original = read(self.view)
        group = speakers.people(original)
        match = speakers.HEADER.match(original, offset) if offset is not None else None
        if not group and not match:
            self.owner.info("Tap an unclear label in the transcript to assign a speaker.")
            return False
        selected = int(match["number"] or 0) if match else None
        dlg, body, _ = dialog(self.owner, "Speaker names", "Apply names", width=782)
        if self.owner.compact:
            dlg.get_style_context().add_class("compact")
        add(body, label("Who said what?", "title"))
        note = add(
            body,
            label(
                "Names apply to this transcript only. Leave a name blank to keep the number. "
                "Check the wording and any overlapping speech before sharing.",
                "meta",
                wrap=True,
            ),
        )
        note.set_max_width_chars(67)
        if match:
            assignment = add(body, row(10))
            add(assignment, label(f"Just this line at {match['time']}"))
            turn = add(assignment, Gtk.ComboBoxText(), True)
            turn.get_accessible().set_name("Reassign this line")
            turn.append("0", "Unclear" if selected else match["label"])
            keys = self.bindings()
            current = self.sources.get(self.linked(match, keys), {}).get("path")
            origins = {}
            for m in speakers.HEADER.finditer(original):
                if m["number"]:
                    origins.setdefault(
                        int(m["number"]), self.sources.get(self.linked(m, keys), {}).get("path")
                    )
            for number, person in group.items():
                if person.source != match["source"]:
                    continue
                origin = origins.get(number)
                if origin and current and origin != current and number != selected:
                    continue
                display = f"Speaker {number}"
                if person.name:
                    display += " · " + person.name[:18]
                turn.append(str(number), display)
            new_id = speakers.next_number(original)
            turn.append(str(new_id), f"New speaker {new_id}")
            turn.set_active_id(str(selected))
        scroller = add(body, Gtk.ScrolledWindow(), True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        rows = 2 if match and self.owner.compact else 3
        scroller.set_min_content_height(min(rows, len(group)) * (95 if self.owner.compact else 113))
        scroller.set_no_show_all(not group)
        fields = column(12)
        scroller.add(fields)
        entries = {}
        for number, person in group.items():
            section = add(fields, column(4))
            line = add(section, row())
            name = add(line, label(f"Speaker {number}", "badge"))
            entry = add(line, Gtk.Entry(), True)
            entry.set_name("person")
            name.set_mnemonic_widget(entry)
            entry.set_max_length(48)
            entry.set_input_purpose(Gtk.InputPurpose.NAME)
            entry.set_placeholder_text("Enter a name")
            entry.set_text(person.name)
            entry.get_accessible().set_name(f"Name for Speaker {number}")
            entries[number] = entry
            caption = f"{person.time} · {person.source}    {person.example}"
            sample = add(section, label(caption, "meta"))
            sample.set_ellipsize(Pango.EllipsizeMode.END)
            sample.set_tooltip_text(caption)
        error = add(body, label("", "notice", wrap=True))
        error.set_no_show_all(True)
        dlg.show_all()
        if match and not selected:
            turn.grab_focus()
        else:
            focus = entries[selected or next(iter(group))]
            focus.grab_focus()
            focus.select_region(0, -1)
        try:
            while dlg.run() == Gtk.ResponseType.OK:
                new_number = int(turn.get_active_id() or selected or 0) if match else None
                change = (offset, new_number) if new_number != selected else None
                try:
                    revised = speakers.rename(
                        original, {n: e.get_text() for n, e in entries.items()}, change=change
                    )
                except ValueError as exc:
                    error.set_text(str(exc))
                    error.show()
                    continue
                if revised != original:
                    buf = self.view.get_buffer()
                    line = buf.get_iter_at_mark(buf.get_insert()).get_line()
                    links = [
                        (buf.get_iter_at_offset(item["offset"]).get_line(), item)
                        for item in self.snapshot()
                    ]
                    put(self.view, revised)
                    self.restore(
                        [dict(item, offset=buf.get_iter_at_line(n).get_offset()) for n, item in links]
                    )
                    where = buf.get_iter_at_line(line)
                    buf.place_cursor(where)
                    self.view.scroll_to_mark(buf.get_insert(), 0.05, True, 0, 0.4)
                    self.owner.info("Speaker labels updated. Make notes to include the changes.")
                break
        finally:
            dlg.destroy()
        return False
