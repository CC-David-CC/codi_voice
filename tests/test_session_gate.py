"""The lock is per private desktop runtime and independent of GTK or speech libraries."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codi_voice import session_gate


class Modes(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root)))

    def test_relays_share_mode_but_other_mode_waits_for_last_owner(self):
        for shared in (False, True):
            a = session_gate.acquire(shared)
            b = session_gate.acquire(shared)
            self.assertFalse(os.get_inheritable(a))
            os.close(a)
            try:
                with self.assertRaises(BlockingIOError):
                    session_gate.acquire(not shared)
            finally:
                os.close(b)
            os.close(session_gate.acquire(not shared))
        self.assertFalse(any(entry.is_file() for entry in self.root.rglob("*")))

    def test_symlink_mode_is_never_opened(self):
        home = session_gate.runtime()
        home.mkdir(mode=0o700)
        (home / "personal").symlink_to(self.root, target_is_directory=True)
        for shared in (False, True):
            with self.assertRaises(OSError):
                session_gate.acquire(shared)

    def test_refuse_untrusted_target_before_locking(self):
        with patch.dict(os.environ, XDG_RUNTIME_DIR="relative-dir"), self.assertRaises(PermissionError):
            session_gate.acquire(True)
        home = session_gate.runtime()
        home.mkdir(mode=0o700)
        home.chmod(0o755)
        with self.assertRaises(PermissionError):
            session_gate.acquire(False)
