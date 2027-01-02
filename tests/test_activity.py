"""Synthetic app-server records for work questions, status and reviewed interruption."""

import json
import threading
import unittest
from dataclasses import replace
from unittest.mock import patch

from codi_voice import activity, bridge, chats, engine, policy, work_query


def thread(i="work", name="Release checklist", **options):
    row = dict(
        id=i,
        modelProvider=bridge.PROVIDERS["QCodex"],
        model="test",
        ephemeral=False,
        name=name,
        status={"type": "active", "activeFlags": []},
        canAcceptDirectInput=True,
        updatedAt=10,
        cwd="/home/tester/Projects/Aurora",
    )
    row.update(options)
    return row


class Server:
    host = "local"
    product = "QCodex"

    def __init__(self):
        self.stop = threading.Event()
        self.rows = [
            thread(agentNickname="Astra"),
            thread(
                "2", "Review 4090 worker", status={"type": "active", "activeFlags": ["waitingOnApproval"]}
            ),
            thread("3", "Generate assets", status={"type": "idle"}),
        ]
        self.loaded = []
        self.rows_now = self.rows
        self.current = "one"
        self.calls = []
        self.interrupt_error = None

    def call(self, method, params, timeout=30):
        self.calls.append((method, params))
        if method == "thread/list":
            assert params["currentAccountOnly"] is True
            assert params["modelProviders"] == [bridge.PROVIDERS[self.product]]
            return {"data": self.rows_now if params.get("includedThreadIds") else self.rows}
        if method == "thread/loaded/list":
            return {"data": self.loaded}
        if method == "thread/read":
            return {"thread": next(row for row in self.rows_now if row["id"] == params["threadId"])}
        if method == "thread/turns/list":
            assert params["deferImages"] is True and params["itemsView"] == "summary"
            return {
                "data": [
                    {
                        "id": self.current,
                        "status": "inProgress",
                        "items": [
                            {
                                "type": "agentMessage",
                                "text": "Checking the latest build",
                                "phase": "commentary",
                            },
                            {"type": "reasoning", "text": "never display"},
                        ],
                    },
                    {
                        "id": "older",
                        "status": "completed",
                        "items": [{"type": "agentMessage", "text": "Previously completed."}],
                    },
                ][: params["limit"]]
            }
        if method == "turn/interrupt":
            if self.interrupt_error:
                raise self.interrupt_error
            return {}
        if method == "thread/items/list":
            assert params["deferImages"] is True
            return {
                "data": [
                    dict(turnId=self.current, item=x)
                    for x in [
                        {
                            "type": "fileChange",
                            "id": "i1",
                            "changes": [
                                {
                                    "path": "/home/tester/Projects/Aurora/src/panel.py",
                                    "kind": {"type": "update"},
                                    "diff": "--- a\n+++ b\n+x\n+y\n-z\n",
                                }
                            ],
                            "status": "completed",
                        },
                        {
                            "type": "commandExecution",
                            "id": "i2",
                            "command": "git status",
                            "status": "failed",
                            "exitCode": 128,
                            "aggregatedOutput": "A failed command.",
                        },
                        {
                            "type": "commandExecution",
                            "id": "i3",
                            "command": "python -m pytest --sample private-argument",
                            "status": "failed",
                            "exitCode": 1,
                            "aggregatedOutput": "not for speech\nFAILED tests/one.py::test_build[sensitive_parameter] - AssertionError\nFAILED tests/two.py::test_window\nFAILED tests/three.py::test_voice\nFAILED tests/four.py::test_close",
                        },
                    ]
                ]
            }
        raise AssertionError(method)


def first(server):
    return chats.Chat.parse(server.product, server.rows[0])


class TestWork(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.chat = first(self.server)

    def test_board_intersects_loaded_with_account_and_folder(self):
        extra = thread("extra", agentNickname="Worker")
        self.server.rows_now = self.server.rows + [
            extra,
            thread("other", cwd="/elsewhere"),
            thread("remote", modelProvider="openai"),
            thread("temp", ephemeral=True),
        ]
        self.server.loaded = ["extra", "other", "remote", "temp", "extra"]
        board = activity.board(self.server, folder=self.chat.cwd)
        self.assertEqual([x.id for x in board.entries], ["2", "work", "extra", "3"])
        self.assertEqual(len(board.select("active")), 2)
        self.assertEqual(len(board.select("waiting")), 1)
        self.assertNotIn("remote", board.describe())

    def test_worker_filter_requires_a_worker_label_and_an_input_flag(self):
        def active(flag):
            return {"type": "active", "activeFlags": [flag]}

        self.server.rows += [
            thread(
                "x",
                "Collect",
                agentNickname="Astra",
                agentRole="GPU-worker",
                status=active("waitingOnUserInput"),
            ),
            thread("y", "Compile", agentNickname="gpu-0"),
            thread("z", "Run", agentRole="RTX 5090", status={"type": "idle"}),
            thread("future", "GPU worker", status=active("retrying")),
            thread(
                "cpu",
                "Review GPU memory",
                model="test-gpu",
                cwd="/home/tester/Projects/GPU",
                status=active("waitingOnApproval"),
            ),
            thread("fallback", None, preview="4090 worker", status=active("waitingOnApproval")),
        ]
        board = activity.board(self.server)
        self.assertEqual({c.id for c in board.select("gpu")}, {"2", "x", "y", "z", "future"})
        self.assertEqual({c.id for c in board.select("gpu_waiting")}, {"2", "x"})
        self.assertEqual({c.id for c in board.select("gpu_active")}, {"y"})
        self.assertEqual({c.id for c in board.select("waiting")}, {"2", "x", "cpu", "fallback"})
        spoken = board.describe("gpu_waiting")
        self.assertIn("Hardware availability is unknown", spoken)
        for label in ("Needs approval", "Needs input", "GPU-worker", "Astra", "4090 worker"):
            self.assertIn(label, spoken)
        self.assertNotIn("Review GPU memory", spoken)
        self.assertNotIn("gpu-0", spoken)
        self.assertIn("partial", replace(board, limited=True).describe("gpu"))
        self.assertIn("Live list unavailable", replace(board, live=False).describe("gpu"))
        self.assertIn("No labeled GPU workers", activity.Board(()).describe("gpu_waiting"))

    def test_work_hints_are_short_deduplicated_names_only(self):
        board = activity.Board(
            tuple(
                replace(self.chat, nickname=name, title="secret_title", role="secret_role")
                for name in (
                    "Astra",
                    "astra",
                    "QCodex",
                    "send",
                    "Run",
                    "approve",
                    "Run commands",
                    "/etc",
                    "12",
                    "a" * 44,
                    "Nova",
                    "Astra\nZ",
                )
            )
        )
        self.assertEqual(work_query.recognition_hint("QCodex, Qwen.", board), "Astra, Nova, QCodex, Qwen.")
        self.assertEqual(work_query.recognition_hint("Qwen.", None), "Qwen.")
        self.assertEqual(work_query.recognition_hint("Qwen.", board, limit=6), "Qwen.")
        many = activity.Board(tuple(replace(self.chat, nickname=f"Agent{i}") for i in range(200)))
        hint = work_query.recognition_hint("", many)
        self.assertEqual(len(hint.split(", ")), 12)
        self.assertLessEqual(len(work_query.recognition_hint("é" * 236 + ".", many).encode()), 480)
        self.assertEqual(work_query.matches("Aster", board.entries), ())
        hints = work_query.voice_hint("Qwen.", board)
        self.assertTrue(hints.endswith("Astra, QCodex, Nova, Qwen."))
        self.assertIn("GPU workers", hints)
        self.assertNotIn("secret", hints)
        self.assertEqual(work_query.voice_hint("é" * 239 + ".", board), "é" * 239 + ".")

    def test_status_and_code_evidence(self):
        status = activity.report(self.server, self.chat)
        self.assertIn("latest build", status.detail)
        self.assertNotIn("never display", status.speech)
        test = activity.report(self.server, self.chat, "tests")
        for name in ["test_build", "test_window", "test_voice"]:
            self.assertIn(name, test.speech)
        for private in (
            "private-argument",
            "not for speech",
            "sensitive_parameter",
            "test_close",
            "failed command",
        ):
            self.assertNotIn(private, test.speech + test.detail)
        patches = activity.report(self.server, self.chat, "changes")
        self.assertIn("src/panel.py", patches.detail)
        self.assertIn("+2   −1", patches.detail)
        self.assertIn("applied", patches.detail)
        self.assertNotIn("+x", patches.detail)
        self.assertFalse(
            any(
                method in ("thread/resume", "turn/start", "turn/steer", "turn/interrupt")
                for method, _ in self.server.calls
            )
        )

    def test_id_bound_interrupt_does_not_repeat(self):
        shown = activity.head(self.server, self.chat)
        self.server.interrupt_error = TimeoutError()
        with self.assertRaises(chats.Unconfirmed):
            activity.interrupt(self.server, shown)
        self.assertEqual(
            [p for m, p in self.server.calls if m == "turn/interrupt"],
            [dict(threadId="work", turnId="one")],
        )

    def test_worker_replacement_stale_state_and_archive_never_interrupted(self):
        shown = activity.head(self.server, self.chat)
        self.server.current = "other"
        with self.assertRaisesRegex(RuntimeError, "changed"):
            activity.interrupt(self.server, shown)
        for wrong in (
            replace(self.chat, child=True),
            replace(self.chat, direct=False),
            replace(self.chat, cwd="/wrong"),
            replace(self.chat, archived=True),
            replace(self.chat, product="Codex"),
            replace(self.chat, host="other"),
            replace(self.chat, id="unknown"),
        ):
            with self.assertRaises(RuntimeError):
                activity.interrupt(self.server, replace(shown, chat=wrong))
        self.assertFalse(any(m == "turn/interrupt" for m, _ in self.server.calls))

    def test_followed_turn_excludes_other_replies(self):
        shown = activity.head(self.server, self.chat)
        self.assertIsNone(activity.completion(self.server, shown))
        self.assertEqual(
            activity.completion(self.server, replace(shown, turn="older")), "Previously completed."
        )
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            activity.completion(self.server, replace(shown, turn="lost"))

    def test_access_control_and_cancellation(self):
        shown = activity.head(self.server, self.chat)
        restricted = policy.parse(json.dumps(dict(version=1, profile="managed", providers=["QCodex"])))
        with patch.object(policy, "current", restricted):
            with self.assertRaises(PermissionError):
                activity.board(self.server)
            with self.assertRaises(PermissionError):
                activity.interrupt(self.server, shown)
        for permission in ("agent_interrupt", "agent_reviews"):
            with self.assertRaises(policy.Invalid):
                policy.parse(
                    json.dumps(dict(version=1, profile="managed", allow=[permission], providers=["QCodex"]))
                )
        self.server.stop.set()
        with self.assertRaises(engine.Cancelled):
            activity.interrupt(self.server, shown)

    def test_spoken_work_questions(self):
        requests = [
            ("What is Astra working on?", "status", "astra"),
            ("Read me the last three failed tests.", "tests", ""),
            ("Tell the 4090 worker to continue the benchmark.", "draft", "4090 worker"),
            ("Which projects are waiting on me?", "waiting", ""),
            ("Which workers are waiting for instructions?", "waiting", ""),
            ("Which GPU workers are waiting for instructions?", "gpu_waiting", ""),
            ("Read me the G.P.U. agents awaiting input.", "gpu_waiting", ""),
            ("What GPU jobs are currently working?", "gpu_active", ""),
            ("Show all GPU workers.", "gpu", ""),
            ("Show all G P U workers.", "gpu", ""),
            ("Which GPU workers need my approval?", "gpu_waiting", ""),
            ("Tell GPU worker to wait for instructions.", "draft", "GPU worker"),
            ("Summarize the changes before I approve them.", "changes", ""),
            ("Read me the results when the job finishes.", "follow", "the job"),
            ("Stop the current task", "stop", "the current task"),
        ]
        for text, kind, subject in requests:
            value = work_query.parse(text)
            self.assertEqual((value.kind, value.target), (kind, subject))
        for question in (
            "Tell me what Astra is working on.",
            "Read me Astra’s status.",
            "Tell me what is Astra working on now?",
        ):
            self.assertEqual(work_query.parse(question), work_query.Request("status", "astra", read=True))
        self.assertEqual(work_query.parse("Who is working now?").kind, "active")
        self.assertTrue(work_query.parse(requests[1][0]).read)
        self.assertEqual(work_query.parse(requests[2][0]).draft, "continue the benchmark")
        self.assertEqual(work_query.parse("Tell me what is Astra working on").kind, "status")
        self.assertTrue(work_query.refers_to_selection("the job"))
        self.assertFalse(work_query.refers_to_selection("Astra"))
        with self.assertRaises(ValueError):
            work_query.parse("approve everything")

    def test_missed_opening_keeps_a_status_lookup_on_exact_nicknames(self):
        astra = replace(self.chat, nickname="Astra")
        other = replace(self.chat, nickname="Astral", title="Astra project")
        for phrase in (
            "While his Astra working on,",
            "What has Astra working on?",
            "What has Astra been working on?",
            "Astra is working on",
            "What is Astra working on,",
        ):
            question = work_query.parse(phrase)
            self.assertEqual(question.kind, "status")
            self.assertFalse(question.read)
            self.assertEqual(work_query.resolve(question, (astra, other)), (astra,))
        missed = work_query.parse("While his Astra working on,")
        self.assertEqual(work_query.resolve(missed, (other,)), ())
        self.assertEqual(len(work_query.resolve(missed, (astra, replace(astra, title="Other")))), 2)
        for phrase in (
            "While his Astro working on",
            "Without Astra working on",
            "Astra and Nova working on",
        ):
            self.assertFalse(work_query.resolve(work_query.parse(phrase), (astra,)))
        for r in (
            replace(missed, kind="stop"),
            replace(missed, kind="draft", draft="continue"),
            replace(missed, kind="follow"),
            replace(missed, read=True),
        ):
            self.assertFalse(work_query.resolve(r, (astra,)))

    def test_report_never_labels_a_new_turn_with_an_older_change(self):
        original = self.server.call

        def race(method, *args):
            response = original(method, *args)
            if method == "thread/items/list":
                self.server.current = "new"
            return response

        with patch.object(self.server, "call", side_effect=race):
            with self.assertRaisesRegex(RuntimeError, "latest turn changed"):
                activity.report(self.server, self.chat, "changes")
        self.server.current = "malformed\nidentifier"
        with self.assertRaisesRegex(RuntimeError, "unexpected turn list"):
            activity.head(self.server, self.chat)

    def test_ambiguous_targets_require_selection(self):
        a = replace(self.chat, title="4090 worker A", nickname="Left")
        b = replace(self.chat, title="4090 worker B", nickname="Right")
        self.assertEqual(work_query.matches("right", (a, b)), (b,))
        self.assertEqual(work_query.matches("the 4090 worker", (a, b)), (a, b))
        self.assertEqual(work_query.matches("the job", (a, b)), ())
        self.assertEqual(work_query.matches("A5tra", (self.chat,)), ())
