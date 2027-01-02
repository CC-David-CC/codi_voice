"""Touch and voice access to work reported by the selected app server."""

from __future__ import annotations

import threading

from gi.repository import GLib, Gtk, Pango

from . import activity, audio, bridge, chats, policy, presence, work_query
from .ui_parts import add, button, column, confirm, dialog, editor, label, put, read, row


def line(text="", style="meta"):
    item = label(text, style)
    item.set_ellipsize(Pango.EllipsizeMode.END)
    item.set_max_width_chars(45)
    return item


def open_work(pane):
    if (
        pane.owner.busy
        or pane.reviewing
        or pane.machines.error
        or pane.owner.mode != "Chats"
        or not policy.allowed("agent_activity")
    ):
        return
    pane.reviewing = True
    pane.cancel_watch()
    view = Work(pane)
    try:
        action = view.show()
    finally:
        pane.reviewing = False
        pane.watch()
    if (
        not action
        or pane.owner.closing
        or pane.machine != view.machine
        or pane.product != view.product
        or pane.owner.mode != "Chats"
        or pane.owner.busy
    ):
        return
    kind, head, draft = action
    chat = head.chat
    if kind == "stop":

        def done(_):
            pane.owner.info("Interrupt requested. Check the job status. Saved changes remain.")
            pane.watch(immediate=True, force=True)

        def failed(message):
            if message == "Stopped.":
                message = "Stopped waiting. Check whether the job is still running before retrying."
            pane._failed(message)
            pane.watch(immediate=True, force=True)

        pane._request(
            "Checking the current turn…",
            lambda session: activity.interrupt(session, head),
            done,
            on_error=failed,
        )
        return

    def opened(page):
        if pane.archived or pane.search:
            pane.entries = list(view.board.entries)
            pane.cursor = None
            pane.search = ""
            pane.query.set_text("")
            pane._rows()
        pane.archived = False
        pane._select_switches()
        if draft or kind == "review":
            pane.terminals.enabled = False
        if not any(item.key == chat.key for item in pane.entries):
            pane.entries.insert(0, page.chat)
            pane._rows()
        pane._open(page)
        if draft:
            if page.blocked or page.chat.child or page.chat.direct is False:
                pane.owner.info(page.blocked or "This chat cannot accept direct input.")
                return
            existing = read(pane.draft)
            if existing.strip() and not confirm(
                pane.owner,
                "Append to your draft?",
                "This chat already has unsent text. Keep it and add the new instruction?",
                "Append",
            ):
                pane.owner.info("Kept your original draft.")
                return
            put(pane.draft, (existing.rstrip() + "\n" if existing.strip() else "") + draft, end=True)
            pane.owner.info("Draft ready. Review the destination and text before sending.")
        elif kind == "review":
            if pane.request() is view.to_review and view.to_review:
                pane.respond()
            else:
                pane.owner.info("That request closed or changed. Check the latest prompt.")
        elif page.chat.flags:
            if pane.request():
                pane.owner.info("Use Review request to check the exact action.")
            elif pane.native_prompt():
                if not pane.terminals.enabled:
                    pane.terminals.toggle()
                pane.owner.info("Use the original terminal prompt to review this request.")
            else:
                pane.owner.info("This job needs attention. Check the client that started it.")
        else:
            pane.owner.info("Opened the selected job.")

    def validated(session):
        matched = activity.belongs(session, chat)
        return chats.history(session, matched)

    pane._request("Checking the latest conversation…", validated, opened)


class Work:
    def __init__(self, pane):
        policy.require("agent_activity")
        self.pane = pane
        self.owner = pane.owner
        self.product = pane.product
        self.machine = pane.machine
        self.conn = pane.endpoint()
        self.busy = ""
        self.closed = self.syncing = False
        self.stop = None
        self.finish = None
        self.action = None
        self.to_review = None
        self.board = None
        self.chosen = pane.view.chat if pane.view and not pane.view.chat.archived else None
        self.report = None
        self.speech = ""
        self.request = self.pending = None
        self.buttons = {}
        self.filter = "all"
        self.build()

    def build(self):
        compact = self.owner.compact
        self.dlg, body, self.accept = dialog(
            self.owner, "Work", "Open chat", width=1080 if compact else 1200, height=560 if compact else 695
        )
        self.dlg.get_widget_for_response(Gtk.ResponseType.CANCEL).set_label("Close")
        if compact:
            self.dlg.get_style_context().add_class("compact")
            body.set_spacing(9)
            body.set_border_width(14)
        head = add(body, row(8))
        self.caption = add(
            head,
            line(self.product + " on " + self.machine.name + "   ·   " + self.machine.scope.label, "title"),
            True,
        )
        self.following = add(head, button("Following", self.manage, style="scope"))
        self.refresh = add(head, button("Refresh", self.reload, "view-refresh-symbolic", "plain"))
        query = add(body, row(6))
        self.entry = add(query, Gtk.Entry(), True)
        self.entry.set_name("transcript-find")
        self.entry.set_max_length(3000)
        self.entry.set_placeholder_text("What is Astra working on?  ·  Which projects need my input?")
        self.entry.get_accessible().set_name("Question about work or a worker’s name")
        self.entry.connect("activate", lambda *_: self.ask())
        self.entry.connect("changed", self.changed)
        self.mic = add(query, button("Speak", self.record, "audio-input-microphone-symbolic", "dictate"))
        self.ask_button = add(query, button("Ask", self.ask, "system-search-symbolic", "primary"))
        group = add(body, row(12), True)
        rail = add(group, column(5))
        rail.set_size_request(332 if compact else 365, -1)
        filters = add(rail, row(3))
        self.filters = {}
        for key, title in (("all", "All"), ("active", "Working"), ("waiting", "Waiting"), ("gpu", "GPU")):
            self.filters[key] = add(
                filters, button(title, lambda k=key: self.select(k), style="scope", toggle=True), True
            )
        self.filters["gpu"].get_accessible().set_description(
            "GPU worker labels in this account, without device telemetry"
        )
        self.scroll = add(rail, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.rows = column(5)
        self.scroll.add(self.rows)
        right = add(group, column(7), True)
        self.title = add(right, line("Choose a job", "title"))
        modes = add(right, row(4))
        self.modes = {}
        for key, title in (("status", "Status"), ("tests", "Failed tests"), ("changes", "Changes")):
            self.modes[key] = add(
                modes, button(title, lambda k=key: self.inspect(k), style="scope", toggle=True), True
            )
        overlay, self.text, _ = editor("", False, "work-report")
        self.text.get_accessible().set_name("Activity report")
        add(right, overlay, True)
        controls = add(right, row(5))
        self.speak = add(controls, button("Read", self.read_result, "audio-volume-high-symbolic", "plain"))
        self.follow = add(controls, button("Read when done", self.track, style="plain"))
        add(controls, label(""), True)
        self.interrupt = add(controls, button("Stop task", self.interrupt_task, style="risk"))
        self.status = add(body, line("Checks this account. Voice input is saved in Recordings."))
        self.status.set_max_width_chars(100)
        self.cancel = add(head, button("Stop", self.cancel_now, "process-stop-symbolic", "risk"))
        self.dlg.connect("notify::is-active", self.focus)
        self.dlg.connect("destroy", lambda *_: self.close())

    def info(self, text):
        self.status.set_text(text)
        self.status.get_accessible().set_description(text)

    def changed(self, *_):
        if self.busy or self.closed:
            return
        if self.filter == "choice":
            self.select("all")
        if self.request:
            if self.request.kind == "draft":
                self.report = None
                self.speech = ""
                put(self.text, "Your question changed. Tap Ask to check the new instruction.")
                self.info("Previous proposal cleared. Nothing sent.")
            self.request = None
            self.sync()

    def focus(self, *_):
        if self.busy in ("speaking", "listening") and not self.dlg.is_active():
            self.cancel_now()

    def cancel_now(self):
        if self.stop:
            self.stop.set()
            self.info("Stopping…")

    def close(self):
        self.closed = True
        if self.stop:
            self.stop.set()

    def show(self):
        self.dlg.show_all()
        self.sync()
        self.reload()
        try:
            if self.dlg.run() == Gtk.ResponseType.OK and self.accept.get_sensitive() and self.report:
                draft = self.request.draft if self.request and self.request.kind == "draft" else ""
                current = self.report.head
                if not draft and self.available_request:
                    self.to_review = self.available_request
                    self.action = ("review", current, "")
                else:
                    self.action = ("open", current, draft)
            return self.action
        finally:
            self.close()
            self.dlg.destroy()

    def sync(self):
        self.syncing = True
        idle = not self.busy
        for widget in (self.refresh, self.entry, self.ask_button, self.rows, *self.filters.values()):
            widget.set_sensitive(idle)
        self.ask_button.set_sensitive(idle and self.board is not None)
        self.cancel.set_visible(not idle)
        self.mic.set_visible(policy.allowed("microphone"))
        self.mic.set_sensitive(idle or self.busy == "listening")
        self.mic.set_label("Finish" if self.busy == "listening" else "Speak")
        self.speak.set_sensitive(idle and bool(self.speech))
        self.accept.set_sensitive(idle and bool(self.report))
        self.accept.set_label("Use draft" if self.request and self.request.kind == "draft" else "Open chat")
        for key, b in self.filters.items():
            b.set_active(key == self.filter or (key == "gpu" and self.filter in activity.GPU_FILTERS))
            b.set_sensitive(idle and self.board is not None)
        for key, b in self.modes.items():
            b.set_sensitive(idle and self.chosen is not None and self.board is not None)
            b.set_active(bool(self.report and self.report.kind == key))
        for key, b in self.buttons.items():
            b.set_active(bool(self.chosen and self.chosen.key == key))
        current = self.report.head if self.report else None
        self.available_request = self.pane.inbox.pending(current.chat, current.turn) if current else None
        if self.available_request and not (self.request and self.request.kind == "draft"):
            self.accept.set_label("Review request")
        self.interrupt.set_visible(policy.allowed("agent_interrupt"))
        self.interrupt.set_sensitive(bool(idle and current and current.can_stop))
        followed = bool(current and self.pane.follows.has(current))
        self.follow.set_sensitive(bool(idle and current and (current.running or followed)))
        self.follow.set_label("Unfollow" if followed else "Read when done")
        count = len(self.pane.follows.scoped())
        self.following.set_visible(count > 0)
        self.following.set_sensitive(idle)
        self.following.set_label(f"Following · {count}")
        self.syncing = False

    def run(self, kind, status, worker, done, *, local=False):
        if self.busy or self.closed:
            return
        token = self.stop = threading.Event()
        self.busy = kind
        self.sync()
        self.info(status)

        def complete(value, error):
            if self.closed or self.stop is not token:
                return False
            self.stop = None
            self.busy = ""
            self.sync()
            if token.is_set() or error:
                self.info("Stopped." if token.is_set() else error)
            else:
                done(value)
            return False

        def task():
            try:
                if local:
                    value = worker(token)
                else:
                    with bridge.connect(self.product, token, start=True, connection=self.conn) as session:
                        value = worker(session)
                GLib.idle_add(complete, value, "")
            except Exception as exc:
                error = (
                    str(exc)
                    if isinstance(exc, (RuntimeError, ValueError))
                    else "Check the device or server and retry."
                )
                GLib.idle_add(complete, None, error[:220] or "Stopped.")

        threading.Thread(target=task, name="work-panel", daemon=False).start()

    def reload(self, category=None, read_aloud=False):
        if self.busy:
            return
        explicit = category is not None
        if category is None:
            category = (
                self.filter if self.filter in self.filters or self.filter in activity.GPU_FILTERS else "all"
            )
        self.report = self.request = self.pending = self.board = None
        self.buttons.clear()
        self.speech = ""
        self.rows.foreach(self.rows.remove)
        put(self.text, "")
        self.title.set_text("Checking current jobs…")
        folder = self.machine.scope.selected or None

        def ready(board):
            self.board = board
            self.chosen = next((c for c in board.entries if self.chosen and c.key == self.chosen.key), None)
            self.select(category, read_aloud)
            if self.chosen and not explicit:
                self.inspect("status")

        self.run(
            "loading",
            "Checking recent and loaded chats…",
            lambda session: activity.board(session, folder=folder, selected=self.chosen),
            ready,
        )

    def select(self, category, read_aloud=False):
        if self.syncing or self.busy or not self.board:
            return
        if self.chosen not in self.board.select(category):
            self.chosen = None
        self.pending = self.request = self.report = None
        self.filter = category
        self.render(self.board.select(category))
        self.speech = self.board.describe(category)
        self.title.set_text(
            {
                "gpu": "GPU worker labels",
                "gpu_waiting": "GPU workers · waiting",
                "gpu_active": "GPU workers · working",
            }.get(category, "Account overview")
        )
        if category in activity.GPU_FILTERS:
            self.speech = (
                f"{self.product} on {self.machine.name}. {self.machine.scope.label}. " + self.speech
            )
        put(
            self.text,
            self.speech
            + (
                "\n\nMatches names and roles such as GPU worker or 4090 worker. Waiting requires the server to request input or approval."
                if category in activity.GPU_FILTERS
                else "\n\nChoose a job or ask about a worker by name. Try “Read me the last three failed tests” for a selected job."
            ),
        )
        self.sync()
        self.info(
            "Showing this account. Voice takes are saved in Recordings."
            if policy.allowed("microphone")
            else "Showing this account. Microphone disabled by policy."
        )
        if read_aloud:
            self.read_result()

    def render(self, items):
        self.buttons.clear()
        self.rows.foreach(self.rows.remove)
        if not items:
            add(self.rows, label("No matching jobs.", "meta", wrap=True))
        for chat in items:
            item = Gtk.ToggleButton()
            self.buttons[chat.key] = item
            item.set_name("chat-row")
            item.set_focus_on_click(False)
            box = column(4)
            add(box, line((chat.nickname + "  ·  " if chat.nickname else "") + chat.title, "chat-title"))
            add(
                box,
                line((chat.status or "Saved") + "   ·   " + chat.project),
            )
            item.add(box)
            item.get_accessible().set_name(activity.name(chat) + " " + chat.status)
            item.connect("clicked", lambda _, c=chat: self.choose(c))
            add(self.rows, item)
        self.rows.show_all()
        self.scroll.get_vadjustment().set_value(0)

    def choose(self, chat):
        if self.busy or self.syncing:
            return
        self.chosen = chat
        self.inspect(self.pending.kind if self.pending else "status", self.pending)

    def reveal(self, target):
        if not self.closed and self.chosen == target and target.key in self.buttons:
            widget = self.buttons[target.key]
            rect = widget.get_allocation()
            self.scroll.get_vadjustment().clamp_page(rect.y, rect.y + rect.height)
        return False

    def inspect(self, kind, request=None):
        if self.syncing or not self.chosen or self.busy:
            return
        target = self.chosen
        self.pending = None
        self.request = request
        GLib.idle_add(self.reveal, target)
        self.report = None
        self.speech = ""
        self.title.set_text(activity.name(target))
        self.title.get_accessible().set_description(activity.name(target))
        put(self.text, "")

        def done(report):
            self.report = report
            result = report.head
            state = result.chat.status or {
                "completed": "Completed",
                "interrupted": "Stopped",
                "failed": "Failed",
            }.get(result.state, "Saved")
            detail = self.pane.friendly(target.cwd) + "   ·   " + state + "\n\n" + report.detail
            notice = "Read from this server. Tap Refresh to check for newer work."
            if result.chat.flags:
                notice = "Use the original client to review approval or input requests."
                if self.pane.inbox.pending(result.chat, result.turn):
                    notice = "Review request opens the exact action in Chats. No decision has been sent."
            if request and request.kind == "draft":
                if result.chat.child or result.chat.direct is False:
                    self.request = None
                    notice = "This worker cannot take direct messages. Open its parent chat."
                else:
                    detail = "Proposed instruction\n\n" + request.draft + "\n\n" + detail
                    notice = "Use draft opens Chats for review. Nothing has been sent."
            elif request and request.kind == "follow":
                notice = (
                    "Tap Read when done to follow this turn."
                    if result.running
                    else "This turn is not running."
                )
            elif request and request.kind == "stop":
                notice = (
                    "Tap Stop task to review this interruption."
                    if result.can_stop
                    else "Check the original client for this task."
                )
            put(self.text, detail)
            self.speech = report.speech
            self.sync()
            self.info(notice)
            if request and request.read:
                self.read_result()

        self.run(
            "report",
            "Checking the selected job…",
            lambda session: activity.report(session, target, kind if kind in self.modes else "status"),
            done,
        )

    def ask(self):
        if self.busy or not self.board:
            return
        try:
            request = work_query.parse(self.entry.get_text())
            if request.kind in ("draft", "stop"):
                policy.require("agent_tasks")
            if request.kind == "stop":
                policy.require("agent_interrupt")
        except (ValueError, PermissionError) as exc:
            self.info(str(exc))
            return
        if request.kind in self.filters or request.kind in activity.GPU_FILTERS:
            self.reload(request.kind, request.read)
            return
        matches = work_query.resolve(request, self.board.entries, self.chosen)
        if len(matches) == 1:
            if self.filter == "choice" or matches[0].key not in self.buttons:
                self.select("all")
            self.chosen = matches[0]
            self.inspect(request.kind, request)
            return
        choose = bool(matches or work_query.refers_to_selection(request.target))
        self.title.set_text("Choose a job" if choose else "No matching name")
        self.filter = "choice"
        self.request = self.report = self.chosen = None
        self.speech = ""
        self.pending = request if choose else None
        self.render(matches or self.board.entries)
        put(
            self.text,
            "Pick the intended job from the list."
            if self.pending
            else "Try its project, title or worker name. Check the computer and account above.",
        )
        self.info(
            "Nothing sent. Check the destination before using a draft."
            if request.kind == "draft"
            else "Choose the intended job, or edit the question and tap Ask again."
            if choose
            else "Try the worker’s name by itself, or choose a job below."
        )
        self.sync()

    def read_result(self):
        if not self.speech or self.busy or not self.dlg.is_active():
            return
        text = self.speech
        self.run(
            "speaking",
            "Reading on this device. Microphone off.",
            lambda stop: self.owner.speaker.speak(text, stop),
            lambda _: self.info("Finished reading."),
            local=True,
        )

    def manage(self):
        if self.busy or self.closed or not policy.allowed("agent_activity"):
            return
        follows = self.pane.follows
        if not follows.scoped():
            self.sync()
            return
        dlg, body, retry = dialog(self.dlg, "Following", "Check again", width=800, height=440)
        dlg.get_widget_for_response(Gtk.ResponseType.CANCEL).set_label("Close")
        if self.owner.compact:
            dlg.get_style_context().add_class("compact")
        add(body, line(self.caption.get_text(), "title"))
        add(
            body,
            label(
                "Return to Chats to hear replies. Unfollow cancels the announcement and leaves the job running.",
                "meta",
                wrap=True,
            ),
        )
        area = add(body, Gtk.ScrolledWindow(), True)
        area.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        rows = column(6)
        area.add(rows)
        # A reconnect can change which chats are visible. Never use stale titles.
        known = {c.key: c for c in self.board.entries} if self.board else {}

        def remove(head, entry):
            if follows.has(head):
                follows.toggle(head)
            rows.remove(entry)
            self.sync()
            if not follows.scoped():
                dlg.response(Gtk.ResponseType.CANCEL)

        for index, head in enumerate(follows.scoped(), 1):
            entry = add(rows, row(8))
            detail = add(entry, column(4), True)
            match = known.get(head.chat.key)
            checked = match and match.cwd == head.chat.cwd
            name = activity.name(match) if checked else f"Job {index} · outside the verified list"
            add(detail, line(name, "chat-title"))
            state = "Retrying" if follows.key(head) in follows.failures else "Following"
            add(detail, line(state + f"  ·  Turn …{head.turn[-8:]}" if checked else state))
            off = add(entry, button("Unfollow", lambda h=head, e=entry: remove(h, e), style="plain"))
            off.get_accessible().set_description("Unfollow " + name)

        retry.set_sensitive(bool(follows.scoped()))
        dlg.show_all()
        try:
            if dlg.run() == Gtk.ResponseType.OK:
                follows.retry()
                self.info("Close Work to check followed jobs in Chats.")
        finally:
            dlg.destroy()
            self.sync()

    def track(self):
        if self.report and not self.busy:
            self.info(self.pane.follows.toggle(self.report.head))
            self.sync()

    def interrupt_task(self):
        if self.busy or not self.report or not self.report.head.can_stop:
            return
        head = self.report.head
        if confirm(
            self.dlg,
            "Stop this running turn?",
            f"{self.product} on {self.machine.name}\n{activity.name(head.chat)}\n{head.chat.cwd}\nTurn {head.turn}\n\nThis asks the server to stop the selected turn. Changes already made stay on disk.",
            "Interrupt turn",
            risk=True,
        ):
            self.action = ("stop", head, "")
            self.dlg.response(Gtk.ResponseType.CLOSE)

    def record(self):
        if self.busy == "listening":
            self.finish.set()
            self.mic.set_sensitive(False)
            return
        if self.busy or presence.away() or not self.dlg.is_active() or not policy.allowed("microphone"):
            return
        if self.owner.settings.warning:
            self.info(self.owner.settings.warning)
            return
        self.finish = finish = threading.Event()
        state = audio.Controls()
        state.guard = presence.Guard()
        opts = self.owner.options.copy()
        hint = (
            work_query.voice_hint(self.owner.words.prompt(), self.board)
            if policy.allowed("dictionary")
            else ""
        )

        def update(stop, msg):
            if not self.closed and self.stop is stop and not stop.is_set():
                self.info(msg)
            return False

        def capture(stop):
            devices = audio.inputs(False, opts["microphone"], stop=stop)
            location = audio.new_recording("Chats", opts["other_days"])
            policy.audit("capture_start", "Chats")
            try:
                tracks = audio.capture(
                    location,
                    devices,
                    finish,
                    stop,
                    lambda t, v: GLib.idle_add(
                        update, stop, t + "   ·   Listening. Audio saved in Recordings."
                    ),
                    controls=state,
                )
                policy.audit("capture_stop", "Chats")
            except Exception:
                policy.audit("capture_failed", "Chats")
                raise
            GLib.idle_add(update, stop, "Transcribing on this device…")
            return audio.recognize(
                tracks, stop, lambda _: None, cpu=opts["cpu"], quick=opts["quick"], prompt=hint
            )

        def reviewed(words):
            if state.guard.expired():
                self.info("The session changed. Check Recordings to hear the take.")
                return
            self.entry.set_text(self.owner.words.apply(words))
            self.info("Check the question, then tap Ask.")

        self.run(
            "listening", "Starting the mic. Tap Finish after the question.", capture, reviewed, local=True
        )
