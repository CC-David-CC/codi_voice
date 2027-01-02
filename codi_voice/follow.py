"""In-memory one-turn speech requests scoped to the foreground account."""

from __future__ import annotations

import threading
import time
from collections import deque

from . import activity, bridge, engine, policy, presence

POLL_SECONDS = 3
MAX_BACKOFF = 60


class Follows:
    def __init__(self, pane):
        self.pane = pane
        self.pending = {}
        self.spoken = deque(maxlen=32)
        self.failures = {}
        self.retry_at = {}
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

    def _forget(self, key):
        self.pending.pop(key, None)
        self.failures.pop(key, None)
        self.retry_at.pop(key, None)

    def toggle(self, head):
        policy.require("agent_activity")
        key = self.key(head)
        if key in self.pending:
            self._forget(key)
            return "Stopped following this turn. The job is unchanged."
        if self.closed or not head.running or not self.matches(head):
            return "Refresh and select a running job."
        if len(self.pending) >= 10:
            return "Following ten jobs. Remove one before adding more."
        self.pending[key] = head
        self.schedule()
        return "I’ll read the result once while Chats is open on this computer, project and account."

    def matches(self, head):
        p = self.pane
        return (
            p.product == head.chat.product
            and p.machine.key == head.chat.host
            and not head.chat.archived
            and (not p.machine.scope.selected or head.chat.cwd == p.machine.scope.selected)
        )

    def scoped(self):
        return tuple(h for h in self.pending.values() if self.matches(h))

    def retry(self):
        # Retry only the next read, never a submitted message or approval.
        for head in self.scoped():
            self.retry_at.pop(self.key(head), None)
        self.schedule()

    def pause(self):
        # Invalidate even if the user switches away and back before a read finishes.
        if self.worker:
            self.worker.set()

    def close(self):
        self.closed = True
        if self.timer:
            from gi.repository import GLib

            GLib.source_remove(self.timer)
            self.timer = None
        self.pause()
        self.pending.clear()
        self.failures.clear()
        self.retry_at.clear()
        self.spoken.clear()

    def schedule(self):
        if self.pending and not self.closed and not self.timer and not self.worker:
            from gi.repository import GLib

            self.timer = GLib.timeout_add(POLL_SECONDS * 1000, self.tick)

    def available(self, head):
        p = self.pane
        w = p.owner
        return bool(
            not self.closed
            and policy.allowed("agent_activity")
            and p.product in policy.current.providers
            and not presence.away()
            and not (w.closing or w.busy or p.reviewing or p.machines.error or p.archived)
            and w.mode == "Chats"
            and w.is_active()
            and self.matches(head)
        )

    def due(self):
        now = time.monotonic()
        return [
            h for key, h in self.pending.items() if self.retry_at.get(key, 0) <= now and self.available(h)
        ]

    def tick(self):
        from gi.repository import GLib

        self.timer = None
        batch = self.due()
        if not batch:
            self.schedule()
            return False
        token = self.worker = threading.Event()
        guard = presence.Guard()
        try:
            conn = self.pane.endpoint()
        except PermissionError, RuntimeError:
            return self.apply(token, [(head, None, True) for head in batch], guard)

        def fetch():
            results = []
            try:
                with bridge.connect(batch[0].chat.product, token, connection=conn) as session:
                    for head in batch:
                        engine.check(token)
                        if guard.expired():
                            break
                        try:
                            result = activity.completion(session, head)
                        except Exception:
                            results.append((head, None, True))
                        else:
                            results.append((head, result, False))
                            if result:
                                # Play one reply at a time. Revalidate all others later.
                                break
            except Exception:
                if not results:
                    results = [(head, None, True) for head in batch]
            GLib.idle_add(self.apply, token, results, guard)

        threading.Thread(target=fetch, daemon=True, name="follow-turn").start()
        return False

    def apply(self, token, results, guard=None):
        if self.worker is not token or self.closed:
            return False
        self.worker = None
        if token.is_set() or (guard and guard.expired()):
            self.schedule()
            return False
        notify = False
        for head, text, error in results:
            key = self.key(head)
            if self.pending.get(key) is not head or not self.available(head):
                continue
            if error:
                count = self.failures[key] = self.failures.get(key, 0) + 1
                delay = min(POLL_SECONDS * 2 ** min(count - 1, 5), MAX_BACKOFF)
                self.retry_at[key] = time.monotonic() + delay
                notify |= count == 2
                continue
            self.failures.pop(key, None)
            self.retry_at.pop(key, None)
            if text:
                self._forget(key)
                self.spoken.append(key)
                self.pane._speak(
                    f"{head.chat.product} on {self.pane.machine.name}. {head.chat.project}. {text}"
                )
                break
        else:
            if notify:
                self.pane.owner.info("Couldn’t verify a followed turn. Retrying. See Work → Following.")
        self.schedule()
        return False
