"""Touch UI for saved conversations on the two local app servers."""

from __future__ import annotations

import threading

from gi.repository import GLib, Gtk, Pango

from . import bridge, chats, desktop, paths
from .ui_parts import add, button, column, dialog, editor, label, pad, put, read, row, style_button


def single(text="", style="meta", *, end=False):
    line = label(text, style)
    line.set_ellipsize(Pango.EllipsizeMode.END if end else Pango.EllipsizeMode.MIDDLE)
    line.set_max_width_chars(34)
    return line


def icon_button(symbol, title, callback):
    control = button("", callback, symbol, "icon-only")
    control.get_accessible().set_description(title)
    control.get_accessible().set_name(title)
    return control


class ChatView(Gtk.Box):
    def __init__(self, owner):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12 if owner.compact else 18)
        self.owner = owner
        self.product = "QCodex"
        self.archived = False
        self.search = ""
        self.entries = []
        self.cursor = None
        self.view = None
        self.drafts = {}
        self.waiting = None
        self.sending = False
        self.reviewing = False
        self.loading = False
        self._switching = False
        self._watch = None
        self._poll = None
        self.sync_attempts = 0
        self._build_list()
        self._build_conversation()
        self._select_switches()

    def _build_list(self):
        panel = add(self, column())
        panel.set_name("library")
        panel.set_size_request(340 if self.owner.compact else 432, -1)
        self.side = add(panel, pad(column(10), 15 if self.owner.compact else 19), True)
        servers = add(self.side, row(4))
        servers.set_name("servers")
        servers.set_homogeneous(True)
        self.choices = {}
        for product in bridge.PROVIDERS:
            control = button(product, lambda p=product: self.switch(p), toggle=True)
            self.choices[product] = add(servers, control, True)
        search = add(self.side, row(6))
        self.query = add(search, Gtk.SearchEntry(), True)
        self.query.set_width_chars(11)
        self.query.set_placeholder_text("Search titles")
        self.query.connect("activate", lambda *_: self.search_now())
        self.query.connect("search-changed", self._on_search)
        add(search, icon_button("system-search-symbolic", "Search saved chats", self.search_now))
        bar = add(self.side, row(4))
        self.filters = {}
        for archived, name in ((False, "Recent"), (True, "Archived")):
            b = button(name, lambda a=archived: self.filter(a), style="filter", toggle=True)
            self.filters[archived] = add(bar, b)
        add(bar, label(""), True)
        add(bar, icon_button("view-refresh-symbolic", "Refresh chat list", self.reload))
        self.scroll = add(self.side, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.rows = column(6)
        self.scroll.add(self.rows)
        self.more = add(self.side, button("More chats", lambda: self.reload(more=True), "go-down-symbolic"))
        self.more.set_no_show_all(True)

    def _build_conversation(self):
        panel = add(self, column(), True)
        panel.set_name("panel")
        sheet = add(
            panel, pad(column(8 if self.owner.compact else 10), 12 if self.owner.compact else 23), True
        )
        bar = add(sheet, row(6))
        tags = add(bar, column(4), True)
        self.title = add(tags, single("New chat", "title", end=True))
        self.context = add(tags, single())
        self.earlier = add(bar, button("Earlier", self.older, "go-up-symbolic", "plain"))
        self.earlier.set_no_show_all(True)
        self.reload_chat = add(
            bar, icon_button("view-refresh-symbolic", "Refresh this conversation", self.refresh)
        )
        self.speak = add(bar, button("Read aloud", self.read_aloud, "audio-volume-high-symbolic", "plain"))
        self.speak.get_accessible().set_description(
            "Speak selected text or the latest reply on this device"
        )
        add(sheet, Gtk.Separator())
        self.transcript_box, self.transcript, self.hint = editor("", False, "conversation")
        self.transcript.set_top_margin(4)
        self.transcript.set_bottom_margin(5)
        if self.owner.compact:
            self.transcript_box.get_child().set_min_content_height(56)
            self.hint.set_max_width_chars(46)
        add(sheet, self.transcript_box, True)
        buf = self.transcript.get_buffer()
        buf.create_tag("speaker", weight=Pango.Weight.BOLD, foreground="#19684d", scale=0.87)
        buf.create_tag("you", weight=Pango.Weight.BOLD, foreground="#665426", scale=0.87)
        buf.create_tag("when", foreground="#658073", scale=0.78)
        buf.connect("notify::has-selection", lambda *_: self.sync())
        self.notice = add(sheet, single(style="chat-status", end=True))
        self.compose, self.draft, self.placeholder = editor("Dictate or type a message…")
        self.compose.set_size_request(-1, 80 if self.owner.compact else 117)
        self.draft.get_buffer().connect("changed", lambda *_: self.sync())
        add(sheet, self.compose)
        self.actions = add(sheet, row(8))
        self.mic = add(
            self.actions,
            button("Dictate", self.owner.toggle_mic, "audio-input-microphone-symbolic", "dictate"),
        )
        self.copy = add(
            self.actions,
            icon_button("edit-copy-symbolic", "Copy selection or latest reply", self.copy_reply),
        )
        self.level = add(self.actions, Gtk.ProgressBar(), True)
        self.level.set_no_show_all(True)
        self.time = add(self.actions, label("00:00", "meta"))
        self.time.set_no_show_all(True)
        self.space = add(self.actions, label(""), True)
        self.primary = add(
            self.actions, button("Review & send", self.review, "go-next-symbolic", "primary")
        )

    @property
    def key(self):
        return self.view.chat.key if self.view else (self.product, None)

    def _select_switches(self):
        self._switching = True
        for p, b in self.choices.items():
            b.set_active(self.product == p)
        for a, b in self.filters.items():
            b.set_active(self.archived == a)
        self._switching = False

    def _remember(self):
        text = read(self.draft)
        if text.strip():
            self.drafts[self.key] = text
        else:
            self.drafts.pop(self.key, None)

    def _open(self, view):
        self.cancel_watch()
        self.sync_attempts = 0
        self._remember()
        self.view = view
        self.waiting = None
        put(self.draft, self.drafts.get(self.key, ""), end=True)
        self._render()
        self._highlight()
        self.watch()

    def enter(self):
        self._render()
        self.owner.info("Select a chat or start a new one. Speak when you’re ready.")
        self.reload()
        self.watch()

    def leave(self):
        self._remember()
        self.cancel_watch()

    def switch(self, product):
        if self._switching or self.owner.busy:
            return
        if product == self.product:
            self._select_switches()
            return
        self._open(None)
        self.product = product
        self.archived = False
        self.search = ""
        self.query.set_text("")
        self.entries = []
        self.cursor = None
        put(self.draft, self.drafts.get(self.key, ""), end=True)
        self._select_switches()
        self._render()
        self.reload()

    def filter(self, archived):
        if self._switching or self.owner.busy:
            return
        if archived != self.archived:
            self._open(None)
            self.archived = archived
            self.entries = []
            self.cursor = None
            self._render()
            self.reload()
        self._select_switches()

    def search_now(self):
        if self.owner.busy:
            return
        self.search = self.query.get_text().strip()
        self.reload()

    def _on_search(self, entry):
        if not entry.get_text() and self.search and self.owner.mode == "Chats":
            self.search_now()

    def new(self):
        if self.owner.busy:
            return
        self._open(None)
        if self.archived or self.search:
            self.archived = False
            self.search = ""
            self.query.set_text("")
            self._select_switches()
            self.reload()
        self._render()
        self.owner.info(f"New {self.product} chat. It will be saved after you send.")
        self.draft.grab_focus()

    def _request(self, status, action, done):
        product = self.product

        def run(stop, _):
            with bridge.connect(product, stop, start=True) as session:
                return action(session)

        self.owner.run_job(status, run, done, remote=product, on_error=self._failed)

    def _failed(self, message):
        was_sending = self.sending
        self.sending = False
        if self.loading:
            self.loading = False
            self._rows("Couldn't load chats. Check sign-in and tap refresh.")
        if was_sending:
            if message == "Stopped.":
                message = "Stopped waiting. The server may still be working. Refresh before trying again."
            self.notice.set_text("Check this chat before retrying. Your draft is still here.")
            self.notice.get_accessible().set_description(self.notice.get_text())
        self.sync()
        self.owner.info(message)

    def reload(self, more=False):
        if self.owner.busy:
            return
        cursor = self.cursor if more else None
        if not more:
            self.entries = []
            self.cursor = None
            self._rows("Loading chats…")
        self.loading = True

        def loaded(page):
            self.loading = False
            ids = {c.id for c in self.entries}
            self.entries.extend(c for c in page.chats if c.id not in ids)
            self.cursor = page.cursor
            self._rows()
            self.owner.info("Choose a saved chat or start a new one.")
            if not more:
                self.scroll.get_vadjustment().set_value(0)

        self._request(
            f"Reading {self.product} chat list…",
            lambda s: chats.list_chats(s, archived=self.archived, search=self.search, cursor=cursor),
            loaded,
        )

    def _rows(self, empty=""):
        adj = self.scroll.get_vadjustment()
        offset = adj.get_value()
        for child in self.rows.get_children():
            child.destroy()
        self.more.set_visible(bool(self.cursor))
        if not self.entries:
            msg = empty or (
                "No matching titles."
                if self.search
                else "No archived chats."
                if self.archived
                else "No saved chats here yet. Tap New chat to begin."
            )
            add(self.rows, pad(label(msg, "list-hint", wrap=True), 9))
        for chat in self.entries:
            b = Gtk.Button()
            b.set_name("thread")
            b.set_focus_on_click(False)
            b.get_accessible().set_description(chat.title + "\n" + chats.short_path(chat.cwd))
            b.get_accessible().set_name(chat.title)
            content = column(4)
            b.add(content)
            add(content, single(chat.title, "thread-title", end=True))
            details = add(content, row(6))
            add(details, single(chat.project, "folder"), True)
            text = chat.status or chats.when(chat.updated)
            add(details, label(text, "activity" if chat.state == "active" else "folder"))
            b.connect("clicked", lambda _, c=chat: self.select(c))
            b.thread_key = chat.key
            add(self.rows, b)
        self.rows.show_all()
        self._highlight()
        adj.set_value(offset)

    def _highlight(self):
        for b in self.rows.get_children():
            ctx = b.get_style_context()
            if getattr(b, "thread_key", None) == self.key:
                ctx.add_class("selected")
            else:
                ctx.remove_class("selected")

    def select(self, chat):
        if self.owner.busy or chat.product != self.product:
            return
        self.cancel_watch()

        def done(page):
            self._open(page)
            self.owner.info(page.blocked or "Read aloud plays the latest reply or selected text.")

        self._request("Reading the conversation…", lambda s: chats.history(s, chat), done)

    def refresh(self):
        if self.view and not self.owner.busy:
            self.select(self.view.chat)

    def older(self):
        old = self.view
        if not old or not old.cursor or self.owner.busy:
            return

        def loaded(page):
            self.view = old.prepend(page)
            self._render(end=False)
            self.owner.info("Earlier messages loaded.")

        self._request(
            "Reading earlier messages…", lambda s: chats.history(s, old.chat, cursor=old.cursor), loaded
        )

    def _render(self, *, end=True):
        chat = self.view.chat if self.view else None
        self.title.set_text(chat.title if chat else "Archived chats" if self.archived else "New chat")
        self.title.get_accessible().set_description(self.title.get_text())
        details = [self.product]
        if chat and chat.model:
            details.append(chat.model)
        if chat:
            details.append(chats.short_path(chat.cwd))
        elif not self.archived:
            details.append("Codi Voice workspace")
        self.context.set_text("  ·  ".join(details))
        self.context.get_accessible().set_description(self.context.get_text())
        self.earlier.set_visible(bool(self.view and self.view.cursor))
        self.reload_chat.set_visible(bool(chat))
        self.hint.set_text(
            "No messages to show yet."
            if chat
            else "Choose an archived chat to read it."
            if self.archived
            else "Choose a saved conversation, or dictate a message below to start a new one."
        )
        buf = self.transcript.get_buffer()
        buf.set_text("")
        if self.view:
            for m in self.view.messages:
                if buf.get_char_count():
                    buf.insert(buf.get_end_iter(), "\n\n")
                who = m.author + ("  ·  Update" if m.commentary else "")
                buf.insert_with_tags_by_name(
                    buf.get_end_iter(), who, "you" if m.author == "You" else "speaker"
                )
                buf.insert_with_tags_by_name(buf.get_end_iter(), "   " + chats.when(m.timestamp), "when")
                buf.insert(buf.get_end_iter(), "\n" + m.text)
        buf.place_cursor(buf.get_end_iter() if end else buf.get_start_iter())
        self.transcript.scroll_to_mark(buf.get_insert(), 0, True, 0, 1 if end else 0)
        self.hint.set_visible(not buf.get_char_count())
        self.placeholder.set_text(
            "Dictate or type a follow-up…" if chat else "Dictate or type a first message…"
        )
        self.primary.set_label("Review update" if self.view and self.view.active else "Review & send")
        if self.view and self.view.blocked:
            status = self.view.blocked
        elif self.waiting or (self.view and self.view.active):
            status = "Working. A reviewed update can guide the running task."
        elif self.view and self.view.last_state in ("interrupted", "failed"):
            status = f"Last turn {self.view.last_state}. Check {self.product} for details."
        elif self.archived:
            status = "Archived chats are view-only."
        else:
            status = "Audio is saved here. Only reviewed text is sent."
        self.notice.set_text(status)
        self.notice.get_accessible().set_description(status)
        self.sync()

    def sync(self):
        if not hasattr(self, "primary"):
            return
        owner = self.owner
        if owner.mode != "Chats":
            return
        ready = not owner.busy
        owner.badge.set_text(self.product + " chats")
        owner.chat_new.set_sensitive(ready)
        self.side.set_sensitive(ready)
        self.draft.set_editable(ready)
        blocked = self.archived or (self.view and (self.view.chat.child or self.view.chat.direct is False))
        self.compose.set_visible(not blocked)
        self.mic.set_visible(not blocked)
        self.primary.set_visible(not blocked)
        self.mic.set_sensitive(ready or owner.recording)
        self.time.set_visible(owner.recording)
        self.level.set_visible(owner.recording)
        self.space.set_visible(not owner.recording)
        if owner.recording and self.mic.get_name() != "listening":
            self.mic.set_name("listening")
            style_button(self.mic, "Finish", "media-playback-stop-symbolic")
            self.meter("00:00", 0.0)
        elif not owner.recording and self.mic.get_name() == "listening":
            self.mic.set_name("dictate")
            style_button(self.mic, "Dictate", "audio-input-microphone-symbolic")
        self.reload_chat.set_sensitive(ready)
        self.earlier.set_sensitive(ready)
        selected = self.transcript.get_buffer().get_has_selection()
        can_speak = selected or bool(self.view and self.view.answer)
        self.speak.set_sensitive(ready and can_speak)
        self.copy.set_sensitive(ready and can_speak)
        self.primary.set_sensitive(
            ready
            and not blocked
            and bool(read(self.draft).strip())
            and not self.sending
            and not (self.view and self.view.blocked)
            and not (self.waiting and not self.view.active)
        )

    def meter(self, t, value):
        self.time.set_text(t)
        self.level.set_fraction(value)

    def received(self, text):
        put(self.draft, (read(self.draft).strip() + " " + text).strip(), end=True)
        self.owner.info("Transcript ready. Edit it before sending.")

    def selection_or_reply(self):
        buf = self.transcript.get_buffer()
        selection = buf.get_selection_bounds()
        if selection:
            return buf.get_text(*selection, False)
        return self.view.answer if self.view else ""

    def copy_reply(self):
        text = self.selection_or_reply()
        if text:
            desktop.copy(text)
            self.owner.info("Copied to the system clipboard.")

    def read_aloud(self):
        self._speak(self.selection_or_reply())

    def _speak(self, text):
        if text:
            self.owner.run_job(
                "Reading on this device. Microphone off.",
                lambda stop, _: self.owner.speaker.speak(text, stop),
                lambda _: self.owner.info("Finished reading."),
            )

    def review(self):
        if self.owner.busy or self.reviewing or not self.primary.get_sensitive():
            return
        shown = self.view
        text = read(self.draft).strip()
        product = self.product
        running = shown and shown.active
        title = shown.chat.title if shown else "New saved chat"
        project = shown.chat.cwd if shown else str(paths.WORK)
        self.reviewing = True
        dlg, body, submit = dialog(
            self.owner,
            "Review message",
            "Update task" if running else "Send message",
            width=875 if not self.owner.compact else 770,
            height=600 if not self.owner.compact else 510,
        )
        try:
            target = add(body, single(f"{product}   ·   {title}", "title", end=True))
            target.get_accessible().set_description(title)
            path = add(body, single(chats.short_path(project)))
            path.get_accessible().set_description(project)
            action = (
                "This adds guidance to the running task. "
                if running
                else "This continues the saved project. "
                if shown
                else "This starts a saved chat with a read-only file sandbox. "
            )
            note = add(
                body,
                label(
                    action + f"{product} may use project tools and account credits. "
                    "Audio and screen images stay here. Handle approvals in the original client.",
                    "notice",
                    wrap=True,
                ),
            )
            note.set_max_width_chars(64)
            box, preview, _ = editor()
            add(body, box, True)
            put(preview, text)
            preview.get_buffer().connect(
                "changed", lambda *_: submit.set_sensitive(bool(read(preview).strip()))
            )
            dlg.show_all()
            confirmed = dlg.run() == Gtk.ResponseType.OK
            revised = read(preview).strip()
        finally:
            dlg.destroy()
            self.reviewing = False
        if not confirmed or not revised or self.view is not shown or self.product != product:
            return
        put(self.draft, revised, end=True)
        self.cancel_watch()
        self.sending = True
        self._request(
            "Sending to the selected conversation…",
            lambda s: chats.submit(s, shown, revised),
            lambda receipt: self._sent(receipt, revised),
        )

    def _sent(self, receipt, text):
        self.sending = False
        self.drafts.pop(self.key, None)
        put(self.draft, "")
        previous = self.view.messages if self.view else ()
        cursor = self.view.cursor if self.view else None
        note = chats.Message(receipt.turn, receipt.client_id, "You", text, None)
        self.view = chats.History(receipt.chat, previous + (note,), cursor, receipt.turn, "inProgress")
        self.waiting = receipt
        self.sync_attempts = 0
        self.entries = [receipt.chat] + [c for c in self.entries if c.id != receipt.chat.id]
        self._rows()
        self._render()
        self.owner.info("Sent. You can leave Chats while the server works.")
        self.watch(immediate=True)

    def cancel_watch(self):
        if self._watch:
            GLib.source_remove(self._watch)
            self._watch = None
        if self._poll:
            self._poll.set()
            self._poll = None

    def watch(self, immediate=False):
        """Refresh only the selected running chat while this view is visible."""
        self.cancel_watch()
        if (
            not self.view
            or not (self.view.active or self.waiting)
            or self.owner.mode != "Chats"
            or self.owner.closing
            or self.view.chat.archived
        ):
            return
        self._watch = GLib.timeout_add(350 if immediate else 2600, self._tick)

    def _tick(self):
        self._watch = None
        if (
            self.owner.busy
            or not self.owner.is_active()
            or self.reviewing
            or self.transcript.get_buffer().get_has_selection()
        ):
            self.watch()
            return False
        shown = self.view
        token = self._poll = threading.Event()

        def update():
            try:
                with bridge.connect(shown.chat.product, token) as session:
                    result = chats.history(session, shown.chat)
            except Exception:
                result = None
            GLib.idle_add(self._update, token, shown, result)

        threading.Thread(target=update, daemon=True, name="chat-status").start()
        return False

    def _update(self, token, shown, result):
        if token is not self._poll or token.is_set() or self.owner.closing:
            return False
        self._poll = None
        if (
            self.owner.busy
            or self.reviewing
            or self.view is not shown
            or not self.owner.is_active()
            or self.transcript.get_buffer().get_has_selection()
        ):
            self.watch()
            return False
        if result is None:
            self.owner.info("Could not refresh. Reopen this chat to check the reply.")
            return False
        if (self.waiting and self.waiting.turn != result.last_id) or (result.chat.state == "active") != (
            result.last_state == "inProgress"
        ):
            self.sync_attempts += 1
            if self.sync_attempts < 6:
                self.watch()
            else:
                self.owner.info("The server hasn’t synced this turn. Tap refresh to check it.")
            return False
        self.sync_attempts = 0
        result = shown.refreshed(result)
        if result != shown:
            self.view = result
            was_waiting = self.waiting and self.waiting.turn == result.last_id
            if not result.active:
                self.waiting = None
            scroll = self.transcript.get_vadjustment()
            pos = scroll.get_value()
            near_end = scroll.get_upper() - scroll.get_page_size() - pos < 32
            self._render(end=near_end)
            if not near_end:
                GLib.idle_add(scroll.set_value, pos)
            if not result.active:
                self.entries = [result.chat if c.id == result.chat.id else c for c in self.entries]
                self._rows()
                self.owner.info("Reply ready." if result.last_state == "completed" else "Task stopped.")
                if (
                    was_waiting
                    and self.owner.options.get("chat_say")
                    and self.owner.is_active()
                    and result.latest_reply
                ):
                    self._speak(result.latest_reply)
        self.watch()
        return False
