"""Scope, destination and client profile invariants. These tests never use SSH."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from codi_voice import bridge, chats, native, paths, servers
from codi_voice.workspace import Scope, directory
from tests.test_chats import row


class Registry(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        for key, value in (("HOME", self.home), ("SETTINGS", self.home / "settings.json")):
            override = patch.object(paths, key, value)
            override.start()
            self.addCleanup(override.stop)

    def test_hosts_persist_independently(self):
        store = servers.Machines()
        local = store.current
        m = servers.Machine(
            "Studio",
            "studio",
            "/home/demo",
            Scope("/home/demo/Projects", ("/work/another",), "/home/demo/Projects/example"),
        )
        store.save(m)
        self.assertEqual(servers.Machines().current, m)
        self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("password", store.path.read_text())
        with self.assertRaises(ValueError):
            store.save(replace(m, alias="other"))
        store.save(local)
        saved = servers.Machines()
        self.assertEqual(saved.current, local)
        self.assertEqual(saved.known[m.key], m)
        saved.save(remove=m.key)
        self.assertEqual(list(servers.Machines().known), ["local"])

    def test_invalid_selection_does_not_redirect(self):
        store = servers.Machines()
        original = json.dumps({"machines": [], "active": "missing"})
        store.path.write_text(original)
        store = servers.Machines()
        self.assertTrue(store.error)
        self.assertEqual(list(store.known), ["local"])
        store.save(store.current)
        self.assertFalse(servers.Machines().error)
        self.assertEqual(next(self.home.glob("servers-unreadable-*.json")).read_text(), original)

    def test_new_home_explicit_creation(self):
        with patch.object(Path, "home", return_value=self.home):
            machine = servers.Machine.local()
            self.assertEqual(machine.projects(), (False, ()))
            with self.assertRaises(ValueError):
                machine.validate(machine.scope)
            self.assertFalse(Path(machine.scope.cwd).exists())
            self.assertEqual(machine.projects(create=True), (True, ()))
            machine.validate(machine.scope)
            (self.home / "Projects" / "Example").mkdir()
            (self.home / "Projects" / "link").symlink_to(self.home)
            self.assertEqual(machine.folders(), (str(self.home / "Projects" / "Example"),))
            with self.assertRaises(ValueError):
                machine.validate(Scope(str(self.home / "Projects" / "link")))

    def test_fixed_ssh_options_and_home(self):
        for name in ("", "-p 22", "host; date", "a\nb", "test@-port", None, "a@a@d", "x/../../b"):
            with self.assertRaises(ValueError):
                servers.ssh(name, "info")
        with patch.object(servers, "query", return_value={"home": "/home/remote", "projects": []}) as query:
            remote = servers.Machine.discover("Studio", "tester@studio.local")
            cmd = servers.ssh(remote.alias, "info")
            self.assertIn("-oStrictHostKeyChecking=yes", cmd)
            self.assertIn("-oForwardAgent=no", cmd)
            self.assertIn("-oBatchMode=yes", cmd)
            self.assertEqual(cmd[-2], remote.alias)
            query.return_value = {"home": "/home/other", "projects": [], "valid": True}
            with self.assertRaises(RuntimeError):
                remote.projects()
            with self.assertRaises(ValueError):
                remote.validate(remote.scope)


class Projects(unittest.TestCase):
    def setUp(self):
        self.scope = Scope("/work/shop", ("/extra/folder with spaces",))
        self.product = "QCodex"
        self.host = "studio@/home/demo"

    def test_roots(self):
        for name in (
            "/",
            "//bad",
            "/base/../home",
            "/base/./files",
            "~",
            "relative",
            "/bad\n",
            "/a/",
            None,
        ):
            with self.assertRaises(ValueError):
                directory(name)
        self.assertEqual(self.scope.start()["runtimeWorkspaceRoots"], list(self.scope.roots))
        self.assertEqual(replace(self.scope, selected="/work/app").roots, ("/work/app",))
        self.assertEqual(self.scope.start()["approvalPolicy"], "on-request")

    def result(self, **changes):
        return {
            **dict(
                thread=row(),
                modelProvider=bridge.PROVIDERS[self.product],
                cwd=self.scope.cwd,
                approvalPolicy="on-request",
                sandbox={"type": "workspaceWrite", "writableRoots": []},
                runtimeWorkspaceRoots=list(self.scope.roots),
            ),
            **changes,
        }

    def test_new_binding_never_widens_or_crosses_accounts(self):
        b = native.Binding(self.product, self.host, self.scope)
        start = {"id": 1, "method": "thread/start", "params": {"permissions": "invalid", "cwd": "/wrong"}}
        self.assertTrue(b.request(start))
        self.assertNotIn("permissions", start["params"])
        self.assertEqual(start["params"], self.scope.start())
        self.assertIsNone(b.response({"id": 1, "method": "approval/request"}))
        self.assertEqual(b.response({"id": 1, "result": self.result()}).host, self.host)
        self.assertFalse(b.request({"id": 2, "method": "thread/start", "params": {"ephemeral": True}}))
        self.assertIsNone(b.response({"id": 2, "result": {"thread": {"ephemeral": True}}}))
        self.assertEqual(b.attached.id, "chosen")
        for overrides in (
            {"approvalPolicy": "never"},
            {"sandbox": {"type": "workspaceWrite", "writableRoots": ["/home"]}},
            {"runtimeWorkspaceRoots": [self.scope.cwd]},
            {"cwd": "/other"},
            {"modelProvider": "openai"},
        ):
            self.assertTrue(b.request(start))
            with self.assertRaises(RuntimeError):
                b.response({"id": 1, "result": self.result(**overrides)})

    def test_resume_preserves_project_and_validates_identity(self):
        chat = chats.Chat.parse(self.product, row(), host=self.host)
        b = native.Binding(self.product, self.host, self.scope, chat)
        for wrong in (
            replace(chat, child=True),
            replace(chat, archived=True),
            replace(chat, host="local"),
            replace(chat, product="Codex"),
        ):
            with self.assertRaises(ValueError):
                native.Binding(self.product, self.host, self.scope, wrong)
        req = {
            "method": "thread/resume",
            "id": 4,
            "params": {
                "cwd": "/other",
                "threadId": "wrong",
                "permissions": "invalid",
                "config": {"model": "other"},
            },
        }
        with self.assertRaises(RuntimeError):
            b.request(req)
        req["params"]["threadId"] = chat.id
        b.request(req)
        self.assertEqual(req["params"], {"threadId": chat.id})
        with self.assertRaises(RuntimeError):
            b.response({"id": 4, "result": self.result(thread=row(id="other"))})
        b.request(req)
        self.assertEqual(b.response({"id": 4, "result": self.result()}), chat)

    def test_renderer_has_separate_profile_and_no_prompt(self):
        executable = Path("/usr/bin/true")
        for product in bridge.PROVIDERS:
            args, home = native.command(product, Path("/private/ui"), self.scope.cwd, binary=executable)
            self.assertEqual(home, bridge.socket_path(product).parent.parent)
            self.assertIn("unix:///private/ui", args)
            self.assertIn("workspace-write", args)
            self.assertIn("on-request", args)
            self.assertNotIn("resume", args)
            with self.assertRaises(ValueError):
                native.command(
                    product,
                    Path("/private/ui"),
                    self.scope.cwd,
                    chats.Chat.parse(product, row(product, id="--other")),
                    binary=executable,
                )
