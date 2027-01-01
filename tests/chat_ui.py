"""A screen-size and navigation check using fully synthetic chat content."""

import time
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import bridge, chats
from codi_voice.ui_parts import put, read


def check(w, output, pump, save_window):
    now = int(time.time())
    requests = []
    answers = []
    samples = [
        ("Aurora release checklist", "Aurora"),
        ("Check screen scaling", "Desktop"),
        ("Prepare the weekly update", "Planning"),
        ("Follow up on the import test", "Research"),
        ("Compare two approaches", "Desktop"),
        ("Set up a new project", "Samples"),
    ]

    @contextmanager
    def connect(product, *_args, **_kwargs):
        yield product

    def listing(product, archived=False, search="", cursor=None):
        threads = tuple(
            chats.Chat(
                product,
                str(n),
                title,
                "/projects/" + cwd,
                "Test model",
                "active" if n == 1 else "idle",
                now - 600 * n,
                archived,
            )
            for n, (title, cwd) in enumerate(samples)
            if search.casefold() in title.casefold()
        )
        return chats.ChatList(threads, None)

    def history(product, chat, **_kwargs):
        assert product == chat.product
        msgs = [
            chats.Message(
                "1", "one", "You", "What do we still need to check before the Aurora release?", now - 300
            ),
            chats.Message(
                "1",
                "two",
                product,
                "The desktop layout passed. The remaining checks are microphone input and speaker labels in the exported meeting notes.",
                now - 289,
            ),
        ]
        if requests:
            msgs.extend(
                [
                    chats.Message("2", "three", "You", requests[-1], now),
                    chats.Message("2", "four", product, "Follow-up received.", now),
                ]
            )
        return chats.History(chat, tuple(msgs), None, msgs[-1].turn_id, "completed")

    def send(product, shown, text):
        assert shown.chat.product == product and product == "QCodex"
        requests.append(text)
        return chats.Receipt(shown.chat, "2", False, "draft")

    def wait():
        for _ in range(50):
            pump(0.055)
            if not w.busy:
                break
        assert not w.busy
        pump(0.11)

    def answer(response):
        def fn():
            for dialog in Gtk.Window.list_toplevels():
                if isinstance(dialog, Gtk.Dialog):
                    if response == Gtk.ResponseType.OK:
                        save_window(dialog, output / "Review-chat.png")
                    dialog.response(response)
                    return False
            return True

        GLib.timeout_add(170, fn)

    with (
        patch.object(bridge, "connect", connect),
        patch.object(chats, "list_chats", listing),
        patch.object(chats, "history", history),
        patch.object(chats, "submit", send),
        patch.object(w.speaker, "speak", lambda value, _stop: answers.append(value)),
    ):
        w.choose("Chats")
        wait()
        pane = w.chat
        assert pane.product == "QCodex" and len(pane.entries) == 6 and not pane.view
        assert not pane.speak.get_has_tooltip()
        assert "Speak selected text" in pane.speak.get_accessible().get_description()
        # Simulate the pointer left behind after a touchscreen tap.
        box = pane.speak.get_allocation()
        x, y = pane.speak.translate_coordinates(w, box.width // 2, box.height // 2)
        _, ox, oy = w.get_window().get_origin()
        pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        pointer.warp(Gdk.Screen.get_default(), ox + x, oy + y)
        pump(0.95)
        assert not any(
            d.get_visible() and d.get_type_hint() == Gdk.WindowTypeHint.TOOLTIP
            for d in Gtk.Window.list_toplevels()
        )
        pointer.warp(Gdk.Screen.get_default(), 4, 4)
        print("Touch pointer parked over Read aloud without a tooltip")
        pane.select(pane.entries[0])
        wait()
        assert pane.view and not read(pane.draft)
        pane.read_aloud()
        wait()
        assert answers == [pane.view.answer]
        w.received("Can we verify the microphone next?")
        pump()
        assert not requests and pane.primary.get_sensitive()
        save_window(w, output / "Chats.png")
        a = w.get_window()
        root = Gdk.get_default_root_window()
        print("Chat fit", a.get_origin().y, a.get_height(), root.get_height())
        assert a.get_width() <= root.get_width() and a.get_origin().y + a.get_height() <= root.get_height()
        print(
            "Chats",
            a.get_width(),
            a.get_height(),
            "mic",
            pane.mic.get_allocated_width(),
            pane.mic.get_allocated_height(),
        )
        answer(Gtk.ResponseType.CANCEL)
        pane.review()
        assert not requests and read(pane.draft)
        pane.switch("Codex")
        wait()
        assert not pane.view and not read(pane.draft)
        pane.select(pane.entries[0])
        wait()
        assert not read(pane.draft)
        pane.filter(True)
        wait()
        pane.select(pane.entries[0])
        wait()
        assert not pane.primary.get_visible() and not pane.mic.get_visible()
        pane.switch("QCodex")
        wait()
        pane.select(pane.entries[0])
        wait()
        assert read(pane.draft) == "Can we verify the microphone next?"
        answer(Gtk.ResponseType.OK)
        pane.review()
        wait()
        for _ in range(35):
            if not pane.waiting:
                break
            pump(0.08)
        assert requests == ["Can we verify the microphone next?"]
        assert pane.view.answer == "Follow-up received." and not read(pane.draft)
        put(pane.draft, "Follow up")
        pane.new()
        wait()
        assert not pane.view and not read(pane.draft)
        pane.query.set_text("Aurora")
        pane.search_now()
        wait()
        assert len(pane.entries) == 1
        assert not replace(pane.entries[0], archived=True).status == ""
        w.choose("Dictate")
        wait()
        assert w.external.get_visible() and not w.chat_new.get_visible()
        print("Chat list, speech, provider switch, review, archive and reply passed")
