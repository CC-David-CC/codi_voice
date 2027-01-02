"""A local draft requires an explicit destination and one current source."""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codi_voice import audio, bookmark_names, chats, paths, policy, projects, quotation, research, servers
from tests.test_backup import populate, take
from tests.test_policy import make


class Passage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "RECORDINGS", paths.private(self.root / "audio")))
        self.store = projects.Store(self.root / "db")
        self.key, self.doc = populate(self.store)
        self.hit = next(x for x in research.search(self.store, "cameras").hits if not x.mark)

    def test_revoke_after_audio_changes_project_edit_and_deletion(self):
        hit = self.hit
        quotation.check(self.store, hit)
        self.assertEqual(quotation.excerpt(hit), "I will bring the cameras on Friday.")
        self.store.save(self.key, dict(self.doc, memo="Changed"))
        with self.assertRaises(ValueError):
            quotation.check(self.store, hit)
        hit = next(x for x in research.search(self.store, "cameras").hits if not x.mark)
        os.utime(hit.resolve(), ns=(88, 101))
        with self.assertRaises(ValueError):
            quotation.check(self.store, hit)
        key = self.store.new("text only")
        self.store.save(key, dict(projects.blank(), text="No WAV for this quote"))
        [line] = research.search(self.store, "No WAV").hits
        quotation.check(self.store, line)
        self.store.forget(key)
        with self.assertRaises(ValueError):
            quotation.check(self.store, line)

    def test_bookmark_before_transcription_only_offers_its_caption(self):
        key = self.store.new("Secret title")
        tracks = take(self.store, key, {audio.MIC: b"\x02\x05"})
        folder = tracks[audio.MIC].parent
        first = bookmark_names.read(folder)[0][0]
        bookmark_names.rename(folder, first, "Network research")
        [hit] = research.search(self.store, "Network research").hits
        quotation.check(self.store, hit)
        self.assertEqual(quotation.excerpt(hit), "Network research")
        bookmark_names.rename(folder, hit.mark, "Edited")
        self.assertTrue(hit.resolve())
        with self.assertRaises(ValueError):
            quotation.check(self.store, hit)
        self.assertFalse(quotation.excerpt(None))

    def test_one_quoted_line_without_private_fields_or_control_characters(self):
        value = quotation.prepare(quotation.excerpt(self.hit))
        self.assertEqual(json.loads(value.splitlines()[-1]), self.hit.quote)
        for field in (self.doc["memo"], self.hit.title, self.hit.speaker, str(self.root), self.hit.uid):
            self.assertNotIn(field, value)
        value = quotation.prepare('Line\n“Two”\r\x1b "quote"\t\u202e三', bookmark=True)
        self.assertEqual(value.splitlines()[0], "Bookmark name (reference only)")
        self.assertEqual(json.loads(value.splitlines()[1]), 'Line “Two” "quote" 三')
        self.assertFalse(quotation.prepare("\r\n\x1b\t"))

    def test_separate_administrator_choice(self):
        no = policy.parse(make(providers=["Codex"], allow=["agent_tasks"]))
        yes = policy.parse(make(providers=["Codex"], allow=["agent_tasks", "share_passage"]))
        for cfg in [no, yes.temporary()]:
            with patch.object(policy, "current", cfg):
                self.assertFalse(quotation.allowed())
                with self.assertRaises(PermissionError):
                    quotation.check(self.store, self.hit)
        with patch.object(policy, "current", yes):
            quotation.check(self.store, self.hit)

    def test_destination_bound_to_machine_thread_and_prompt(self):
        computer = servers.Machine.local()
        chat = chats.Chat("QCodex", "thread", "Course", computer.scope.cwd, "Model", "idle")
        page = chats.History(chat, (), None, "job", "completed")
        p = SimpleNamespace(
            owner=SimpleNamespace(busy=False, closing=False, mode="Chats"),
            product=chat.product,
            view=page,
            key=chat.key,
            machine=computer,
            machines=SimpleNamespace(error=False),
            request=lambda: None,
            native_prompt=lambda: False,
            archived=False,
            sending=False,
            waiting=None,
            terminals=SimpleNamespace(enabled=False, current=None),
        )

        def capture():
            return quotation.Target.capture(p)

        base = capture()
        self.assertEqual(base.key, chat.key)
        for changed in [
            dict(child=True),
            dict(direct=False),
            dict(host="remote"),
            dict(product="Codex"),
            dict(flags=("waitingOnApproval",)),
            dict(archived=True),
        ]:
            p.view = replace(page, chat=replace(chat, **changed))
            self.assertIsNone(capture())
        p.view = replace(page, last_id="job-2")
        self.assertNotEqual(capture(), base)
        p.view = page
        prompt = 0
        p.terminals.current = SimpleNamespace(
            key=p.key,
            ended=False,
            link=SimpleNamespace(closed=False, binding=SimpleNamespace(input_version=lambda: prompt)),
        )
        first = capture()
        self.assertIsNotNone(first)
        prompt = None
        self.assertIsNone(capture())
        prompt = 2
        self.assertNotEqual(first, capture())
