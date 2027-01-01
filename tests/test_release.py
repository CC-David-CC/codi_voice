"""Check the managed installer without invoking the system administrator."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codi_voice import policy
from tools import codi_admin as admin


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixture():
    return dict(
        app="codi-voice",
        target=admin.TARGET,
        format=1,
        version="0.12.0",
        files={name: dict(bytes=1, sha256=sha(b"x")) for name in admin.REQUIRED},
    )


def parse(obj):
    data = admin.canonical(obj)
    return admin.manifest(data, sha(data))


class ReleaseTests(unittest.TestCase):
    def test_valid_manifest_binds_the_whole_file(self):
        obj = fixture()
        self.assertEqual(parse(obj), obj)
        data = admin.canonical(obj)
        for wrong in (sha(b""), sha(data).upper(), "../" + sha(data), None, True, sha(data)[:12]):
            with self.subTest(digest=wrong), self.assertRaises(admin.Invalid):
                admin.manifest(data, wrong)
        for invalid in (data + b"\n", b'{"app":"other",' + data[1:], json.dumps(obj).encode()):
            with self.assertRaises(admin.Invalid):
                admin.manifest(invalid, sha(invalid))

    def test_size_version_permissions_and_inventory(self):
        for field, value in (
            ("target", "other"),
            ("app", "other"),
            ("version", "1.2.3\n"),
            ("version", "../1.2.3"),
            ("format", True),
            ("files", []),
            ("files", {}),
            ("other", 1),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(admin.Invalid):
                parse(fixture() | {field: value})
        for field, value in (
            ("bytes", -2),
            ("bytes", 0),
            ("bytes", True),
            ("bytes", 1.0),
            ("bytes", admin.MAX_SIZE),
            ("sha256", sha(b"")[:-1]),
            ("mode", "4755"),
        ):
            obj = fixture()
            obj["files"]["launch"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(admin.Invalid):
                parse(obj)
        self.assertEqual(admin.mode("launch"), 0o555)
        self.assertEqual(admin.mode("app/custom.py"), 0o444)

    def test_bad_paths_and_collisions(self):
        for name in (
            "manifest.json",
            "manifest.sig",
            "other",
            "/opt/other",
            "..",
            "python//x",
            "app/./run",
            "python/../x",
            "app\\test",
            "app/\n",
            "app/codi_voice",
            "app/codi_voice/policy.py/config",
            "python/start.pth",
            "app/__pycache__/a",
            "app/run.pyc",
            "app/line\u202etxt",
            "app/" + "z" * 241,
            "app/" + "n/" * 32 + "x",
        ):
            obj = fixture()
            obj["files"][name] = {"bytes": 0, "sha256": sha(b"")}
            with self.subTest(name=name), self.assertRaises(admin.Invalid):
                parse(obj)

    def test_open_rejects_fifo_links_and_wrong_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stream = folder / "data"
            stream.write_bytes(b"abc")
            os.mkfifo(folder / "pipe")
            os.link(stream, folder / "second")
            (folder / "link").symlink_to(stream)
            (folder / "redirect").symlink_to(folder)
            fd = os.open(folder, admin.DIRECTORY)
            try:
                for leaf in ("data", "pipe", "link", "redirect/data"):
                    with self.subTest(leaf=leaf), self.assertRaises((OSError, admin.Invalid)):
                        admin.read_small(fd, leaf, 32)
                (folder / "second").unlink()
                with self.assertRaises(admin.Invalid):
                    admin.read_small(fd, "data", 2)
                self.assertEqual(admin.read_small(fd, "data", 3), b"abc")
                for length, digest in ((4, sha(b"abc")), (3, sha(b"xyz"))):
                    with tempfile.TemporaryDirectory() as out, self.assertRaises(admin.Invalid):
                        admin.transfer(fd, "data", dict(bytes=length, sha256=digest), Path(out))
                out = folder / "dest"
                admin.transfer(fd, "data", dict(bytes=3, sha256=sha(b"abc")), out)
                self.assertEqual((out / "data").read_bytes(), b"abc")
                self.assertEqual((out / "data").stat().st_mode & 0o777, 0o444)
            finally:
                os.close(fd)

    def test_managed_bootstrap_always_requires_a_policy(self):
        with (
            patch.object(policy.sys, "_codi_release", Path("/example"), create=True),
            patch.object(policy, "load", return_value=policy.Policy()),
            patch.object(policy, "current", policy.current),
        ):
            for shared in (True, False):
                with self.assertRaises(policy.Invalid):
                    policy.initialize(shared)
