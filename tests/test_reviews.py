"""Requests, server races and the separate authority of the terminal."""

import json
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from codi_voice import activity, chats, decisions, native, policy, reviews
from codi_voice.workspace import Scope
from tests.test_activity import Server, first


class TestReviews(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.server.rows[0]["status"]["activeFlags"] = ["waitingOnApproval"]
        self.server.send = Mock()
        self.chat = first(self.server)
        self.job = chats.Receipt(self.chat, "one", False, "tag")
        self.ref = dict(threadId=self.chat.id, turnId=self.job.turn)
        self.command = "/bin/bash -lc 'touch note.txt'"
        self.item = dict(
            id="tool",
            type="commandExecution",
            source="agent",
            status="inProgress",
            cwd=self.chat.cwd,
            command=self.command,
        )
        self.start = dict(method="item/started", params=dict(**self.ref, item=self.item))
        self.args = dict(
            **self.ref,
            itemId="tool",
            command=self.command,
            cwd=self.chat.cwd,
            kind="command",
            availableDecisions=["accept", "acceptForSession", "cancel"],
        )
        self.event = dict(method=decisions.COMMAND, id=0, params=self.args)
        self.channel = reviews.Channel(Mock())

    def ready(self):
        self.channel.capture(self.start)
        self.channel.capture(self.event)
        self.channel.bind(self.job)
        return self.channel.pending(self.chat, self.job.turn)

    def test_early_request_shown_once_no_wider_rights(self):
        shown = self.ready()
        self.assertTrue(shown.supported)
        self.assertIn(self.command, shown.details)
        self.assertIn(self.chat.cwd, shown.details)
        self.assertIsNone(self.channel.pending(replace(self.chat, host="other"), self.job.turn))
        self.assertIsNone(self.channel.pending(self.chat, "old"))
        for answer in ("acceptForSession", "acceptWithExecpolicyAmendment", "decline", ""):
            with self.assertRaises(ValueError):
                self.channel.choose(shown, answer)
        self.server.send.assert_not_called()
        self.channel.choose(shown, "accept")
        with self.assertRaises(ValueError):
            self.channel.choose(shown, "accept")
        self.channel.deliver(self.server)
        self.channel.deliver(self.server)
        self.server.send.assert_called_once_with({"id": 0, "result": {"decision": "accept"}})
        self.assertIsNone(self.channel.pending(self.chat, self.job.turn))
        with self.assertRaises(RuntimeError):
            self.channel.capture(self.event)

    def test_cannot_apply_identical_looking_request_to_another_socket(self):
        first = self.ready()
        self.channel = reviews.Channel(Mock())
        second = self.ready()
        self.assertEqual(first.rpc, second.rpc)
        with self.assertRaises(ValueError):
            self.channel.choose(first, "accept")
        with self.assertRaises(ValueError):
            reviews.Channel(Mock()).bind(replace(self.job, steered=True))
        self.server.send.assert_not_called()

    def test_unavailable_or_partial_command_is_never_approved(self):
        for invalid in (
            dict(command="another command"),
            dict(cwd="/somewhere"),
            dict(kind="writeStdin"),
            dict(kind="humanCommand"),
            dict(environmentId="other"),
            dict(unknownAction=True),
            dict(networkApprovalContext={}),
            dict(additionalPermissions={}),
            dict(approvalId="retry-2"),
            dict(availableDecisions=["acceptForSession", "cancel"]),
            dict(command="x" * 17000),
            dict(command="hidden\u202e"),
            dict(reason="r" * 5000),
        ):
            event = dict(self.event, params=self.args | invalid)
            shown = decisions.describe(self.job, event, self.item)
            self.assertFalse(shown.supported)
            with self.assertRaises(ValueError):
                self.channel.choose(shown, "accept")
        self.assertFalse(decisions.describe(self.job, self.event, None).supported)
        self.assertFalse(
            decisions.describe(self.job, self.event, self.item | {"source": "unknown"}).supported
        )
        for event in (dict(self.event, id=False), dict(self.event, params=self.args | {"turnId": "two"})):
            with self.assertRaises(ValueError):
                decisions.describe(self.job, event, self.item)

    def test_file_change_requires_whole_items_and_no_extra_grant(self):
        add = dict(path=self.chat.cwd + "/code", kind=dict(type="add"), diff="one\ntwo\n")
        move = dict(
            path=self.chat.cwd + "/old",
            kind=dict(type="update", move_path=self.chat.cwd + "/new"),
            diff="@@ -1 +1 @@\n-first\n+second\n",
        )
        item = dict(type="fileChange", id="file", status="inProgress", changes=[add, move])
        data = dict(self.ref, itemId="file")
        event = dict(method=decisions.PATCH, id="a", params=data)
        shown = decisions.describe(self.job, event, item)
        self.assertTrue(shown.supported)
        for text in ("/new", "│ +second", "│ one", "│ two"):
            self.assertIn(text, shown.details)
        self.assertEqual(next(activity.changes(item, self.chat)).added, 2)
        for change in (
            add | dict(diff=None),
            add | dict(diff="x" * 110000),
            move | dict(diff="..."),
            move | dict(path="/tmp/../bad"),
            move | dict(kind=dict(type="copy")),
        ):
            self.assertFalse(
                decisions.describe(self.job, event, item | dict(changes=[add, change])).supported
            )
        self.assertFalse(
            decisions.describe(self.job, event | dict(params=data | dict(grantRoot="/")), item).supported
        )

    def test_stale_and_completed_requests_cannot_be_answered(self):
        for event in (
            dict(method="serverRequest/resolved", params=dict(threadId=self.chat.id, requestId=0)),
            dict(method="item/completed", params=self.start["params"]),
            dict(method="turn/completed", params=dict(threadId=self.chat.id, turn=dict(id="one"))),
            dict(method="thread/closed", params=dict(threadId=self.chat.id)),
        ):
            self.channel = reviews.Channel(Mock())
            shown = self.ready()
            self.channel.capture(event)
            self.assertIsNone(self.channel.pending(self.chat, self.job.turn))
            with self.assertRaises(ValueError):
                self.channel.choose(shown, "accept")
        self.server.send.assert_not_called()

    def test_resolution_during_verification_beats_the_local_reply(self):
        shown = self.ready()
        self.channel.choose(shown, "accept")
        original = activity.head

        def race(server, chat):
            self.channel.capture(
                dict(method="serverRequest/resolved", params=dict(threadId=chat.id, requestId=0))
            )
            return original(server, chat)

        with patch.object(activity, "head", side_effect=race):
            self.channel.deliver(self.server)
        self.server.send.assert_not_called()

    def test_changed_turn_or_lost_flag(self):
        for change in ["turn", "flag", "model"]:
            self.channel = reviews.Channel(Mock())
            self.server.current = "one"
            self.server.rows[0]["status"]["activeFlags"] = ["waitingOnApproval"]
            shown = self.ready()
            self.channel.choose(shown, "accept")
            if change == "turn":
                self.server.current = "next"
            if change == "flag":
                self.server.rows[0]["status"]["activeFlags"] = []
            if change == "model":
                self.server.rows[0]["model"] = "other"
            self.channel.deliver(self.server)
            self.server.send.assert_not_called()

    def test_managed_review_does_not_grant_cancel(self):
        shown = self.ready()
        restricted = policy.parse(
            json.dumps(
                dict(
                    version=1,
                    profile="managed",
                    providers=["QCodex"],
                    allow=["agent_tasks", "agent_activity", "agent_reviews"],
                )
            )
        )
        with patch.object(policy, "current", restricted):
            with self.assertRaises(PermissionError):
                self.channel.choose(shown, "cancel")
            self.channel.choose(shown, "accept")
        with patch.object(policy, "current", replace(restricted, allow=frozenset())):
            with self.assertRaises(PermissionError):
                self.channel.deliver(self.server)
        self.server.send.assert_not_called()

    def test_terminal_retains_ids_only_and_rejects_an_outdated_insert(self):
        c = self.chat
        link = native.Binding(c.product, c.host, Scope(c.cwd), c)
        link.attached = c
        version = link.input_version()
        self.assertEqual(link.observe(self.event, False), c.id)
        self.assertIsNone(link.input_version())
        self.assertTrue(link.prompt(c, "one"))
        self.assertFalse(link.prompt(c, "other"))
        self.assertNotIn("touch", str(link.prompts))
        self.assertIsNone(link.observe({"id": 0, "method": "thread/read"}, True))
        self.assertEqual(link.observe({"id": 0, "result": {"decision": "decline"}}, True), c.id)
        self.assertNotEqual(link.input_version(), version)
        self.assertFalse(link.prompt(c, "one"))
