"""Account, pagination, message filtering and dispatch invariants."""

from __future__ import annotations

import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock

from codi_voice import bridge, chats, engine, paths
from codi_voice.workspace import Scope


def row(product="QCodex", **changes):
    return dict(
        {
            "modelProvider": bridge.PROVIDERS[product],
            "ephemeral": False,
            "id": "chosen",
            "preview": "A test chat",
            "updatedAt": 17,
            "cwd": "/work/shop",
            "model": "local-test",
            "status": {"type": "idle"},
            "source": "cli",
            "canAcceptDirectInput": True,
        },
        **changes,
    )


def turn(turn_id="last", state="completed", **changes):
    return dict(
        {
            "id": turn_id,
            "status": state,
            "startedAt": 100,
            "items": [
                {"type": "userMessage", "id": "a", "content": [{"type": "text", "text": "Question?"}]},
                {"type": "agentMessage", "id": "b", "text": "Answer"},
            ],
        },
        **changes,
    )


class Server:
    def __init__(self, product="QCodex", active=False):
        self.calls = []
        self.product = product
        self.stop = threading.Event()
        self.thread = self.turn = None
        self.row = row(product, status={"type": "active" if active else "idle"})
        self.page = turn(state="inProgress" if active else "completed")
        self.listed = True
        self.on_resume = None
        self.dispatch = None
        self.new_policy = "workspaceWrite"

    def call(self, method, params, *_):
        self.calls.append((method, params))
        if method == "thread/list":
            return {"data": [self.row] if self.listed else []}
        if method == "thread/read":
            return {"thread": self.row}
        if method == "thread/turns/list":
            return {"data": [self.page]}
        if method in ("thread/start", "thread/resume"):
            if method == "thread/start":
                self.row["cwd"] = params["cwd"]
            elif self.on_resume:
                self.on_resume()
            return {
                "thread": self.row,
                "cwd": self.row["cwd"],
                "modelProvider": self.row["modelProvider"],
                "sandbox": {
                    "type": self.new_policy,
                    "writableRoots": params.get("runtimeWorkspaceRoots", [])[1:],
                },
                "runtimeWorkspaceRoots": params.get("runtimeWorkspaceRoots"),
                "approvalPolicy": "on-request",
            }
        if method in ("turn/start", "turn/steer"):
            if self.dispatch:
                return self.dispatch()
            return {"turn": {"id": "next"}} if method == "turn/start" else {"turnId": self.page["id"]}
        raise AssertionError(method)

    def open(self):
        return chats.history(self, chats.Chat.parse(self.product, self.row))

    def sent(self):
        return [(m, p) for m, p in self.calls if m.startswith("turn/")]


class Library(unittest.TestCase):
    def test_product_and_account_filters_even_on_unexpected_rows(self):
        for product in bridge.PROVIDERS:
            server = Mock(host="local", product=product)
            server.call.return_value = {
                "data": [row(product), row(product, modelProvider="other"), row(product, ephemeral=True)],
                "nextCursor": "older",
            }
            result = chats.list_chats(server, archived=True, search="  sample ", cursor="next")
            self.assertEqual(len(result.chats), 1)
            self.assertTrue(result.chats[0].archived)
            self.assertEqual(result.cursor, "older")
            params = server.call.call_args.args[1]
            self.assertEqual(params["cursor"], "next")
            self.assertTrue(params["archived"] and params["currentAccountOnly"])
            self.assertEqual(params["modelProviders"], [bridge.PROVIDERS[product]])
            self.assertNotIn("cwd", params)
            self.assertEqual(params["searchTerm"], "sample")
            self.assertIn("subAgent", params["sourceKinds"])
            self.assertTrue(params["includeAttachedThreads"])

    def test_history_is_read_only_ordered_and_speech_safe(self):
        s = Mock(host="local", product="Codex")
        target = chats.Chat.parse("Codex", row("Codex"))
        latest = turn()
        latest["items"][0]["content"].extend(
            [
                {"type": "localImage", "path": "SECRET"},
                {"type": "image", "url": "SECRET"},
                {"type": "skill", "path": "SECRET"},
            ]
        )
        latest["items"] += [
            {"type": kind, "text": "SECRET"}
            for kind in (
                "fileChange",
                "commandExecution",
                "reasoning",
                "mcpToolCall",
                "contextCompaction",
                "systemMessage",
            )
        ]
        latest["items"].append({"type": "agentMessage", "phase": "commentary", "text": "Update", "id": "c"})
        s.call.side_effect = [
            {"thread": row("Codex")},
            {"data": [latest, turn("first")], "nextCursor": "earlier"},
        ]
        view = chats.history(s, target, cursor="anchor")
        self.assertEqual([m.turn_id for m in view.messages], ["first", "first", "last", "last", "last"])
        self.assertNotIn("SECRET", str(view))
        self.assertEqual(view.messages[2].text, "Question?\n[Image]\n[Image]\n[Attachment]")
        self.assertEqual(view.answer, "Answer")
        self.assertEqual(view.cursor, "earlier")
        self.assertEqual([c.args[0] for c in s.call.call_args_list], ["thread/read", "thread/turns/list"])
        self.assertFalse(s.call.call_args_list[0].args[1]["includeTurns"])
        params = s.call.call_args.args[1]
        self.assertEqual(params["cursor"], "anchor")
        self.assertTrue(params["deferImages"])
        self.assertEqual(params["itemsView"], "summary")

    def test_steering_records_across_metadata_pages(self):
        s = Mock(host="local", product="Codex")

        def extra(source, kind, **record):
            return {
                "turnId": "last",
                "sourceItemId": source,
                "record": {"type": kind, "contentIndex": 0, **record},
            }

        current = turn(
            metadata={
                "data": [
                    extra("d", "steer", input={"type": "text", "text": "Use blue"}),
                    extra("a", "steer", input={"type": "text", "text": "No duplicate"}),
                    extra("e", "command", text="SECRET"),
                ],
                "nextCursor": "more",
            }
        )
        end = {
            "data": [
                extra("d", "steerInlineImage", contentIndex=1),
                extra("e", "steer", input={"type": "text", "text": "And green"}),
            ]
        }
        s.call.side_effect = [{"thread": row("Codex")}, {"data": [current]}, end]
        view = chats.history(s, chats.Chat.parse("Codex", row("Codex")))
        self.assertEqual(
            [m.text for m in view.messages], ["Question?", "Use blue\n[Image]", "And green", "Answer"]
        )
        self.assertEqual(s.call.call_args.args[0], "thread/metadata/list")
        self.assertEqual(s.call.call_args.args[1]["turnId"], "last")

    def test_keep_earlier_messages_without_speaking_stale_replies(self):
        first = Server().open()
        pending = replace(
            first,
            messages=(chats.Message("x", "d", "You", "new", 3),),
            cursor="page",
            last_id="x",
            last_state="inProgress",
        )
        joined = pending.prepend(first)
        self.assertEqual(joined.answer, "Answer")
        self.assertFalse(joined.latest_reply)
        self.assertFalse(replace(joined, last_state="completed").latest_reply)
        newest = replace(
            pending,
            last_state="completed",
            messages=pending.messages + (chats.Message("x", "e", "QCodex", "new answer", 4),),
        )
        refreshed = joined.refreshed(newest)
        self.assertEqual(refreshed.latest_reply, "new answer")
        self.assertEqual(refreshed.messages[:2], first.messages)
        self.assertIsNone(refreshed.cursor)
        self.assertEqual(refreshed.prepend(first).messages, refreshed.messages)
        other = Server("Codex").open()
        with self.assertRaises(RuntimeError):
            refreshed.prepend(other)
        with self.assertRaises(RuntimeError):
            refreshed.refreshed(other)


class Handoff(unittest.TestCase):
    def test_new_saved_chat_explicit_workspace_and_no_audio(self):
        for product in bridge.PROVIDERS:
            s = Server(product)
            result = chats.submit(s, None, "  hello  ")
            self.assertEqual(result.chat.product, product)
            self.assertIsNone(s.turn)
            self.assertEqual(
                s.calls[0],
                (
                    "thread/start",
                    {
                        "ephemeral": False,
                        "cwd": str(paths.HOME / "Projects"),
                        "runtimeWorkspaceRoots": [str(paths.HOME / "Projects")],
                        "sandbox": "workspace-write",
                        "approvalPolicy": "on-request",
                    },
                ),
            )
            self.assertEqual(s.sent()[0][1]["input"], bridge.turn_input("hello", None))
            self.assertEqual(s.sent()[0][1]["clientUserMessageId"], result.client_id)
        server = Server()
        server.new_policy = "dangerFullAccess"
        with self.assertRaisesRegex(RuntimeError, "permissions"):
            chats.submit(server, None, "do something")
        self.assertFalse(server.sent())

    def test_selected_project_or_all_with_consent(self):
        for scope in (Scope("/p", ("/other",)), Scope("/p", ("/other",), "/p/photo")):
            server = Server()
            result = chats.submit(server, None, "hello", scope=scope)
            self.assertEqual(result.chat.cwd, scope.cwd)
            self.assertEqual(server.calls[0][1]["runtimeWorkspaceRoots"], list(scope.roots))
            self.assertEqual(server.calls[0][1]["sandbox"], "workspace-write")
            self.assertEqual(server.calls[0][1]["approvalPolicy"], "on-request")
        self.assertEqual(scope.roots, ("/p/photo",))
        filtered = Server()
        self.assertFalse(chats.list_chats(filtered, cwd="/projects/elsewhere").chats)
        self.assertEqual(filtered.calls[-1][1]["cwd"], "/projects/elsewhere")

    def test_different_server_or_changed_roots_prevent_dispatch(self):
        view = Server().open()
        other = Server()
        other.host = "elsewhere"
        with self.assertRaises(RuntimeError):
            chats.submit(other, view, "reply")
        self.assertFalse(other.calls)
        for value in ("readOnly", "dangerFullAccess", "externalSandbox"):
            server = Server()
            server.new_policy = value
            with self.assertRaises(RuntimeError):
                chats.submit(server, None, "apply changes")
            self.assertFalse(server.sent())
        with self.assertRaises(RuntimeError):
            Scope("/selected").confirm(
                dict(
                    cwd="/selected",
                    sandbox={"type": "workspaceWrite", "writableRoots": ["/other"]},
                    runtimeWorkspaceRoots=["/selected"],
                    approvalPolicy="on-request",
                )
            )

    def test_resume_revalidates_after_attach(self):
        s = Server()
        current = s.open()
        s.calls.clear()
        receipt = chats.submit(s, current, "draft")
        self.assertEqual(receipt.turn, "next")
        self.assertFalse(receipt.steered)
        self.assertEqual([name for name, _ in s.calls].count("thread/list"), 2)
        methods = [m for m, _ in s.calls]
        self.assertIn("thread/resume", methods)
        self.assertNotIn("thread/start", methods)
        self.assertEqual(len(s.sent()), 1)
        self.assertEqual(set(s.sent()[0][1]), {"threadId", "input", "clientUserMessageId"})
        s = Server()
        s.on_resume = lambda: s.page.update(id="different")
        with self.assertRaisesRegex(RuntimeError, "different turn"):
            chats.submit(s, s.open(), "late")
        self.assertFalse(s.sent())

    def test_active_turn_requires_exact_id_and_does_not_interrupt(self):
        s = Server(active=True)
        result = chats.submit(s, s.open(), "change course")
        self.assertTrue(result.steered)
        self.assertEqual(s.sent()[0][0], "turn/steer")
        self.assertEqual(s.sent()[0][1]["expectedTurnId"], "last")
        self.assertNotIn("thread/resume", [m for m, _ in s.calls])
        self.assertIsNone(s.turn)
        self.assertIsNone(s.thread)

    def test_unsafe_destinations_do_not_dispatch(self):
        for change in (
            dict(parentThreadId="parent"),
            dict(source={"subAgent": {}}),
            dict(canAcceptDirectInput=False),
            dict(status={"type": "systemError"}),
            dict(status={"type": "active", "activeFlags": ["waitingOnApproval"]}),
            dict(status={"type": "active", "activeFlags": ["waitingOnUserInput"]}),
            dict(status={"type": "active"}),
        ):
            s = Server()
            s.row.update(change)
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                chats.submit(s, s.open(), "hi")
            self.assertFalse(s.sent())
        for change in (
            dict(id="different"),
            dict(modelProvider="openai"),
            dict(cwd="/work/changed"),
            dict(model="other"),
            dict(ephemeral=True),
        ):
            s = Server()
            shown = s.open()
            s.row.update(change)
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                chats.submit(s, shown, "hi")
            self.assertFalse(s.sent())

    def test_other_account_archive_or_server_cannot_receive(self):
        s = Server()
        h = s.open()
        for view in (replace(h, chat=replace(h.chat, archived=True)), Server("Codex").open()):
            with self.assertRaises(RuntimeError):
                chats.submit(s, view, "no")
        s.listed = False
        with self.assertRaisesRegex(RuntimeError, "account"):
            chats.submit(s, h, "no")
        self.assertFalse(s.sent())

    def test_cancel_missing_ack_and_refusal_do_not_retry(self):
        for exc, expected in [
            (TimeoutError(), chats.Unconfirmed),
            (ConnectionError(), chats.Unconfirmed),
            (bridge.Rejected("refused"), RuntimeError),
        ]:
            s = Server()
            s.dispatch = Mock(side_effect=exc)
            with self.assertRaises(expected):
                chats.submit(s, s.open(), "only once")
            self.assertEqual(len(s.sent()), 1)
        s = Server()
        s.stop.set()
        with self.assertRaises(engine.Cancelled):
            chats.submit(s, None, "do not send")
        self.assertFalse(s.calls)
        with self.assertRaises(ValueError):
            chats.submit(s, None, "   ")
