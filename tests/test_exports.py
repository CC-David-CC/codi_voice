"""Local copies must contain only chosen text and leave other files alone."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codi_voice import exports, paths, policy, projects
from tests.test_evidence import meeting


def defaults(parts, numbered=False):
    return exports.render(parts, {part.name for part in parts if part.enabled}, numbered)


class Sections(unittest.TestCase):
    def test_selection_replaces_defaults_in_every_text_view(self):
        for mode in ("Meeting", "Dictate", "Talk", "Screen"):
            parts = exports.sections(mode, "other draft", [("request", "Codi", "reply")], meeting(), "one")
            self.assertEqual(defaults(parts, True), "one\n")
        self.assertEqual(exports.sections("Chats", "do not export"), [])

    def test_answers_only_by_default(self):
        trail = [("old request", "QCodex", "specific details"), ("current request", "Codi", "answer")]
        for mode in ("Screen", "Talk"):
            parts = exports.sections(mode, "new question", trail)
            self.assertEqual(defaults(parts), "answer\n")
            self.assertEqual(exports.render(parts, {"Draft"}), "new question\n")
            self.assertEqual(exports.render(parts, {"Last question"}), "current request\n")
            self.assertEqual(
                exports.render(parts, {"Earlier exchanges"}),
                "You    old request\nQCodex    specific details\n",
            )
        self.assertEqual(defaults(exports.sections("Talk", "first question")), "first question\n")

    def test_categories_use_ranges_and_labels_do_not_censor_spoken_names(self):
        doc = meeting()
        doc["memo"] = "Private. Morgan has the details."
        parts = exports.meeting(doc)
        usual = defaults(parts)
        self.assertIn("Take 1 · Microphone · 00:11 · Morgan", usual)
        self.assertNotIn("Private", usual)
        self.assertNotIn("Full transcript", usual)
        brief = exports.render(parts, {"Action items"}, True)
        self.assertIn("00:11 · Speaker 2", brief)
        self.assertIn("cameras", brief)
        for word in ("Morgan", "Private", "blue", "sign", "test.wav", "first"):
            self.assertNotIn(word, brief)
        self.assertNotIn("Morgan", exports.render(parts, {"Full transcript"}, True))
        self.assertIn("Morgan", exports.render(parts, {"Personal notes"}, True))
        doc = meeting(["We agreed on Action items for Morgan."])
        self.assertIn("for Morgan.", defaults(exports.meeting(doc), True))
        self.assertIn("Morgan (Speaker 2)", doc["text"])

    def test_plain_or_old_meeting(self):
        doc = dict(projects.blank(), memo="personal")
        self.assertFalse(defaults(exports.meeting(doc)))
        doc["text"] = "My passage"
        self.assertEqual(defaults(exports.meeting(doc)), "Full transcript\nMy passage\n")
        doc["notes"] = "Old"
        self.assertEqual(defaults(exports.meeting(doc)), "Saved notes\nOld\n")


class Destination(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "Notes.txt"

    def test_existing_symlink_and_private_files(self):
        exports.new_file(self.path, "Лекция\n📖\n")
        self.assertEqual(self.path.read_bytes(), "Лекция\n📖\n".encode())
        self.assertEqual(self.path.stat().st_mode & 511, 0o600)
        alias = self.root / "alias"
        alias.symlink_to(self.path)
        for path in (self.path, alias):
            with self.assertRaises(FileExistsError):
                exports.new_file(path, "another")
        self.assertTrue(alias.is_symlink())
        self.assertEqual(self.path.read_text(), "Лекция\n📖\n")
        folder = self.root / "store"
        folder.mkdir()
        other = self.root / "other"
        other.symlink_to(folder)
        with patch.object(paths, "DATA", folder), self.assertRaises(ValueError):
            exports.new_file(other / "recording.json", "incorrect")
        self.assertFalse(list(folder.iterdir()))
        self.assertFalse(list(self.root.glob(".*partial")))

    def test_incomplete_save_and_failure_after_rename(self):
        with patch.object(os, "fsync", side_effect=OSError), self.assertRaises(OSError):
            exports.new_file(self.path, "important")
        self.assertFalse(list(self.root.iterdir()))
        with (
            patch.object(os, "fsync", side_effect=[None, OSError]),
            self.assertRaises(exports.SavedWithWarning),
        ):
            exports.new_file(self.path, "complete")
        self.assertEqual(self.path.read_text(), "complete")

    def test_restrictions_before_and_during_publication(self):
        for active in (policy.Policy().temporary(), policy.Policy("managed", frozenset())):
            with patch.object(policy, "current", active), self.assertRaises(PermissionError):
                exports.new_file(self.path, "private")
        with (
            patch.object(policy, "require", side_effect=[None, PermissionError]),
            self.assertRaises(PermissionError),
        ):
            exports.new_file(self.path, "private")
        self.assertFalse(list(self.root.iterdir()))
