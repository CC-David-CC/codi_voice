"""Review local excerpts in both directions with an inert chat and a disposable account."""

import time
from dataclasses import replace
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import bridge, chats, desktop, policy, presence, quotation, research, research_view, servers
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow
from codi_voice.workspace import Scope
from tests.access_ui import children, fits
from tests.test_backup import populate


def check(app, output, pump, activate, save):
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    state = w.meetings
    key, doc = populate(state.store)
    assert state.load(key)
    pane = w.chat
    pane.terminals.enabled = False
    errors = []
    visited = []

    def until(done):
        end = time.monotonic() + 4
        while not done() and time.monotonic() < end:
            pump(0.05)
        assert done(), "Expected a refreshed search result."

    def schedule(title, fn):
        def drive():
            for d in Gtk.Window.list_toplevels():
                if isinstance(d, Gtk.Dialog) and d.get_title() == title and d.get_visible():
                    try:
                        fits(d)
                        visited.append(title)
                        fn(d)
                    except Exception as exc:
                        errors.append(exc)
                        d.response(Gtk.ResponseType.CANCEL)
                    return False
            return True

        GLib.timeout_add(250, drive)

    def search(d, forward=False):
        entry = next(x for x in children(d) if isinstance(x, Gtk.SearchEntry))
        listing = next(x for x in children(d) if isinstance(x, Gtk.ListBox))
        entry.set_text("cameras")
        until(lambda: any(not r.key.mark and "cameras" in r.key.quote for r in listing.get_children()))
        item = next(r for r in listing.get_children() if not r.key.mark)
        listing.select_row(item)
        assert item.key.speaker == "David"
        if forward:
            d.get_widget_for_response(102).clicked()
        else:
            assert not d.get_widget_for_response(102)
            d.response(Gtk.ResponseType.OK)

    def preview(d):
        labels = [x.get_text() for x in children(d) if isinstance(x, Gtk.Label)]
        assert any("QCodex on Lab (research-test)" in label for label in labels)
        assert "Astra" in labels and "/home/demo/Projects/Lab" in labels
        field = next(x for x in children(d) if isinstance(x, Gtk.TextView))
        assert read(field) == "I will bring the cameras on Friday."
        put(field, "")
        assert not d.get_widget_for_response(Gtk.ResponseType.OK).is_sensitive()
        put(field, "Bring the cameras on Friday.")
        pump(0.12)
        save(d, output / "Review-quotation.png")
        d.response(Gtk.ResponseType.OK)

    with (
        patch.object(bridge, "connect", side_effect=AssertionError("No live account")) as connect,
        patch.object(desktop, "copy", side_effect=AssertionError("No clipboard")) as clipboard,
        patch.object(pane.inbox, "submit", side_effect=AssertionError("No send")) as submit,
        patch.object(pane, "reload"),
        patch.object(pane, "watch"),
        patch.object(pane.terminals, "insert", side_effect=AssertionError("No terminal insert")) as paste,
    ):
        schedule("Find passage", lambda d: search(d, True))
        research_view.find(w, "cameras")
        if errors:
            raise errors[0]
        assert w.mode == "Chats" and pane.quotation.held
        assert not read(pane.draft) and pane.passage.get_visible()
        put(pane.draft, "Local only")
        machine = servers.Machine("Lab", "research-test", "/home/demo", Scope("/home/demo/Projects"))
        pane.machines.known[machine.key] = machine
        pane.machines.active = machine.key
        pane.set_machine()
        assert not read(pane.draft)
        chat = chats.Chat(
            "QCodex",
            "unit-thread",
            "Astra",
            "/home/demo/Projects/Lab",
            "Test model",
            "idle",
            host=machine.key,
        )
        pane._open(chats.History(chat, (), None, "turn-1", "completed"))
        before = "Prepare a checklist."
        put(pane.draft, before)
        assert pane.passage.get_label() == "Use quote…" and pane.passage.get_sensitive()
        schedule("Review quotation", preview)
        pane.passage.clicked()
        if errors:
            raise errors[0]
        final = read(pane.draft)
        assert final == before + "\n\n" + quotation.prepare("Bring the cameras on Friday.")
        assert not pane.quotation.held
        for forbidden in (doc["memo"], "David", "Studio rehearsal", "Who will bring"):
            assert forbidden not in final
        pump(0.2)
        fits(w)
        save(w, output / "Quotation-draft.png")
        pane.switch("Codex")
        assert not read(pane.draft)
        pane.terminals.enabled = True
        pane._render()
        schedule("Find passage", search)
        schedule("Review quotation", lambda d: d.response(Gtk.ResponseType.CANCEL))
        pane.passage.clicked()
        if errors:
            raise errors[0]
        assert not read(pane.draft)
        schedule("Find passage", search)
        schedule("Review quotation", lambda d: d.response(Gtk.ResponseType.OK))
        pane.passage.clicked()
        if errors:
            raise errors[0]
        assert "cameras" in read(pane.draft) and pane.compose.get_visible()
        pane.terminals.enabled = False
        pane.switch("QCodex")
        pane._open(chats.History(chat, (), None, "turn-1", "completed"))
        assert read(pane.draft) == final
        hit = next(h for h in research.search(state.store, "cameras").hits if not h.mark)

        def move(d):
            pane.view = replace(pane.view, last_id="turn-2")
            d.response(Gtk.ResponseType.OK)

        pane.quotation.hold(hit)
        schedule("Review quotation", move)
        pane.passage.clicked()
        assert read(pane.draft) == final

        def lock(d):
            presence.current.invalidate(False)
            w.session_away(False)
            d.response(Gtk.ResponseType.OK)

        pane.quotation.hold(hit)
        schedule("Review quotation", lock)
        pane.passage.clicked()
        assert read(pane.draft) == final
        pane.quotation.hold(hit)
        w.session_away(False)
        assert not pane.quotation.held
        pane.quotation.hold(hit)
        w.choose("Talk")
        assert not pane.quotation.held
        w.choose("Chats")
        with patch.object(
            policy, "current", replace(policy.current, allow=policy.current.allow - {"share_passage"})
        ):
            pane.sync()
            assert not pane.passage.get_visible()
            pane.quotation.hold(hit)
            assert not pane.quotation.held
        assert state.store.read(key) == doc and not errors, errors
        assert visited.count("Find passage") == 3 and visited.count("Review quotation") == 5
        clipboard.assert_not_called()
        connect.assert_not_called()
        submit.assert_not_called()
        paste.assert_not_called()
        w.close()
        pump()
    print(
        "Verified two-way quotation review, separate server drafts, terminal isolation, changed turn, lock and managed refusal."
    )
