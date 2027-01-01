"""An explicit, one-time decision on the exact request visible in Chats."""

from __future__ import annotations

from gi.repository import GLib, Gtk

from . import policy
from .ui_parts import add, confirm, dialog, editor, label, put


class Review:
    def __init__(self, pane, request):
        self.pane = pane
        self.request = request
        owner = pane.owner
        compact = owner.compact
        dlg, body, accept = dialog(
            owner,
            "Review request",
            "Approve once",
            risk=True,
            width=1040 if compact else 1160,
            height=560 if compact else 736,
        )
        self.dlg = dlg
        self.accept = accept
        self.expired = False
        self.checked = None
        self.refuse = None
        if compact:
            dlg.get_style_context().add_class("compact")
            body.set_spacing(8)
            body.set_border_width(14)
        later = dlg.get_widget_for_response(Gtk.ResponseType.CANCEL)
        later.set_label("Later")
        if request.refusal and (request.refusal != "cancel" or policy.allowed("agent_interrupt")):
            cancel = request.refusal == "cancel"
            self.refuse = dlg.add_button("Cancel turn" if cancel else "Decline", Gtk.ResponseType.REJECT)
        dlg.set_default_response(Gtk.ResponseType.CANCEL)
        title = f"{request.label}   ·   {request.chat.product}"
        add(body, label(title, "title"))
        note = (
            "An approved action may run outside the project sandbox. Review the entire request and its destination. Approval applies once."
            if request.supported
            else "One-time approval is unavailable for this action."
        )
        warning = add(body, label(note, "notice", wrap=True))
        warning.set_max_width_chars(65)
        box, text, _ = editor("", False, "review-detail")
        add(body, box, True)
        text.get_accessible().set_name("Destination and exact action for review")
        self.scroll = box.get_child().get_vadjustment()
        server = pane.machine
        where = f"{server.name}   ({server.alias or 'local'})"
        put(
            text,
            f"Computer    {where}\nProject     {request.chat.cwd}\nChat        {request.chat.title}\nTurn        {request.turn}\n\n{request.details}",
        )
        if request.supported:
            self.checked = add(
                body, Gtk.CheckButton(label="I reviewed the destination and the entire action")
            )
            self.checked.connect("toggled", lambda *_: self.update())
            self.checked.set_sensitive(False)
        self.status = add(body, label("", "meta"))
        self.accept.set_sensitive(False)
        self.accept.set_no_show_all(not request.supported)
        self.dlg.connect("notify::is-active", self.focus)
        self.dlg.connect("destroy", lambda *_: self.invalidate())

    def invalidate(self):
        self.expired = True

    def focus(self, *_):
        if self.checked and not self.dlg.is_active():
            self.checked.set_active(False)

    def current(self):
        pane = self.pane
        return (
            not self.expired
            and not pane.owner.closing
            and not pane.owner.busy
            and pane.owner.mode == "Chats"
            and pane.request() is self.request
        )

    def update(self):
        if not self.current():
            self.invalidate()
            self.accept.set_sensitive(False)
            if self.checked:
                self.checked.set_sensitive(False)
            if self.refuse:
                self.refuse.set_sensitive(False)
            self.status.set_text("Request closed or changed. No decision will be sent.")
            return
        if self.checked:
            at_end = self.scroll.get_page_size() > 0 and (
                self.scroll.get_value() + self.scroll.get_page_size() + 1 >= self.scroll.get_upper()
            )
            if at_end:
                self.checked.set_sensitive(True)
            self.accept.set_sensitive(
                self.checked.get_sensitive() and self.checked.get_active() and self.dlg.is_active()
            )
            self.status.set_text(
                "Review only actions you intended. Later leaves the request pending."
                if self.checked.get_sensitive()
                else "Scroll to the end to review all details."
            )
        else:
            self.status.set_text("Later leaves the request pending.")

    def tick(self):
        if not self.expired:
            self.update()
        return True

    def show(self):
        self.dlg.show_all()
        self.dlg.get_widget_for_response(Gtk.ResponseType.CANCEL).grab_focus()
        timer = GLib.timeout_add(120, self.tick)
        try:
            result = self.dlg.run()
            if not self.current():
                return ""
            if result == Gtk.ResponseType.OK and self.request.supported and self.accept.get_sensitive():
                return "accept"
            if result == Gtk.ResponseType.REJECT and self.refuse and self.refuse.get_sensitive():
                if self.request.refusal == "cancel" and not confirm(
                    self.dlg,
                    "Cancel this turn?",
                    "The server offers cancellation for this request. "
                    "This can stop the entire turn. Earlier edits remain.",
                    "Cancel turn",
                    risk=True,
                ):
                    return ""
                return self.request.refusal if self.current() else ""
            return ""
        finally:
            GLib.source_remove(timer)
            self.dlg.destroy()


def respond(pane):
    if pane.reviewing or pane.owner.busy or pane.owner.mode != "Chats":
        return
    shown = pane.request()
    if not shown:
        if pane.native_prompt() and not pane.terminals.enabled:
            pane.terminals.toggle()
            pane.owner.info("Review the original prompt in the terminal.")
        else:
            pane.owner.info("Check the original client. There is no current request here.")
        return
    policy.require("agent_reviews")
    pane.reviewing = True
    pane.cancel_watch()
    try:
        answer = Review(pane, shown).show()
        if not answer:
            pane.owner.info("No decision sent.")
        elif pane.request() is shown:
            pane.inbox.choose(shown, answer)
            pane.owner.info("Checking the active request…")
        else:
            pane.owner.info("The request changed. No decision sent.")
    except ValueError, PermissionError:
        pane.owner.info("Cannot answer this request. Check the original client.")
    finally:
        pane.reviewing = False
        pane.sync()
        pane.watch(immediate=True, force=True)
