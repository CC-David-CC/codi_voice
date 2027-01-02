"""Exercise the native renderer on the disposable desktop and a synthetic provider."""

from __future__ import annotations

import os
import time
from functools import cache
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version("Vte", "2.91")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Vte

from codi_voice import paths, policy, policy_view, research
from codi_voice.ui_parts import read, setup_styles
from codi_voice.window import VoiceWindow
from tests.access_ui import send_keys
from tests.desktop_check import pump, save_window
from tests.interaction_ui import drag
from tests.test_backup import populate


@cache
def application():
    app = Gtk.Application(
        application_id="io.github.ccdavidcc.TerminalTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    app.register(None)
    setup_styles()
    return app


def exercise(product, home, requests):
    assert os.environ.get("CODI_QA") == "1" and str(paths.HOME) == "/home/tester"
    assert os.environ["DISPLAY"] not in (":0", ":0.0")
    binary = home / "packages/app-server-daemon/current/bin/codex"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.symlink_to("/opt/app-server-under-test")
    (paths.HOME / "Projects").mkdir(exist_ok=True)
    output = Path("/opt/results")
    w = VoiceWindow(application())
    p = w.chat
    p.product = product
    p._select_switches()
    w.choose("Chats")
    pump(0.5)
    book = p.terminals

    def wait(done, seconds=10):
        cutoff = time.monotonic() + seconds
        while time.monotonic() < cutoff:
            pump(0.09)
            if done():
                return
        save_window(w, output / (product + "-fail.png"))
        raise AssertionError((w.status.get_text(), term_text()[-220:]))

    def term_text():
        return book.current.term.get_text_format(Vte.Format.TEXT) if book.current else ""

    def response():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Review terminal text":
                dlg.response(Gtk.ResponseType.OK)
                return False
        return True

    try:
        wait(lambda: not w.busy)
        assert not p.view
        book.launch.clicked()
        wait(lambda: bool(book.current), 20)
        seen = set()

        def attached():
            text = term_text().lower()
            for title in ("trust this folder", "no longer available"):
                if title in text and title not in seen:
                    seen.add(title)
                    book.keypress(b"\r")
                    return False
            return bool(book.current and book.current.link.binding.attached and p.view)

        wait(attached, 30)
        pump(1.1)
        print(
            "Verified embedded",
            product,
            "attached",
            book.current.term.get_column_count(),
            "columns",
            book.current.term.get_row_count(),
            "rows",
        )
        assert w.get_size().height < Gdk.get_default_root_window().get_height()
        assert book.current.term.get_row_count() >= 12
        assert book.expanded == w.compact and p.keyboard.get_mapped()
        term = book.current.term
        w.get_window().focus(Gdk.CURRENT_TIME)
        term.grab_focus()
        pump(0.15)
        assert term.has_focus() and not p.draft.get_mapped()
        send_keys("ctrl+shift+F6")
        pump(0.15)
        assert p.switcher.has_focus(), w.get_focus()
        w.appearance.zoom(2)
        pump(0.24)
        assert term.get_font_scale() == 1.5 and term.get_row_count() >= 7
        assert w.get_size().height < Gdk.get_default_root_window().get_height()
        w.appearance.zoom(0)
        term.grab_focus()
        pump(0.25)
        assert term.has_focus()
        print("Verified terminal focus escape and text zoom", product)
        key = p.view.chat.key
        text = "Check this synthetic session."
        before = len(requests)
        w.received(text)
        pump(0.38)
        assert p.primary.get_label() == "Insert text" and p.primary.get_sensitive()
        GLib.timeout_add(165, response)
        p.primary.clicked()
        pump(0.47)
        assert not read(p.draft)
        save_window(w, output / (product + "-draft.png"))
        assert "synthetic" in term_text() and len(requests) == before, (term_text()[-200:], len(requests))
        assert w.get_size().height < Gdk.get_default_root_window().get_height()
        book.keypress(b"\r")
        wait(lambda: "local fixture" in term_text(), 60)
        wait(lambda: p.view and p.view.latest_reply and p.view.chat.title != "Untitled chat", 12)
        assert p.view.chat.key == key
        pump(0.45)
        save_window(w, output / (product + "-terminal.png"))
        if not book.expanded:
            p.expand.clicked()
        pump(0.4)
        assert not p.sidebar.get_visible()
        save_window(w, output / (product + "-large.png"))
        term = book.current.term
        adjustment = term.get_vadjustment()
        previous = adjustment.get_value()
        drag(term, pump, (0.41, 0.2), (0.43, 0.83))
        assert not term.get_has_selection()
        if previous > 0:
            assert adjustment.get_value() < previous
        book.current.swipe.cancel()
        adjustment.set_value(adjustment.get_upper())
        p.expand.clicked()
        pump(0.2)
        p.switcher.clicked()
        wait(lambda: not w.busy and "local fixture" in read(p.transcript))
        assert p.view.chat.key == key and p.sidebar.get_visible()
        save_window(w, output / (product + "-transcript.png"))
        p.switcher.clicked()
        pump(0.5)
        assert book.current and book.current.key == key and "local fixture" in term_text()
        print(
            "Verified embedded",
            product,
            "review, insert without submit, send, reply, expand and switch within one thread",
        )
        # Select real saved evidence while attached. Only a second review may
        # paste it. Neither review sends a turn, including in the expanded view.
        main, original = populate(w.meetings.store)
        hit = next(
            x for x in research.search(w.meetings.store, "cameras").hits if x.project == main and not x.mark
        )
        before = len(requests)
        assert "cameras" not in term_text()

        def allow_quote():
            for d in Gtk.Window.list_toplevels():
                if isinstance(d, Gtk.Dialog) and d.get_title() == "Review quotation":
                    d.response(Gtk.ResponseType.OK)
                    return False
            return True

        p.quotation.hold(hit)
        assert p.passage.get_sensitive()
        GLib.timeout_add(230, allow_quote)
        p.passage.clicked()
        pump(0.23)
        assert p.compose.get_mapped() and "cameras" in read(p.draft)
        assert "cameras" not in term_text() and len(requests) == before
        assert w.get_size().height < Gdk.get_default_root_window().get_height()
        save_window(w, output / (product + "-quote.png"))
        GLib.timeout_add(200, response)
        p.primary.clicked()
        pump(0.45)
        assert "cameras" in term_text() and "David" not in term_text() and not read(p.draft)
        assert len(requests) == before and w.meetings.store.read(main) == original
        print("Verified", product, "reviewed quotation stays local through terminal insertion")

        from tests import review_ui

        review_ui.run(w, output, wait, response)
        links = [session.link for session in book.active]
        assert links and any(link.listen.exists() and not link.closed for link in links)
        with (
            patch.object(policy, "_watch", None),
            patch.object(policy, "load", return_value=policy.current) as load,
        ):
            policy.observe(policy.current)
            watch = policy_view.Watch(w)
            load.return_value = policy.current.temporary()
            wait(
                lambda: (
                    watch.notice
                    and watch.notice.get_visible()
                    and all(link.closed and not link.listen.exists() for link in links)
                )
            )
            assert w.closing and not book.active and not w.get_visible() and not p.connections
            assert not policy.allowed("terminal")
            watch.notice.close()
            print("Verified", product, "policy change closed the terminal and its private sockets")
    finally:
        if not w.closing:
            w.close()
        pump(0.4)
