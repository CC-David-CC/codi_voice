"""Deterministic voice editing, private spellings, device failures and draft boundaries."""

from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import dictation, engine, insertion, partial, paths, policy
from codi_voice.vocabulary import Vocabulary, corrections, terms


class Words(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(paths, "SETTINGS", root / "settings.json"))
        self.file = root / "vocabulary.json"

    def test_priority_and_literal_spelling(self):
        words = Vocabulary(
            personal="TeamTop = team top\nC++ = c plus plus\nDesk = the desk",
            projects={"One": "ProjectTop = team top\nApp.Desk = app desk"},
            active="One",
        )
        self.assertEqual(
            words.apply("Team Top, c plus plus! app desk. Deskette."),
            "ProjectTop, C++! App.Desk. Deskette.",
        )
        self.assertTrue(words.prompt().startswith("ProjectTop, App.Desk"))
        words.save()
        self.assertEqual(words, Vocabulary.load())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(Vocabulary(personal="Anna = Lou\nBeta = Anna2").apply("Lou Anna2"), "Anna Beta")

    def test_invalid_or_ambiguous_dictionary(self):
        for value in ("A = b |", "x = y\nz = y", "x\nx", "x =", "x = \x00", "x" * 73, " ", "==="):
            if value == " ":
                self.assertEqual(terms(value), {})
            else:
                with self.assertRaises(ValueError):
                    terms(value)
        self.file.write_text('{"projects":[]}')
        self.assertEqual(Vocabulary.load(), Vocabulary())

    def test_suggestions_require_review_and_do_not_store_full_text(self):
        words = Vocabulary(learn=True)
        for count in range(2):
            words.observe(
                "Submit the spec to Solid Craft tomorrow.", "Submit the spec to SolidCraft tomorrow."
            )
            self.assertEqual(len(words.suggestions()), count)
        self.assertNotIn("tomorrow", self.file.read_text())
        self.assertEqual(words.apply("Solid Craft"), "Solid Craft")
        words.active = "Development"
        self.assertEqual(words.suggestions(), [])
        words.active = ""
        words.accept(words.suggestions())
        self.assertEqual(words.apply("solid craft"), "SolidCraft")
        self.assertEqual(words.suggestions(), [])
        words.observe("Read wet.", "Read white.")
        words.learn = False
        words.save()
        self.assertNotIn("wet", self.file.read_text())
        self.assertFalse(Vocabulary.load().candidates)
        self.assertEqual(corrections("123456", "123458"), [])
        self.assertEqual(corrections("Here", "Here are new words"), [])

    def test_denied_dictionary_cannot_influence_a_draft(self):
        words = Vocabulary(active="Development", learn=True)
        with patch.object(policy, "current", policy.Policy("managed", frozenset({"microphone"}))):
            self.assertEqual(words.apply("word craft"), "word craft")
            self.assertEqual(words.prompt(), "")
            words.observe("White", "Black")
            self.assertFalse(self.file.exists())
            self.assertEqual(Vocabulary.load().projects, {})
            with self.assertRaises(PermissionError):
                words.save()
            with self.assertRaises(PermissionError):
                engine.transcribe(9, threading.Event(), prompt="do not use")

    def test_hints_bounded_and_private_during_fallback(self):
        words = Vocabulary(personal="\n".join(f"Résumé{n}" for n in range(120)))
        prompt = words.prompt()
        self.assertLessEqual(len(prompt.encode()), 480)
        p1, p2 = Mock(returncode=8), Mock(returncode=0)
        p1.poll.return_value = 8
        p2.poll.return_value = 0
        p1.communicate.side_effect = [subprocess.TimeoutExpired("whisper", 0.25), ("", None)]
        p2.communicate.return_value = ("hello", None)
        with patch.object(engine.sp, "Popen", side_effect=(p1, p2)) as launch:
            self.assertEqual(engine.transcribe(8, threading.Event(), prompt=prompt), "hello")
            for call in launch.call_args_list:
                self.assertEqual(call.args[0], [paths.WHISPER, "@/proc/self/fd/0"])
                self.assertEqual(call.kwargs["pass_fds"], (8,))
            self.assertIn(prompt, p1.communicate.call_args_list[0].args[0])
            self.assertFalse(p1.communicate.call_args_list[1].args)
            self.assertIn("-ng\n", p2.communicate.call_args.args[0])
            self.assertIn("/proc/self/fd/8", p2.communicate.call_args.args[0])
            with self.assertRaises(ValueError):
                engine.transcribe(8, threading.Event(), prompt="first\nsecond")


class Edits(unittest.TestCase):
    def setUp(self):
        self.draft = dictation.Draft()
        self.terms = Vocabulary()

    def accept(self, source, style="natural", current="", commands=True):
        return self.draft.accept(current, source, style, self.terms, commands).text

    def test_numbers(self):
        for heard, result in (
            ("zero seven six.", "076"),
            ("Zero, one, four.", "014"),
            ("Twenty-six.", "26"),
            ("negative 000.81", "-000.81"),
            ("two thousand three hundred and forty-two point five six.", "2342.56"),
            ("Three hundred and five.", "305"),
            ("102,521.", "102521"),
            ("point seven", "0.7"),
        ):
            self.assertEqual(self.accept(heard, "number"), result)
        self.assertEqual(self.accept("Zero then four.", "number"), "Zero then four.")

    def test_technical(self):
        for style, source, value in (
            ("code", "Project underscore ID dot value.", "project_id.value"),
            ("file", "Meeting notes dot P D F.", "meeting_notes.pdf"),
            ("file", "MeetingNotes.pdf.", "meeting_notes.pdf"),
            (
                "url",
                "H T T P S colon slash slash Example dot org slash Class dash A.",
                "https://example.org/Class-A",
            ),
            ("url", "HTTP://example.org", "http://example.org"),
        ):
            self.assertEqual(self.accept(source, style), value)
        self.assertEqual(self.accept("Example dot org."), "Example dot org.")

    def test_punctuation(self):
        item = "hello comma Alex period new paragraph see you soon exclamation mark."
        self.assertEqual(self.accept(item, "punctuation"), "Hello, Alex.\n\nSee you soon!")
        self.assertEqual(
            self.accept("Hello, Alex. New paragraph. See you soon!", "punctuation"),
            "Hello, Alex.\n\nSee you soon!",
        )
        self.assertEqual(self.accept("Next.", "natural", "abc\n\n"), "abc\n\nNext.")
        self.assertEqual(self.accept("Codi, new line.", current="Hello"), "Hello\n")

    def test_one_reversible_edit(self):
        old = "The blue is blueberry blue."
        new = self.accept("Codi, replace blue with green.", current=old)
        self.assertEqual(new, "The blue is blueberry green.")
        self.assertEqual(self.accept("Codi, scratch that.", current=new), old)
        self.assertFalse(self.draft.can_undo(old))
        self.assertEqual(self.accept("Codi, replace blue with cyan.", current="blueberries"), "blueberries")
        self.assertEqual(
            self.accept("Codi, replace blue with green.", current=old, commands=False),
            old + " Codi, replace blue with green.",
        )
        self.assertFalse(self.draft.undo("edited since").changed)
        self.assertEqual(self.accept("Codi, send to server.", current=old), old + " Codi, send to server.")

    def test_candidates_once_per_confirmed_take(self):
        self.terms.observe = Mock()
        self.accept("Code it.")
        self.draft.observe(self.terms, "Codi.")
        self.draft.observe(self.terms, "Codi.")
        self.terms.observe.assert_called_once_with("Code it.", "Codi.")
        self.accept("Next take.")
        self.terms.active = "Development"
        self.draft.observe(self.terms, "Next step.")
        self.assertEqual(self.terms.observe.call_count, 1)

    def test_undo_lifetime(self):
        item = insertion.Paste(None, "test", 0)
        with patch.object(insertion.time, "monotonic", side_effect=[89.9, 90]):
            self.assertTrue(item.fresh())
            self.assertFalse(item.fresh())


class Partials(unittest.TestCase):
    def test_audio_descriptor(self):
        def probe(fd, stop, *, cpu, quick, prompt):
            with os.fdopen(os.dup(fd), "rb") as stream, wave.open(stream, "rb") as wav:
                self.assertEqual(wav.getnframes(), 8000)
                self.assertTrue(cpu and quick)
                self.assertEqual(prompt, "hint")
            return "partial"

        with patch.object(engine, "transcribe", side_effect=probe):
            self.assertEqual(
                partial.decode(b"\x00\x07" * 8000, threading.Event(), cpu=True, prompt="hint"), "partial"
            )

    def test_quit_cancels_and_suppresses_stale_text(self):
        entered = threading.Event()
        delivered = []

        def wait(pcm, stop, **_):
            entered.set()
            stop.wait(2)
            return "stale"

        with (
            patch.object(partial, "decode", side_effect=wait),
            patch.object(partial.audio, "level", return_value=0.1),
            partial.Preview(delivered.append) as view,
        ):
            view.feed(b"\x00\x12" * view.limit)
            self.assertTrue(entered.wait(2))
            self.assertEqual(len(view.pcm), view.limit)
        self.assertFalse(delivered)
        self.assertFalse(view.worker.is_alive())
        self.assertFalse(view.pcm)

    def test_shared_cannot_start_a_preview(self):
        with (
            patch.object(policy, "current", policy.Policy().temporary()),
            self.assertRaises(PermissionError),
            partial.Preview(lambda _: None),
        ):
            self.fail("Shared should reject the personal preview")
