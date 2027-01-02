"""Search all saved meetings, name a bookmark and listen before opening a project."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from gi.repository import Gtk, Pango

from . import (
    audio,
    bookmark_view,
    engine,
    policy,
    presence,
    project_lists,
    quotation,
    reprocess_view,
    research,
)
from .ui_parts import add, button, column, dialog, editor, label, pad, put, read, row


def line(value="", style="meta", width=26):
    item = label(value, style)
    item.set_ellipsize(Pango.EllipsizeMode.END)
    item.set_max_width_chars(width)
    return item


def day(item):
    return time.strftime("%b %d, %Y", time.localtime(item.date))


def title(item):
    return " · ".join(part for part in (item.position, item.source, item.heading) if part)


def entry(box, name, detail, hit):
    r = Gtk.ListBoxRow()
    r.key = hit
    body = pad(column(4), 11)
    r.add(body)
    add(body, line(name, "recorded"))
    add(body, line(detail))
    if hit.quote:
        add(body, line(hit.quote, "meta"))
    r.get_accessible().set_name(f"{name}. {detail}. {hit.quote[:140]}")
    box.add(r)
    return r


class Browser:
    def __init__(self, w, initial, *, picking=False):
        self.picking = picking
        self.to_chat = False
        self.guard = presence.Guard()
        self.w = w
        self.store = w.meetings.store
        self.device = w.options["output"]
        self.hit = self.prefer = self.queued = None
        self.dlg, body, self.ok = dialog(
            w, "Find passage", "Open project", width=1080, height=542 if w.compact else 745
        )
        if w.compact:
            self.dlg.get_style_context().add_class("compact")
            body.set_spacing(10)
            body.set_border_width(16)
        self.again = self.dlg.add_button("New transcript…", 101) if not picking else None
        self.to_draft = (
            self.dlg.add_button("Use in Chats…", 102) if not picking and quotation.allowed() else None
        )
        self.lookup = project_lists.Latest(self.dlg)
        self.player = project_lists.Latest(self.dlg)
        top = add(body, row())
        add(top, label("Find a passage", "title"))
        self.query = add(top, Gtk.SearchEntry(), True)
        self.query.set_name("passage-query")
        self.query.set_placeholder_text("Words, speaker or bookmark name")
        self.query.set_max_length(256)
        self.query.get_accessible().set_name("Search across saved meetings")
        self.query.set_text(initial)
        self.only = add(top, Gtk.CheckButton(label="Bookmarks only"))
        self.only.set_size_request(-1, 44)
        split = add(body, row(16), True)
        results = add(split, column(6))
        results.set_size_request(408 if w.compact else 438, -1)
        self.summary = add(results, line("Saved bookmarks", "meta"))
        scroll = add(results, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.listing = Gtk.ListBox()
        self.listing.set_name("recordings")
        self.listing.set_activate_on_single_click(False)
        self.listing.get_accessible().set_name("Matching passages")
        self.empty = label("Looking up bookmarks…", "meta", wrap=True, align=0.5)
        self.empty.show()
        self.listing.set_placeholder(self.empty)
        scroll.add(self.listing)
        self.pages = project_lists.Pages(results, "passages", self.show_rows, 32)
        right = add(split, column(8), True)
        self.heading = add(right, line("Original audio", "title", 32))
        sub = add(right, row(6))
        self.subtitle = add(sub, line("", "recorded", 38), True)
        self.edit = add(sub, button("Name bookmark", self.rename, style="key"))
        self.edit.set_no_show_all(True)
        self.caption = add(right, line("", "meta", 54))
        box, self.preview, _ = editor("A nearby transcript appears here when available.", False, "response")
        self.preview.get_accessible().set_name("Passage preview")
        add(right, box, True)
        buttons = add(right, row(8))
        self.context = add(
            buttons, button("Play context", self.listen, "media-playback-start-symbolic", "primary"), True
        )
        self.here = add(buttons, button("From here", lambda: self.listen(exact=True)), True)
        self.here.get_accessible().set_description("Play from the displayed timestamp without the lead-in")
        self.feedback = add(body, line("", "meta", 84))
        self.listing.connect("row-selected", self.selected)
        self.listing.connect("row-activated", lambda _, r: self.accept(r))
        self.query.connect("changed", self.invalidate)
        self.query.connect("search-changed", self.run)
        self.only.connect("toggled", self.reload)
        self.dlg.show_all()
        self.query.grab_focus()
        self.reload()

    def accept(self, r):
        if r and r.get_parent() == self.listing and self.hit is r.key:
            self.dlg.response(Gtk.ResponseType.OK)

    def rename(self):
        hit = self.hit
        if not hit or not hit.mark or not hit.mark.take:
            return
        self.stop()
        if bookmark_view.edit(self.dlg, Path(hit.link["path"]).parent, hit.mark) is not None:
            self.prefer = hit.identity
            self.reload()

    def invalidate(self, *_):
        self.lookup.cancel()
        self.stop()
        self.empty.set_text("Searching…")
        self.pages.reset(())
        self.summary.set_text("Searching saved meetings…")
        self.feedback.set_text("")

    def reload(self, *_):
        self.invalidate()
        self.run()

    def run(self, *_):
        text = self.query.get_text().strip()
        only = self.only.get_active()

        def ready(result):
            rows = [(title(x), f"{day(x)} · {x.title}", x) for x in result.hits]
            kind = "matches" if text else "bookmarked tracks"
            if result.more:
                description = f"First {len(rows)} {kind} · refine search"
            elif len(rows) == 1:
                description = "1 match" if text else "1 bookmarked track"
            else:
                description = f"{len(rows)} {kind}"
            self.summary.set_text(description)
            self.empty.set_text(
                "No matches. Try another phrase." if text else "No bookmarks yet. Search for spoken words."
            )
            i = next((i for i, r in enumerate(result.hits) if r.identity == self.prefer), 0)
            self.prefer = result.hits[i].identity if result.hits else None
            self.pages.reset(rows, i)
            self.prefer = None
            if result.issues:
                self.feedback.set_text("Some sources need review. Check each project’s Audio and History.")

        def failed():
            self.summary.set_text("Search interrupted")
            self.empty.set_text("Could not search. Check the library and try again.")

        self.lookup.run(
            lambda stop: research.search(self.store, text, bookmarks_only=only, stop=stop), ready, failed
        )

    def show_rows(self, rows):
        prefer = next((hit for _, _, hit in rows if hit.identity == self.prefer), None)
        selected = project_lists.replace_rows(self.listing, rows, entry, prefer)
        self.selected(self.listing, selected)
        if selected and rows and rows[0][-1] is not selected.key:
            selected.grab_focus()

    def selected(self, _, selection):
        self.stop()
        item = self.hit = selection.key if selection and selection.get_parent() == self.listing else None
        ready = bool(quotation.allowed() and quotation.excerpt(item))
        if self.picking:
            self.ok.set_label("Review quotation…")
            self.ok.set_sensitive(ready)
        else:
            if self.to_draft:
                self.to_draft.set_sensitive(ready)
            self.ok.set_sensitive(bool(item))
            self.again.set_sensitive(
                bool(item and item.link and item.link.get("take") and item.link.get("file"))
            )
            self.ok.set_label("Open passage" if item and item.offset is not None else "Open project")
        self.edit.set_visible(bool(not self.picking and item and item.mark and item.mark.take))
        self.here.set_sensitive(bool(item and item.link))
        self.context.set_sensitive(bool(item and item.link))
        self.heading.set_text(item.title if item else "Original audio")
        self.subtitle.set_text(title(item) if item else "")
        self.caption.set_text("")
        put(self.preview, item.quote if item else "")
        if not item:
            self.feedback.set_text(
                "Search the latest saved words or browse bookmarks without a transcript."
            )
            return
        detail = [day(item)]
        if item.mark:
            detail.append(f"Bookmark {item.mark.number}")
            if item.quote:
                detail.append("Nearby words")
        if item.speaker and item.heading != item.speaker:
            detail.append(item.speaker)
        self.caption.set_text(" · ".join(detail))
        if not item.link:
            note = "Text only. There is no original recording linked to this passage."
        elif item.mark and not item.quote:
            note = "No nearby transcript. Listen to the original bookmark or give it a name."
        elif item.mark:
            note = "Nearby words can be approximate. Play context starts up to six seconds before the mark."
        else:
            note = "Play context includes up to two seconds before the line. Check the words against the audio."
        self.feedback.set_text(note)

    def stop(self, message=""):
        self.player.cancel()
        self.context.set_label("Play context")
        self.here.set_sensitive(bool(self.hit and self.hit.link))
        if message:
            self.feedback.set_text(message)

    def listen(self, exact=False):
        if self.player.current:
            self.stop("Stopped.")
            return
        item = self.hit
        if not item or not item.link:
            return
        start, length = (item.at, 20) if exact else item.excerpt()
        self.context.set_label("Stop")
        self.here.set_sensitive(False)
        self.feedback.set_text(f"Playing {item.source} from {audio.stamp(start)} · {day(item)}")
        guard = presence.Guard()

        def play(stop):
            path = item.resolve()
            if not path:
                return "The original audio or bookmark changed. Reopen the library to check."
            if guard.expired():
                return "Stopped."
            try:
                audio.play(
                    path,
                    start,
                    stop,
                    lambda _: None,
                    seconds=length,
                    device=self.device,
                    expected=item.link.get("file"),
                )
            except engine.Cancelled:
                return "Stopped."
            except ValueError, RuntimeError:
                return "Could not play from this time. Try Play context or check the audio output."
            return "Finished playing this excerpt."

        self.player.run(
            play,
            self.stop,
            lambda: self.stop("Could not play. Check the original recording and audio output."),
        )

    def open(self):
        try:
            while not self.w.closing and policy.fresh():
                response = self.dlg.run()
                if response == Gtk.ResponseType.OK:
                    return self.hit if self.ok.is_sensitive() and not self.guard.expired() else None
                if (
                    response == 102
                    and self.to_draft
                    and self.to_draft.is_sensitive()
                    and not self.guard.expired()
                ):
                    self.to_chat = True
                    return self.hit
                if response != 101 or self.picking or not self.hit or self.guard.expired():
                    return None
                self.stop()
                item = self.hit
                try:
                    path = item.resolve()
                    if not path or not self.again.is_sensitive():
                        raise ValueError()
                    self.queued = reprocess_view.choose(
                        self.dlg,
                        self.w,
                        path.parent,
                        item.link["take"],
                        {item.source: item.link["file"]},
                        item.title,
                    )
                    if self.queued:
                        return None
                except OSError, ValueError, RecursionError:
                    self.feedback.set_text("Check the recording before starting another transcript.")
            return None
        finally:
            self.dlg.destroy()


def find(w, initial=""):
    state = w.meetings
    if (
        w.mode != "Meeting"
        or w.closing
        or w.busy
        or state.open_dialog
        or not state.store
        or not state.flush()
    ):
        return
    state.open_dialog = True
    try:
        browser = Browser(w, initial)
        item = browser.open()
    except OSError, ValueError, sqlite3.Error:
        w.info("Could not open passage search. Check the meeting library.")
        return
    finally:
        state.open_dialog = False
    if browser.queued:
        reprocess_view.start(w, browser.queued)
        return
    if not item or w.closing or not policy.fresh():
        return
    if browser.to_chat:
        w.chat.quotation.hold(item)
        return
    if not state.load(item.project):
        return
    found = item.locate(read(w.draft), w.names.snapshot())
    if found:
        w.finder.reveal(*found)
        w.info(
            "Opened nearby words. Use the bookmark to hear the saved time."
            if item.mark
            else "Opened the matching line."
        )
    elif item.offset is None:
        w.info("Opened the project. Find passage can play bookmarks before transcription finishes.")
    else:
        w.info("The text changed. Search again for this passage.")
