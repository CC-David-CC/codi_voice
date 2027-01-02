"""Exercise saved and running conversations in an isolated disposable profile."""

from __future__ import annotations

import json
import os
import threading
import time
from unittest.mock import patch

from codi_voice import activity, chats, paths
from codi_voice.bridge import connect
from codi_voice.workspace import Scope

HOLD = "Please wait for the local test to finish."
entered = threading.Event()
release = threading.Event()


def delay_one_turn(payload):
    if HOLD in json.dumps(payload.get("input")) and not entered.is_set():
        entered.set()
        assert release.wait(timeout=20), "timeout waiting for the active turn test"


def saved(product, requests):
    assert os.environ.get("CODI_QA") == "1" and os.environ.get("HOME") == "/home/tester"
    entered.clear()
    release.clear()
    token = threading.Event()
    root = paths.HOME / "Projects"
    one = root / "Aurora"
    other = paths.HOME / "Other"
    one.mkdir(parents=True, exist_ok=True)
    other.mkdir(exist_ok=True)
    scope = Scope(str(root), (str(other),))
    initial = "Remember the sun and moon for the Aurora demo."
    followup = "Which words were we using?"
    update = "Also include the stars."
    with connect(product, token) as s:
        assert not chats.list_chats(s).chats
        receipt = chats.submit(s, None, initial, scope=scope)
        assert receipt.chat.cwd == str(root)
        assert not receipt.steered and s.turn is None

    def wait_read(s, turn, active=False):
        for _ in range(90):
            page = chats.list_chats(s, only=receipt.chat.id)
            if page.chats:
                view = chats.history(s, page.chats[0])
                if view.active == active and (
                    active or view.last_id == turn and view.last_state == "completed"
                ):
                    return view
            time.sleep(0.08)
        raise AssertionError("chat did not reach the expected state")

    with connect(product, token) as s:
        first = wait_read(s, receipt.turn)
        assert not chats.list_chats(s, cwd=str(one)).chats
        assert chats.list_chats(s, cwd=str(root)).chats[0].id == receipt.chat.id
        print("Verified", product, "all projects with explicit additional root and single project filter")
        assert first.messages[0].text == initial and first.answer == "Test response from a local fixture."
        first_head = activity.head(s, first.chat)
        s.call("thread/name/set", {"threadId": receipt.chat.id, "name": "Aurora local demo"})
        assert chats.list_chats(s, search="Aurora").chats[0].id == receipt.chat.id
        assert not chats.list_chats(s, search="nonexistent chat title").chats
        second = chats.submit(s, first, followup)
        assert second.turn != receipt.turn and second.chat.id == receipt.chat.id and s.turn is None
    with connect(product, token) as s:
        view = wait_read(s, second.turn)
        assert [m.text for m in view.messages if m.author == "You"] == [initial, followup]
        assert initial in json.dumps(requests[-1]["input"])
        assert followup in json.dumps(requests[-1]["input"])
        last = chats.history(s, view.chat, limit=1)
        assert len(last.messages) == 2 and last.cursor
        earlier = chats.history(s, view.chat, limit=1, cursor=last.cursor)
        assert last.prepend(earlier).messages == view.messages
        with patch.object(activity, "FOLLOW_PAGE", 1):
            assert activity.completion(s, first_head) == first.answer
        print("Verified", product, "specific earlier reply after disconnect and pagination")
        try:
            chats.submit(s, first, "A stale message must never arrive.")
        except RuntimeError as exc:
            assert "different turn" in str(exc)
        else:
            raise AssertionError("sent a stale draft")
        assert not any("stale message" in json.dumps(r.get("input")) for r in requests)
        print("Verified", product, "save, search, resume, pagination and stale-turn rejection")
        pending = chats.submit(s, view, HOLD)
    assert entered.wait(timeout=6)
    with connect(product, token) as s:
        try:
            active = wait_read(s, pending.turn, active=True)
            print(
                "Active chat state",
                active.chat.state,
                active.last_state,
                active.chat.direct,
                active.blocked,
            )
            assert not active.blocked and active.last_id == pending.turn
            steered = chats.submit(s, active, update)
            assert steered.steered and steered.turn == pending.turn and s.turn is None
        finally:
            release.set()
    with connect(product, token) as s:
        finished = wait_read(s, pending.turn)
        assert update in json.dumps(requests[-1]["input"])
        assert any(update == m.text for m in finished.messages)
        print("Verified", product, "active turn steering and completion after disconnect")
        assert activity.report(s, finished.chat, "status").head.state == "completed"
        assert "No recorded" in activity.report(s, finished.chat, "changes").detail
        assert "No failed" in activity.report(s, finished.chat, "tests").detail
        entered.clear()
        release.clear()
        job = chats.submit(s, finished, HOLD)
    assert entered.wait(timeout=7)
    with connect(product, token) as s:
        try:
            current = wait_read(s, job.turn, active=True)
            page = activity.board(s)
            assert current.chat.key in [c.key for c in page.select("active")]
            shown = activity.head(s, current.chat)
            assert shown.can_stop and shown.turn == job.turn
            assert activity.completion(s, shown) is None
            activity.interrupt(s, shown)
            for _ in range(80):
                if activity.head(s, shown.chat).state == "interrupted":
                    break
                time.sleep(0.08)
            else:
                raise AssertionError("Turn did not stop")
            assert "stopped" in activity.completion(s, shown)
            try:
                activity.interrupt(s, shown)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Retried a stale interruption")
            print("Verified", product, "job list, exact interruption, follow and stale request rejection")
        finally:
            release.set()
        s.call("thread/archive", {"threadId": receipt.chat.id})
        archived = chats.list_chats(s, archived=True)
        assert len(archived.chats) == 1 and archived.chats[0].id == receipt.chat.id
        past = chats.history(s, archived.chats[0])
        assert past.blocked and past.answer == finished.answer
        assert not chats.list_chats(s).chats
        print("Verified", product, "read-only archived history")
