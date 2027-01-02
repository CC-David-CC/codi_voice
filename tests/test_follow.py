"""Read-only completion checks over outages, account changes and staged replies."""

import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from codi_voice import activity, follow, policy, presence
from tests.test_activity import Server, first


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.presence = self.enterContext(patch.object(presence, "current", presence.Session()))
        self.server = Server()
        chat = first(self.server)
        self.head = activity.head(self.server, chat)
        self.owner = SimpleNamespace(
            closing=False, busy=False, is_active=Mock(return_value=True), info=Mock(), mode="Chats"
        )
        self.machine = SimpleNamespace(key=chat.host, name="Ally", scope=SimpleNamespace(selected=""))
        self.pane = SimpleNamespace(
            owner=self.owner,
            product=chat.product,
            machine=self.machine,
            reviewing=False,
            machines=SimpleNamespace(error=False),
            archived=False,
            _speak=Mock(),
        )
        self.f = follow.Follows(self.pane)
        self.f.schedule = Mock()
        self.f.toggle(self.head)
        self.assertTrue(self.f.has(self.head))

    def result(self, value=None, failed=False, head=None):
        token = self.f.worker = threading.Event()
        return self.f.apply(token, [(head or self.head, value, failed)])

    def test_no_abandonment_over_long_disconnect(self):
        now = 100
        with patch.object(follow.time, "monotonic", side_effect=lambda: now):
            for delay in [3, 6, 12, 24, 48] + [60] * 70:
                self.assertEqual(self.f.due(), [self.head])
                self.result(failed=True)
                self.assertEqual(self.f.scoped(), (self.head,))
                self.assertFalse(self.f.due())
                now += delay - 0.01
                self.assertFalse(self.f.due())
                now += 0.01
            self.assertTrue(self.f.due())
            self.owner.info.assert_called_once()
            self.result()
            self.assertFalse(self.f.retry_at or self.f.failures)
            self.assertTrue(self.f.due())
        self.result("Correct earlier reply.")
        self.result("Duplicate.")
        self.pane._speak.assert_called_once_with("QCodex on Ally. Aurora. Correct earlier reply.")
        self.assertTrue(self.f.knows(self.head.chat, self.head.turn))
        self.assertFalse(self.f.pending)

    def test_unfollow_while_offline_and_manual_retry(self):
        self.result(failed=True)
        self.assertFalse(self.f.due())
        self.machine.scope.selected = "/different"
        self.assertFalse(self.f.scoped())
        self.f.retry()
        self.assertTrue(self.f.retry_at)
        self.machine.scope.selected = self.head.chat.cwd
        self.f.retry()
        self.assertTrue(self.f.due())
        self.f.toggle(self.head)
        self.assertFalse(self.f.failures or self.f.pending or self.f.retry_at)
        self.result("Late reply.")
        self.pane._speak.assert_not_called()

    def test_late_results_do_not_cross_context_changes(self):
        for owner, attr, value in (
            (self.owner, "busy", True),
            (self.owner, "mode", "Meeting"),
            (self.pane, "reviewing", True),
            (self.pane, "archived", True),
            (self.pane, "product", "Codex"),
            (self.machine, "key", "other"),
            (self.machine.scope, "selected", "/another"),
            (self.pane.machines, "error", True),
        ):
            with patch.object(owner, attr, value):
                self.assertFalse(self.f.due())
                self.result("Hidden reply")
        with patch.object(self.owner, "is_active", return_value=False):
            self.result("Hidden reply")
        with patch.object(policy, "allowed", return_value=False):
            self.result("Hidden reply")
        token = self.f.worker = threading.Event()
        self.f.pause()
        self.f.apply(token, [(self.head, "Before leaving", False)])
        token = self.f.worker = threading.Event()
        guard = presence.Guard()
        self.presence.update("lock", True)
        self.assertFalse(self.f.due())
        self.presence.update("lock", False)
        self.f.apply(token, [(self.head, "Before lock", False)], guard)
        self.assertTrue(self.f.has(self.head))
        self.pane._speak.assert_not_called()
        self.f.close()
        self.assertFalse(self.f.pending or self.f.spoken)

    def test_two_results_cannot_speak_over_one_another(self):
        other = replace(self.head, turn="two")
        self.f.toggle(other)
        token = self.f.worker = threading.Event()
        self.f.apply(token, [(self.head, "First", False), (other, "Second", False)])
        self.pane._speak.assert_called_once()
        self.assertEqual(self.f.scoped(), (other,))
        self.result("Second", head=other)
        self.assertEqual(self.pane._speak.call_count, 2)
        self.assertFalse(self.f.pending)

    def test_paged_reply_ignores_newer_turns_and_revalidates(self):
        original = self.server.call
        cursors = []

        def page(method, params, *args):
            if method != "thread/turns/list":
                return original(method, params, *args)
            cursor = int(params.get("cursor", "0"))
            cursors.append(cursor)
            self.assertTrue(params["deferImages"])
            start = cursor * 12
            return dict(
                nextCursor=str(cursor + 1),
                data=[
                    dict(
                        id="one" if i == 49 else str(i),
                        status="completed",
                        items=[
                            dict(type="agentMessage", text="Reply " + str(i)),
                            dict(type="agentMessage", phase="commentary", text="Not final"),
                        ],
                    )
                    for i in range(start, start + 12)
                ],
            )

        with patch.object(self.server, "call", side_effect=page):
            self.assertEqual(activity.completion(self.server, self.head), "Reply 49")
            self.assertEqual(cursors, [0, 1, 2, 3, 4])
            self.assertEqual(self.server.calls[-1][0], "thread/list")
            cursors.clear()
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                activity.completion(self.server, replace(self.head, turn="absent"))
            self.assertEqual(len(cursors), 5)
        self.assertFalse(any(k.startswith("turn/") for k, _ in self.server.calls))

    def test_cursor_loop_and_changed_account_refuse_readout(self):
        original = self.server.call

        def loop(method, params, *args):
            if method == "thread/turns/list":
                return dict(nextCursor="same", data=[{"id": "other"}])
            return original(method, params, *args)

        with patch.object(self.server, "call", side_effect=loop):
            with self.assertRaisesRegex(RuntimeError, "cursor"):
                activity.completion(self.server, self.head)

        def change(method, *args):
            response = original(method, *args)
            if method == "thread/turns/list":
                self.server.rows_now = []
            return response

        with patch.object(self.server, "call", side_effect=change):
            with self.assertRaisesRegex(RuntimeError, "account"):
                activity.completion(self.server, replace(self.head, turn="older"))
