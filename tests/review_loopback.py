"""Run in check-bridge.sh only. Both outcomes use a temporary, offline workspace."""

import json
import os
import socket
import threading
import time

from codi_voice import activity, bridge, chats, paths, reviews
from codi_voice.workspace import Scope

PROMPT = "Check a tiny file in the disposable project."
PATCH = "Propose a patch for the disposable project."
READY = "Start this local review fixture."


def response(payload):
    if not payload["input"]:
        return None
    line = json.dumps(payload["input"][-1])
    if PROMPT in line:
        cmd = "touch codi-test-file.txt"
    elif PATCH in line:
        cmd = "apply_patch <<'PATCH'\n*** Begin Patch\n*** Add File: checked.txt\n+ok\n*** End Patch\nPATCH"
    else:
        return None
    return {
        "type": "function_call",
        "call_id": "call-codi-approval",
        "id": "fc-approve",
        "name": "exec_command",
        "arguments": json.dumps({"cmd": cmd}),
    }


def wait(test, timeout=18):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = test()
        if result:
            return result
        time.sleep(0.08)
    raise AssertionError("Timed out waiting for a review state.")


def check(product):
    assert str(paths.HOME) == "/home/tester" and os.getenv("CODI_QA") == "1"
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    scope = Scope.local()
    root = paths.HOME / "Projects"
    root.mkdir(exist_ok=True)
    for prompt, action in ((PROMPT, "refuse"), (PATCH, "accept"), (PROMPT, "interrupt")):
        exercise(product, scope, root, prompt, action)


def seed_thread(product, scope):
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert str(paths.HOME) == "/home/tester" and os.getenv("CODI_QA") == "1"
    with bridge.connect(product, threading.Event()) as owner:
        options = scope.start()
        # Have the synthetic server challenge even a benign file creation.
        options["approvalPolicy"] = "untrusted"
        initial = owner.call("thread/start", options)
        assert initial["approvalPolicy"] == "untrusted"
        chat = chats.Chat.parse(product, initial["thread"])
        owner.thread = chat.id
        seed = owner.call("turn/start", dict(threadId=chat.id, input=bridge.turn_input(READY, None)))
        wait(
            lambda: any(
                row["id"] == seed["turn"]["id"] and row["status"] == "completed"
                for row in owner.call("thread/turns/list", {"threadId": chat.id, "limit": 1})["data"]
            )
        )
    return chat


def exercise(product, scope, root, prompt, action):
    chat = seed_thread(product, scope)
    with bridge.connect(product, threading.Event()) as observer:
        view = chats.history(observer, chat)
        notices = []
        inbox = reviews.Inbox(lambda c, text: notices.append(text))
        try:
            job = inbox.submit(product, threading.Event(), None, view, prompt, scope)
            assert job.chat.key == chat.key
            try:
                shown = wait(lambda: inbox.pending(chat, job.turn))
            except Exception:
                print("QA notice", notices, activity.head(observer, chat))
                raise
            assert shown.supported, (shown.label, shown.details)
            subject = activity.head(observer, chat)
            assert "waitingOnApproval" in subject.chat.flags and subject.turn == job.turn
            assert not inbox.pending(chat, "old")
            assert not (root / "codi-test-file.txt").exists()
            if action == "interrupt":
                activity.interrupt(observer, subject)
                wait(lambda: not inbox.pending(chat, job.turn))
            else:
                if action == "refuse":
                    assert "touch codi-test-file.txt" in shown.details
                    assert shown.refusal in ("decline", "cancel")
                    inbox.choose(shown, shown.refusal)
                else:
                    assert not (root / "checked.txt").exists()
                    assert "checked.txt" in shown.details and "ok" in shown.details
                    inbox.choose(shown, "accept")
            try:
                inbox.choose(shown, "accept")
            except ValueError:
                pass
            else:
                raise AssertionError("Repeated or stale decision accepted")
            wait(lambda: not inbox.channels)
            if action != "interrupt":
                assert any("Decision sent once" in msg for msg in notices), notices
            assert not (root / "codi-test-file.txt").exists()
            if action == "accept":
                assert (root / "checked.txt").read_text() == "ok\n"
                assert "+1" in activity.report(observer, chat, "changes").detail
                (root / "checked.txt").unlink()
            print("Verified", product, "owned transcript", shown.label, action, "and stale refusal")
        finally:
            inbox.close()
