"""Keep the initiating socket for a reviewed saved turn. No approval is automatic."""

from __future__ import annotations

import threading
import time
from contextlib import ExitStack

from . import activity, bridge, chats, decisions, engine, policy

MAX_OPEN = 8
MAX_PENDING = 12


def require(product):
    policy.require_provider(product)
    for capability in ("agent_tasks", "agent_activity", "agent_reviews"):
        policy.require(capability)


class Channel:
    """One worker owns this session. Only the inbox and the decision cross threads."""

    def __init__(self, notify):
        self.notify = notify
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.receipt = None
        self.early = []
        self.items = {}
        self.asked = set()
        self.requests = {}
        self.choice = None

    def bind(self, receipt):
        if receipt.steered or self.receipt or not decisions.valid_id(receipt.turn):
            raise ValueError("This socket did not start the saved turn.")
        self.receipt = receipt
        for event in self.early:
            self.handle(event)
        self.early.clear()

    def message(self, text):
        self.notify(self.receipt.chat, text)

    def pending(self, chat, turn):
        with self.lock:
            if (
                self.stop.is_set()
                or self.choice
                or not self.receipt
                or self.receipt.chat.key != chat.key
                or self.receipt.chat.cwd != chat.cwd
                or self.receipt.turn != turn
            ):
                return None
            return next(iter(self.requests.values()), None)

    def choose(self, shown, decision):
        require(shown.chat.product)
        if decision == "cancel":
            policy.require("agent_interrupt")
        if not decision or (decision != shown.refusal and (decision != "accept" or not shown.supported)):
            raise ValueError("This decision is unavailable.")
        with self.lock:
            if self.stop.is_set() or self.choice or self.requests.get(shown.rpc) is not shown:
                raise ValueError("The prompt changed or was already answered.")
            self.choice = (shown, decision)

    def remove(self, rpc):
        with self.lock:
            item = self.requests.pop(rpc, None)
            if item and self.choice and self.choice[0] is item:
                self.choice = None
        if item:
            self.message("The server closed this prompt.")

    def finish(self):
        self.stop.set()
        with self.lock:
            self.choice = None
            self.requests.clear()

    def capture(self, event):
        """Keep only events relevant to this socket, including early RPC callbacks."""
        method = event.get("method")
        if method not in decisions.APPROVALS and "id" in event:
            return False
        if method not in decisions.APPROVALS and method not in {
            "turn/completed",
            "serverRequest/resolved",
            "item/started",
            "item/completed",
            "thread/closed",
        }:
            return True
        if self.receipt is None:
            if len(self.early) >= 64:
                raise RuntimeError("Unexpected number of events before the turn started.")
            self.early.append(event)
        else:
            self.handle(event)
        return True

    def handle(self, event):
        kind = event["method"]
        data = event["params"]
        if self.stop.is_set() or data.get("threadId") != self.receipt.chat.id:
            return
        if (
            kind == "thread/closed"
            or kind == "turn/completed"
            and data["turn"].get("id") == self.receipt.turn
        ):
            self.finish()
            return
        if kind == "serverRequest/resolved":
            if decisions.valid_rpc(data.get("requestId")):
                self.remove(data["requestId"])
            return
        if data.get("turnId") != self.receipt.turn:
            return
        if kind in ("item/started", "item/completed"):
            item = data["item"]
            item_id = item.get("id")
            if not decisions.valid_id(item_id):
                return
            # A matching item may end before a decision or be replaced after review.
            for rpc, shown in tuple(self.requests.items()):
                if shown.item == item_id:
                    self.remove(rpc)
            self.items.pop(item_id, None)
            if kind == "item/started" and item.get("type") in ("commandExecution", "fileChange"):
                if len(self.items) < MAX_PENDING and len(str(item)) <= 2 * decisions.MAX_DISPLAY:
                    self.items[item_id] = item
        elif kind in decisions.APPROVALS:
            shown = decisions.describe(self.receipt, event, self.items.get(data.get("itemId")))
            if shown.rpc in self.asked or len(self.asked) >= 4096 or len(self.requests) >= MAX_PENDING:
                raise RuntimeError("An approval ID was repeated or too many prompts arrived.")
            self.asked.add(shown.rpc)
            with self.lock:
                self.requests[shown.rpc] = shown
            self.message("Review requested. Check the action before answering.")

    def deliver(self, session):
        """Read fresh state on the same socket, consuming pending resolutions first."""
        with self.lock:
            if not self.choice or self.stop.is_set():
                return
            shown, answer = self.choice
        require(shown.chat.product)
        current = activity.head(session, shown.chat)
        with self.lock:
            if (
                self.stop.is_set()
                or self.requests.get(shown.rpc) is not shown
                or self.choice != (shown, answer)
            ):
                return
            self.choice = None
            self.requests.pop(shown.rpc)
        if (
            not current.running
            or current.turn != shown.turn
            or current.chat.key != shown.chat.key
            or current.chat.model != shown.chat.model
            or current.chat.child
            or "waitingOnApproval" not in current.chat.flags
        ):
            self.message("The request changed. No decision sent. Check the original client.")
            return
        require(shown.chat.product)
        if answer == "cancel":
            policy.require("agent_interrupt")
        engine.check(self.stop)
        policy.audit(
            {"accept": "approve_once", "decline": "decline", "cancel": "cancel_turn"}[answer],
            shown.chat.product,
        )
        session.send({"id": shown.rpc, "result": {"decision": answer}})
        self.message("Decision sent once. Check the conversation for the outcome.")

    def watch(self, session):
        last = time.monotonic()
        while not self.stop.is_set():
            self.deliver(session)
            try:
                event = session.receive(time.monotonic() + 0.3)
            except TimeoutError:
                if time.monotonic() - last > 90:
                    now = activity.head(session, self.receipt.chat)
                    if not now.running or now.turn != self.receipt.turn:
                        self.finish()
                    last = time.monotonic()
                continue
            last = time.monotonic()
            if "method" in event and not self.capture(event):
                session.handle_tool(event)


class Inbox:
    def __init__(self, notify):
        self.notify = notify
        self.lock = threading.Lock()
        self.closed = False
        self.channels = set()

    def pending(self, chat, turn):
        if not policy.allowed("agent_reviews"):
            return None
        with self.lock:
            for channel in self.channels:
                shown = channel.pending(chat, turn)
                if shown:
                    return shown
        return None

    def choose(self, shown, answer):
        with self.lock:
            for channel in self.channels:
                if channel.pending(shown.chat, shown.turn) is shown:
                    channel.choose(shown, answer)
                    return
        raise ValueError("That request is no longer pending. Refresh the conversation.")

    def submit(self, product, stop, connection, view, text, scope):
        """Keep only a new turn's subscription. Steering never takes ownership."""
        if (view and view.active) or not policy.allowed("agent_reviews"):
            with bridge.connect(product, stop, start=True, connection=connection) as session:
                return chats.submit(session, view, text, scope=scope)
        require(product)
        channel = Channel(self.notify)
        with self.lock:
            if self.closed or len(self.channels) >= MAX_OPEN:
                raise RuntimeError("Finish an open transcript task before starting another.")
            self.channels.add(channel)
        lifetime = ExitStack()
        try:
            session = lifetime.enter_context(
                bridge.connect(product, stop, start=True, connection=connection)
            )
            session.event_sink = channel.capture
            receipt = chats.submit(session, view, text, scope=scope)
            session.stop = channel.stop
            channel.bind(receipt)
            thread = threading.Thread(
                target=self.listen, args=(channel, session, lifetime), name="turn-reviews", daemon=True
            )
            thread.start()
            return receipt
        except BaseException:
            with self.lock:
                self.channels.discard(channel)
            channel.finish()
            lifetime.close()
            raise

    def listen(self, channel, session, lifetime):
        message = ""
        try:
            with lifetime:
                channel.watch(session)
        except Exception:
            if not channel.stop.is_set():
                message = "Review connection lost. Check the last action before continuing."
        finally:
            channel.finish()
            with self.lock:
                self.channels.discard(channel)
            self.notify(channel.receipt.chat, message)

    def close(self):
        with self.lock:
            self.closed = True
            for channel in self.channels:
                channel.finish()
