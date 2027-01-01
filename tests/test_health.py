"""Setup diagnostics have a closed schema. Never capture user content for support."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codi_voice import config, health, paths, policy


class Health(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for key in "DATA RECORDINGS WORK CACHE RUN SETTINGS".split():
            filename = self.root / key
            if key == "SETTINGS":
                filename = filename / "settings.json"
            self.enterContext(patch.object(paths, key, filename))
        self.enterContext(patch.object(policy, "current", policy.Policy()))

    def test_setup_checks_make_no_personal_directories_or_connections(self):
        with (
            patch("subprocess.Popen", side_effect=AssertionError) as process,
            patch("socket.socket", side_effect=AssertionError) as connection,
            patch("socket.gethostname", side_effect=AssertionError),
            patch.object(paths, "prepare", side_effect=AssertionError),
        ):
            first = health.inspect()
            process.assert_not_called()
            connection.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(first.checks["personal"], "new")
        self.assertEqual(first.checks["space"], "new")
        with (
            patch.object(policy, "current", policy.Policy().temporary()),
            patch.object(config, "read") as load,
        ):
            with self.assertRaises(PermissionError):
                health.inspect()
            load.assert_not_called()

    def test_report_contains_only_enum_values_even_after_damage(self):
        paths.prepare()
        private = "Demo-Private-Office-ZM44"
        paths.SETTINGS.write_text(json.dumps({"microphone": private}))
        (paths.DATA / "talk.json").write_text(private)
        (paths.SETTINGS.parent / "servers.json").write_text(private)
        (paths.RECORDINGS / private).mkdir()
        (paths.DATA / "meetings").mkdir()
        (paths.DATA / "meetings/projects.sqlite3").write_text(private)
        with patch.object(config, "read", wraps=config.read) as access:
            report = health.inspect()
            self.assertEqual(len(access.call_args_list), 1)
            self.assertEqual(access.call_args[0][0], paths.SETTINGS)
        text = report.text()
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(private, text)
        self.assertEqual(set(json.loads(text)), {"schema", "app", "version", "profile", "checks"})
        self.assertEqual(set(report.checks), set(health.GROUPS))
        with self.assertRaises(TypeError):
            report.checks["local"] = private
        for extra in ({"settings": private}, {"account": private}):
            with self.assertRaises(ValueError):
                health.Report("personal", dict(report.checks, **extra))
        with patch.object(paths, "SETTINGS", self.root / private / "none"):
            self.assertNotIn(private, health.inspect().text())
        paths.SETTINGS.write_text(private)
        report = health.inspect()
        self.assertEqual(report.checks["settings"], "check")
        self.assertFalse(report.passed)
        self.assertNotIn(private, report.text())

    def test_untrusted_data_directory_does_not_open_preferences(self):
        paths.prepare()
        paths.CACHE.chmod(0o775)
        with (
            patch.object(config, "read", side_effect=AssertionError),
            patch.object(health, "headroom", side_effect=AssertionError),
        ):
            report = health.inspect()
            self.assertEqual(report.checks["personal"], "check")
            self.assertEqual(report.checks["settings"], "skipped")
            self.assertEqual(report.checks["space"], "skipped")
            self.assertFalse(report.passed)
        self.assertEqual(paths.CACHE.stat().st_mode & 0o777, 0o775)

    def test_storage_buckets_never_disclose_disk_size(self):
        for amount, expected in [
            (0, "check"),
            (health.RESERVE - 1, "check"),
            (health.RESERVE, "limited"),
            (health.RESERVE + 32000 * 14400, "limited"),
            (health.RESERVE + 2 * 32000 * 14400, "ok"),
        ]:
            with patch.object(health.shutil, "disk_usage", return_value=SimpleNamespace(free=amount)):
                self.assertEqual(health.headroom(), expected)
        with patch.object(health.shutil, "disk_usage", side_effect=OSError("User's drive")):
            self.assertEqual(health.headroom(), "check")

    def test_missing_partial_and_unusable_programs(self):
        file = self.root / "engine"
        package = self.root / "model"
        self.assertEqual(health.optional(file, package), "optional")
        file.write_bytes(b"\x01")
        file.chmod(0o600)
        self.assertFalse(health.present(file, program=True))
        self.assertEqual(health.optional(file, package), "check")
        file.chmod(0o700)
        self.assertTrue(health.present(file, program=True))
        package.symlink_to(file)
        self.assertEqual(health.optional(file, package), "check")
        package.unlink()
        os.mkfifo(package)
        self.assertEqual(health.optional(file, package), "check")
        package.unlink()
        package.write_bytes(b"\x02")
        self.assertEqual(health.optional(file, package), "ok")
