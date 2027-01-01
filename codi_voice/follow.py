"""Explicit, one-turn speech requests, scoped to the foreground account."""

from __future__ import annotations

import threading
from collections import deque

from gi.repository import GLib

from . import activity, bridge, engine, policy, presence


class Follows:
    def __init__(self, pane):
        self.pane = pane
        self.pending = {}
        self.spoken = deque(maxlen=32)
        self.failures = {}
        self.timer = None
        self.worker = None
        self.closed = False

    @staticmethod
    def key(head):
        return (*head.chat.key, head.turn)

    def knows(self, chat, turn):
        key = (*chat.key, turn)
        return key in self.pending or key in self.spoken

    def has(self, head):
        return self.key(head) in self.pending

    def toggle(self, head):
        policy.require("agent_activity")
        key = self.key(head)
        if key in self.pending:
            self.pending.pop(key)
            self.failures.pop(key, None)
            return "Stopped following this turn. The job is unchanged."
        if not head.running:
            return "Refresh and select a running job."
        if len(self.pending) >= 10:
            return "Following ten jobs. Remove one before adding more."
        self.pending[key] = head
        self.schedule()
        return "I’ll read the result once while Chats is open on this computer, project and account."

    def close(self):
        self.closed = True
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.worker:
            self.worker.set()
        self.pending.clear()
        self.spoken.clear()

    def schedule(self):
        if self.pending and not self.closed and not self.timer and not self.worker:
            self.timer = GLib.timeout_add(3000, self.tick)

    def available(self, head):
        p = self.pane
        w = p.owner
        return bool(
            not self.closed
            and not presence.away()
            and not (w.closing or w.busy or p.reviewing or p.machines.error or p.archived)
            and w.mode == "Chats"
            and w.is_active()
            and p.product == head.chat.product
            and p.machine.key == head.chat.host
            and (not p.machine.scope.selected or head.chat.cwd == p.machine.scope.selected)
        )

    def tick(self):
        self.timer = None
        batch = [head for head in self.pending.values() if self.available(head)]
        if not batch:
            self.schedule()
            return False
        conn = self.pane.endpoint()
        token = self.worker = threading.Event()

        def fetch():
            results = []
            try:
                with bridge.connect(batch[0].chat.product, token, connection=conn) as session:
                    for head in batch:
                        engine.check(token)
                        try:
                            results.append((head, activity.completion(session, head), False))
                        except Exception:
                            results.append((head, None, True))
            except Exception:
                results = [(head, None, True) for head in batch]
            GLib.idle_add(self.apply, token, results)

        threading.Thread(target=fetch, daemon=True, name="follow-turn").start()
        return False

    def apply(self, token, results):
        if self.worker is not token or self.closed:
            return False
        self.worker = None
        for head, text, error in results:
            key = self.key(head)
            if self.pending.get(key) is not head or not self.available(head):
                continue
            if error:
                self.failures[key] = self.failures.get(key, 0) + 1
                if self.failures[key] >= 4:
                    self.pending.pop(key)
                    self.failures.pop(key, None)
                    self.pane.owner.info("Couldn’t verify a followed turn. Open Work to check the result.")
                continue
            self.failures.pop(key, None)
            if text:
                self.pending.pop(key)
                self.spoken.append(key)
                self.pane._speak(
                    f"{head.chat.product} on {self.pane.machine.name}. {head.chat.project}. {text}"
                )
                break
        self.schedule()
        return False
