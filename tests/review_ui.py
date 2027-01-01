"""End-to-end approval controls in the VTE fixture. Never run against a personal server."""

from __future__ import annotations

import os
import socket
import threading
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import activity, bridge, paths, review_view
from codi_voice.ui_parts import put, read
from tests import review_loopback
from tests.desktop_check import pump, save_window


def review_message():
    def confirm():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Review message":
                dlg.response(Gtk.ResponseType.OK)
                return False
        return True

    GLib.timeout_add(180, confirm)


def inspect(pane, output, *, accept):
    errors = []
    cls = review_view.Review
    states = []

    def intercept(*args):
        review = cls(*args)

        def next_step():
            try:
                if not states:
                    review.dlg.get_window().focus(Gdk.CURRENT_TIME)
                    assert review.dlg.get_default_widget().get_label() == "Later"
                    assert not review.accept.get_sensitive() and not review.checked.get_active()
                    assert review.dlg.get_size().width <= Gdk.get_default_root_window().get_width()
                    assert review.dlg.get_size().height < Gdk.get_default_root_window().get_height()
                    save_window(review.dlg, output / (pane.product + "-review.png"))
                    review.scroll.set_value(review.scroll.get_upper())
                    states.append("review")
                    return True
                if accept:
                    assert review.checked.get_sensitive()
                    review.checked.clicked()
                    assert review.accept.get_sensitive(), (review.dlg.is_active(), review.status.get_text())
                    review.accept.clicked()
                else:
                    review.dlg.response(Gtk.ResponseType.CANCEL)
            except Exception as exc:
                errors.append(exc)
                review.dlg.response(Gtk.ResponseType.CANCEL)
            return False

        GLib.timeout_add(320, next_step)
        return review

    with patch.object(review_view, "Review", side_effect=intercept):
        pane.answer.clicked()
    if errors:
        raise errors[0]
    assert states


def run(w, output, wait, send_key):
    assert os.getenv("CODI_QA") == "1" and str(paths.HOME) == "/home/tester"
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    p = w.chat
    book = p.terminals
    product = p.product
    file = paths.HOME / "Projects" / "checked.txt"
    assert not file.exists()
    chat = review_loopback.seed_thread(product, p.machine.scope)
    p.select(chat)
    wait(lambda: not w.busy and p.view and p.key == chat.key, 15)
    if book.enabled:
        p.switcher.clicked()
        wait(lambda: not w.busy and not book.enabled)
    w.received(review_loopback.PATCH)
    pump(0.25)
    assert p.primary.get_sensitive()
    review_message()
    p.primary.clicked()
    wait(lambda: p.answer.get_visible() and p.answer.get_sensitive() and p.request(), 30)
    assert not file.exists() and not p.mic.get_visible()
    assert p.request().supported and "checked.txt" in p.request().details
    inspect(p, output, accept=False)
    pump(0.65)
    assert p.request() and not file.exists()
    inspect(p, output, accept=True)
    wait(lambda: not p.request() and file.exists() and not p.inbox.channels, 25)
    assert file.read_text() == "ok\n"
    file.unlink()
    wait(lambda: p.view and not p.view.active and not w.busy, 15)
    print("Verified", product, "review later, no default approval, confirmed patch and receipt")
    p.switcher.clicked()
    pump(0.32)
    book.launch.clicked()
    wait(lambda: bool(book.current and book.current.link.binding.attached), 18)
    pump(1.25)
    w.received(review_loopback.PROMPT)
    GLib.timeout_add(175, send_key)
    p.primary.clicked()
    pump(0.38)
    assert not read(p.draft)
    book.keypress(b"\r")
    wait(lambda: p.native_prompt(), 32)
    assert not p.request() and not p.mic.get_visible()
    put(p.draft, "a draft that must stay here")
    book.insert()
    assert read(p.draft) == "a draft that must stay here"
    p.switcher.clicked()
    wait(lambda: not w.busy and p.answer.get_visible() and p.answer.get_sensitive())
    assert p.answer.get_label() == "Review in terminal"
    p.answer.clicked()
    pump(0.5)
    assert book.enabled and book.current.key == chat.key and p.native_prompt()
    with bridge.connect(product, threading.Event()) as remote:
        subject = activity.head(remote, chat)
        assert "waitingOnApproval" in subject.chat.flags
        activity.interrupt(remote, subject)
    wait(lambda: not p.native_prompt(), 12)
    assert not (paths.HOME / "Projects" / "codi-test-file.txt").exists()
    print("Verified", product, "native prompt handoff, protected draft and externally dismissed prompt")
