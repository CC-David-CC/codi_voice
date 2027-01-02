"""Review a single excerpt locally before adding it to an account-specific draft."""

from __future__ import annotations

import sqlite3

from gi.repository import GLib, Gtk, Pango

from . import policy, presence, quotation, server_view
from .ui_parts import add, dialog, editor, label, put, read


def review(parent, target, hit):
    dlg, body, ok = dialog(
        parent, "Review quotation", "Add to draft", width=830, height=526 if parent.compact else 660
    )
    try:
        if parent.compact:
            dlg.get_style_context().add_class("compact")
            body.set_border_width(16)
            body.set_spacing(9)

        def heading(value, style):
            item = add(body, label(value, style))
            item.set_ellipsize(Pango.EllipsizeMode.END)
            item.set_max_width_chars(52)
            item.get_accessible().set_description(value)

        name = target.machine.name
        if target.machine.alias:
            name += f" ({target.machine.alias})"
        heading(f"{target.product} on {name}", "title")
        heading(target.title, "recorded")
        server_view.roots(
            body, [target.project] if target.key[-1] is not None else target.machine.scope.roots
        )
        message = (
            "Only the bookmark name is available. "
            if not hit.quote
            else "These are nearby words. Check them against the audio. "
            if hit.mark
            else "Check for errors or private details. "
        )
        note = add(
            body,
            label(
                message
                + "Edit the quotation below. This adds text to the local draft. Sending or inserting it requires a separate review.",
                "meta",
                wrap=True,
            ),
        )
        note.set_max_width_chars(64)
        box, field, _ = editor()
        field.get_accessible().set_name("Quotation to add to the draft")
        add(body, box, True)

        def prepared():
            return quotation.prepare(read(field), bookmark=not hit.quote)

        field.get_buffer().connect("changed", lambda *_: ok.set_sensitive(bool(prepared())))
        put(field, quotation.excerpt(hit))
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK and ok.get_sensitive():
            return prepared()
        return None
    finally:
        dlg.destroy()


class Insert:
    def __init__(self, pane):
        self.pane = pane
        self.held = self.timer = self.guard = None

    def clear(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.held = self.timer = self.guard = None
        self.pane.passage.set_label("Passage…")
        self.pane.passage.set_name("plain")

    def expire(self):
        self.timer = None
        self.clear()
        return False

    def hold(self, hit):
        w = self.pane.owner
        if not quotation.allowed() or w.closing or presence.away():
            return
        self.clear()
        self.held = hit
        self.guard = presence.Guard()
        self.timer = GLib.timeout_add_seconds(300, self.expire)
        self.pane.passage.set_label("Use quote…")
        self.pane.passage.set_name("switcher")
        w.choose("Chats")
        if w.mode != "Chats" or w.closing or self.guard is None or self.guard.expired():
            self.clear()
            return
        w.info("Choose a chat, then tap Use quote to review the passage.")

    def sync(self):
        p = self.pane
        visible = bool(
            quotation.allowed()
            and p.owner.meetings.store
            and not p.machines.error
            and not p.archived
            and not (p.view and p.view.chat.child)
        )
        p.passage.set_visible(visible and not p.owner.recording)
        p.passage.set_sensitive(bool(visible and not p.reviewing and quotation.Target.capture(p)))

    def open(self):
        p = self.pane
        w = p.owner
        state = w.meetings
        if p.reviewing or state.open_dialog or not state.store or presence.away():
            return
        target = quotation.Target.capture(p)
        if not target:
            return
        guard = self.guard or presence.Guard()
        hit = self.held
        self.clear()
        if guard.expired():
            w.info("Choose the passage again after unlocking.")
            return
        draft = read(p.draft)

        def current():
            return (
                not guard.expired()
                and policy.fresh(force=True)
                and quotation.Target.capture(p) == target
                and read(p.draft) == draft
            )

        p.reviewing = state.open_dialog = True
        p.cancel_watch()
        try:
            if not hit:
                from .research_view import Browser

                hit = Browser(w, "", picking=True).open()
            if not hit or not current():
                return
            quotation.check(state.store, hit)
            quote = review(w, target, hit)
            if not quote:
                return
            if not current():
                w.info("The destination or draft changed. Review the passage again.")
                return
            quotation.check(state.store, hit)
            if p.terminals.expanded:
                p.terminals.expand(False)
            put(p.draft, draft + ("\n\n" if draft else "") + quote, end=True)
            p._remember()
            p.draft.grab_focus()
            w.info("Added to this draft only. Review before sending or inserting.")
        except OSError, ValueError, RecursionError, sqlite3.Error:
            w.info("Could not verify the original passage. Find it again before quoting.")
        finally:
            p.reviewing = state.open_dialog = False
            if not w.closing:
                p.sync()
                p.watch()
