"""User preferences and file recovery without any GUI, microphone or network."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codi_voice import config, paths, policy, servers, settings, vocabulary


class Configuration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.root / "settings.json"
        self.enterContext(patch.object(paths, "SETTINGS", self.file))
        self.enterContext(patch.object(paths, "HOME", self.root))

    def test_absent_and_older_preferences(self):
        configured = settings.Settings()
        self.assertEqual(configured.warning, "")
        self.assertFalse(self.file.exists())
        self.assertTrue(configured.values["say"])
        configured.save({"meeting_days": 7, "microphone": "Chosen microphone"})
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.file.write_text('{"other_days":90,"microphone":"Chosen microphone"}')
        fresh = settings.Settings()
        self.assertEqual(fresh.values["other_days"], 90)
        self.assertEqual(fresh.values["microphone"], "Chosen microphone")
        self.assertFalse(fresh.warning)

    def test_damage_preserves_original_bytes_and_stops_automatic_speech(self):
        for raw in [
            b"\xf0\xf1",
            b"{bad",
            b'{"meeting_days":true}',
            b'{"other_days":4}',
            b'{"microphone":"first","microphone":""}',
            b"[" * 4000,
            b"null",
            b'{"reading":"4000"}',
            b'{"contrast":"yes"}',
            b'{"say":3}',
            b'{"push_to_talk":true,"talk_history":true,"other_days":NaN}',
            b'{"output":"\\udc00"}',
        ]:
            self.file.write_bytes(raw)
            damaged = settings.Settings()
            self.assertEqual(damaged.warning, settings.REVIEW)
            self.assertFalse(damaged.values["push_to_talk"])
            self.assertFalse(damaged.values["say"])
            self.assertFalse(damaged.values["talk_history"])
            self.assertEqual(self.file.read_bytes(), raw)
            damaged.save(dict(damaged.values, meeting_days=365))
            self.assertFalse(damaged.warning)
            [copy] = self.root.glob("settings-unreadable-*")
            self.assertEqual(copy.read_bytes(), raw)
            self.assertEqual(copy.stat().st_mode & 511, 0o600)
            self.assertEqual(settings.Settings().values["meeting_days"], 365)
            copy.unlink()

    def test_unreadable_files_never_replaced(self):
        target = self.root / "other"
        target.write_bytes(b"private")
        for kind in ("symlink", "hardlink", "fifo", "large"):
            with self.subTest(kind=kind):
                if kind == "fifo":
                    os.mkfifo(self.file)
                elif kind == "symlink":
                    self.file.symlink_to(target)
                elif kind == "hardlink":
                    os.link(target, self.file)
                else:
                    self.file.write_bytes(bytes(65537))
                old = self.file.lstat()
                blocked = settings.Settings()
                self.assertEqual(blocked.warning, settings.ACCESS)
                with self.assertRaises(ValueError):
                    blocked.save(blocked.values)
                self.assertEqual(self.file.lstat().st_ino, old.st_ino)
                self.assertEqual(target.read_bytes(), b"private")
                self.file.unlink()
        self.assertFalse(list(self.root.glob("*unreadable*")))

    def test_changed_preferences_are_left_alone(self):
        selected = settings.Settings()
        self.file.write_text('{"other_days":7}')
        with self.assertRaises(ValueError):
            selected.save(selected.values)
        self.assertEqual(json.loads(self.file.read_text()), {"other_days": 7})
        doc = config.Document(self.file, 4096)
        self.file.unlink()
        with self.assertRaises(ValueError):
            doc.save({})
        self.assertFalse(self.file.exists())

    def test_managed_and_shared_settings(self):
        self.file.write_text('{"other_days":365,"talk_history":true}')
        cfg = policy.parse('{"version":1,"profile":"managed","recording_days":7}')
        with patch.object(policy, "current", cfg):
            selected = settings.Settings()
            self.assertFalse(selected.values["talk_history"])
            selected.save(dict(selected.values, meeting_days=0, other_days=0, talk_history=True))
            self.assertFalse(selected.values["talk_history"])
            self.assertEqual(selected.values["meeting_days"], 7)
        with patch.object(policy, "current", cfg.temporary()), patch.object(config, "read") as access:
            with self.assertRaises(PermissionError):
                settings.Settings()
            with self.assertRaises(PermissionError):
                selected.save(selected.values)
            access.assert_not_called()

    def test_servers_and_dictionary_reject_blocking_paths(self):
        for name in ("servers.json", "vocabulary.json"):
            os.mkfifo(self.root / name)
        saved = servers.Machines()
        self.assertTrue(saved.error)
        with self.assertRaises(ValueError):
            saved.save(saved.current)
        words = vocabulary.Vocabulary.load()
        self.assertTrue(words.document.blocked)
        with self.assertRaises(ValueError):
            words.save()
        self.assertTrue(all(f.is_fifo() for f in self.root.iterdir()))

    def test_damaged_dictionary_is_recoverable(self):
        file = self.root / "vocabulary.json"
        file.write_text('{"projects":3}')
        words = vocabulary.Vocabulary.load()
        self.assertTrue(words.document.repair)
        words.personal = "QCodex"
        words.save()
        [copy] = self.root.glob("vocabulary-unreadable-*")
        self.assertEqual(copy.read_text(), '{"projects":3}')
        self.assertEqual(vocabulary.Vocabulary.load().personal, "QCodex")
