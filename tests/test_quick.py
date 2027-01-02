"""Personal microphone installer, CLI identity, and dictation safety checks."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from codi_voice import cli_keys, engine, panel, paths, policy, quick
from codi_voice.policy_schema import Policy


class FakePanel:
    def __init__(self):
        self.props = {
            "/panels": [1, 2],
            "/panels/panel-1/plugin-ids": [1, 2],
            "/panels/panel-2/plugin-ids": [3, 4, 5, 6],
            "/plugins/plugin-1": "launcher",
            "/plugins/plugin-2": "clock",
            "/plugins/plugin-3": "docklike",
            "/plugins/plugin-4": "separator",
            "/plugins/plugin-4/expand": "true",
            "/plugins/plugin-5": "codiserver-workspace-button",
            "/plugins/plugin-6": "actions",
            "/plugins/plugin-8": "unreferenced",
        }
        self.reject = False

    def __call__(self, *args):
        if args == ("-l",):
            return "\n".join(self.props)
        self.assert_prop(args[0])
        prop = args[1]
        if len(args) == 2:
            value = self.props[prop]
            if isinstance(value, list):
                return f"Value is an array with {len(value)} items:\n\n" + "\n".join(map(str, value))
            return value
        if "-r" in args:
            for name in list(self.props):
                if name == prop or name.startswith(prop + "/"):
                    del self.props[name]
            return ""
        if self.reject and prop.endswith("/items"):
            raise subprocess.CalledProcessError(1, args)
        values = [args[i + 1] for i, v in enumerate(args) if v == "-s"]
        if "int" in args:
            values = list(map(int, values))
        self.props[prop] = values if "-a" in args else values[0]
        return ""

    @staticmethod
    def assert_prop(arg):
        assert arg == "-p"


class PersonalInstaller(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "xfce4/panel"
        self.entry = self.base / panel.ITEM
        self.entry.write_text("[Desktop Entry]\nX-Codi-Voice-Quick=true\n")
        self.xfconf = FakePanel()
        self.enterContext(patch.object(panel, "query", self.xfconf))
        self.enterContext(patch.object(paths, "DATA", self.base))
        self.enterContext(patch.dict(os.environ, DISPLAY=":80", XDG_CONFIG_HOME=str(self.base)))
        self.enterContext(patch.object(panel.shutil, "which", return_value="test"))
        self.enterContext(patch.object(policy, "load", return_value=Policy()))
        self.run_panel = self.enterContext(patch.object(panel, "run", return_value="(true,)"))

    def test_once_on_dock_panel_preserves_workspace_and_order(self):
        orphan = self.root / "launcher-10"
        orphan.mkdir(parents=True)
        p = self.xfconf.props
        self.assertEqual(panel.configure(self.entry), "pinned")
        self.assertEqual(p["/panels/panel-1/plugin-ids"], [1, 2])
        self.assertEqual(p["/panels/panel-2/plugin-ids"], [3, 4, 5, 11, 6])
        self.assertEqual(p["/plugins/plugin-11/disable-tooltips"], "true")
        launcher = self.root / "launcher-11" / panel.ITEM
        self.assertIn(self.entry.as_uri(), launcher.read_text())
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o600)
        self.assertEqual(panel.configure(self.entry, True), "already present")
        self.assertEqual(self.run_panel.call_args_list.count((("xfce4-panel", "--restart"),)), 1)
        p["/panels/panel-2/plugin-ids"].remove(11)
        self.assertEqual(panel.configure(self.entry), "kept your panel preference")
        self.assertNotIn(11, p["/panels/panel-2/plugin-ids"])

    def test_opt_out_then_explicit_install(self):
        self.assertEqual(panel.configure(self.entry, False), "left unchanged")
        self.assertEqual(panel.configure(self.entry), "kept your panel preference")
        self.run_panel.assert_not_called()
        self.assertEqual(panel.configure(self.entry, True), "pinned")
        self.assertTrue((self.root / "launcher-9" / panel.ITEM).exists())

    def test_no_personal_changes_for_managed_or_absent_panel(self):
        with patch.object(policy, "load", return_value=Policy(profile="managed")):
            self.assertEqual(panel.configure(self.entry, True), "left to your administrator")
        self.run_panel.return_value = "(false,)"
        self.assertEqual(panel.configure(self.entry), "available in the applications menu")
        self.assertFalse(self.root.exists())
        self.assertFalse((self.base / "panel-mic").exists())

    def test_unexpected_arrays_leave_the_panel_alone(self):
        for raw in ("1\n1", "1\n-4", "0\nwindow", "Value is an array with 3 items:\n\n1\n2", "65536", ""):
            with (
                self.subTest(raw=raw),
                patch.object(panel, "query", return_value=raw),
                self.assertRaises(ValueError),
            ):
                panel.ids("/panels")

    def test_failed_install_leaves_original_panel(self):
        before = dict(self.xfconf.props)
        self.xfconf.reject = True
        self.assertIn("could not pin", panel.configure(self.entry))
        self.assertEqual(self.xfconf.props, before)
        self.assertFalse((self.root / "launcher-9").exists())
        self.assertFalse((self.base / "panel-mic").exists())

    def test_place_preserves_tray_and_unusual_panel_order(self):
        self.assertEqual(panel.place([1, 2], {1: "launcher", 2: "systray"}, 5), [1, 5, 2])
        self.assertEqual(panel.place([1], {1: "launcher"}, 5), [1, 5])


class TerminalControls(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(policy, "_watch", None))
        self.enterContext(patch.object(policy, "current", Policy()))
        self.session = cli_keys.Session("QCodex", 60, 61, 62, 63, 64)
        self.home = Path("/mock")
        self.enterContext(patch.object(paths, "HOME", self.home))

    def test_only_expected_releases(self):
        expected = [
            ("share/codex/versions/0.100.0/bin/codex", "Codex"),
            ("opt/qcodex-ally-pilot/v18/bin/codex", "QCodex"),
            ("opt/ksu-cli/versions/" + "a" * 64 + "/bin/codex", "QCodex"),
            ("opt/ksu-cli/versions/random/bin/codex", None),
            ("share/codex/versions/1/bin/codex-helper", None),
            ("bin/qcodex", None),
            ("opt/other/v1/bin/codex", None),
        ]
        for suffix, want in expected:
            with self.subTest(suffix=suffix):
                self.assertEqual(cli_keys.product(self.home / ".local" / suffix), want)
        self.assertIsNone(cli_keys.product(Path("/tmp/share/codex/versions/1/bin/codex")))

    def test_feature_controls_apply_separately(self):
        self.assertTrue(self.session.permitted("Enter"))
        self.assertTrue(self.session.permitted("Ctrl+C"))
        self.assertFalse(self.session.permitted("Ctrl+D"))
        for feature in ("terminal", "paste", "agent_tasks", "control", "agent_interrupt"):
            with patch.object(policy, "current", replace(Policy(), allow=Policy().allow - {feature})):
                self.assertFalse(self.session.permitted("Ctrl+C"))
                self.assertEqual(self.session.permitted("Enter"), feature == "agent_interrupt")
        for cfg in (replace(Policy(), providers=("Codex",)), Policy().temporary()):
            with patch.object(policy, "current", cfg):
                self.assertFalse(self.session.permitted("Enter"))

    def test_malformed_or_missing_process_is_plain_paste(self):
        for owner, app in (("", "Xfce4-terminal"), ("42", "WordCraft"), ("not-a-pid", "Xfce4-terminal")):
            with patch.object(cli_keys.Process, "read") as read:
                self.assertIsNone(cli_keys.foreground(SimpleNamespace(owner=owner, app=app)))
                read.assert_not_called()
        with patch.object(cli_keys.Process, "read", side_effect=PermissionError()):
            self.assertIsNone(cli_keys.foreground(SimpleNamespace(owner="456", app="Xfce4-terminal")))

    def test_local_pipeline_requires_unique_tab_and_foreground_raw_pty(self):
        # A shell owns the VTE window. The signed launcher and native CLI
        # share its foreground group. No real terminal state is touched.
        process = cli_keys.Process
        target = SimpleNamespace(xid=812, owner="10", app="Xfce4-terminal")
        cli = process(41, 40, 40, 20, 100, 40, 41)
        shell = process(20, 10, 20, 20, 100, 40, 20)
        wrapper = process(40, 20, 40, 20, 100, 40, 40)
        terminal = process(10, 1, 10, 10, 0, 0, 10)
        by_pid = {i.pid: i for i in (terminal, shell, wrapper, cli)}
        links = {
            10: "/usr/bin/xfce4-terminal",
            40: "/usr/bin/bash",
            41: "/mock/.local/opt/qcodex-ally-pilot/v4/bin/codex",
        }
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for i in by_pid:
                root = base / str(i)
                root.mkdir()
                if i in links:
                    (root / "exe").symlink_to(links[i])
            (base / "20/environ").write_bytes(b"WINDOWID=812\0")
            children = {10: [shell], 40: [cli], 41: []}
            with (
                patch.object(process, "root", property(lambda p: base / str(p.pid))),
                patch.object(process, "read", side_effect=by_pid.__getitem__),
                patch.object(process, "children", lambda proc: children.get(proc.pid, [])),
                patch.object(process, "interactive", return_value=True) as raw,
            ):
                self.assertEqual(
                    cli_keys.foreground(target), cli_keys.Session("QCodex", 41, 41, 100, 40, 10)
                )
                raw.return_value = False
                self.assertIsNone(cli_keys.foreground(target))
                raw.return_value = True
                for value in (replace(cli, tty=101), replace(cli, foreground=50), replace(cli, session=1)):
                    children[40] = [value]
                    self.assertIsNone(cli_keys.foreground(target))
                children[40] = [cli]
                children[10] = [shell, shell]
                self.assertIsNone(cli_keys.foreground(target))
                children[10] = [shell]
                target.xid = 81
                self.assertIsNone(cli_keys.foreground(target))
                target.xid = 812
                children[40] = [cli, cli]
                self.assertIsNone(cli_keys.foreground(target))


class OneTake(unittest.TestCase):
    def setUp(self):
        self.opts = dict(
            microphone="mic", output="sink", cpu=False, quick=True, other_days=12, partial=False
        )
        self.words = Mock()
        self.words.prompt.return_value = "QCodex"
        self.words.apply.side_effect = lambda txt: txt
        self.enterContext(patch.object(policy, "_watch", None))
        self.enterContext(patch.object(policy, "current", Policy()))

    def test_forbidden_microphone_never_opens(self):
        for cfg in (replace(Policy(), allow=frozenset()), Policy().temporary()):
            with (
                patch.object(policy, "current", cfg),
                patch.object(quick.audio, "inputs") as device,
                self.assertRaises((PermissionError, RuntimeError)),
            ):
                quick.Take(self.opts, self.words).run(Mock(), Mock(), Mock(), Mock())
            device.assert_not_called()

    def test_one_take_respects_retention_and_vocabulary(self):
        take = quick.Take(self.opts, self.words)
        self.opts["other_days"] = 1
        transcribing = Mock()
        with (
            patch.object(quick.audio, "inputs", return_value=["mic"]) as inputs,
            patch.object(quick.audio, "new_recording", return_value="folder") as saved,
            patch.object(quick.audio, "capture", return_value=["audio.wav"]) as capture,
            patch.object(quick.audio, "recognize", return_value="  New draft  ") as recognize,
        ):
            self.assertEqual(take.run(Mock(), Mock(), transcribing, Mock()), "New draft")
            inputs.assert_called_once()
            self.assertEqual(inputs.call_args.args, (False, "mic", "sink"))
            saved.assert_called_once_with("Dictate", 12)
            self.assertIs(capture.call_args.kwargs["controls"].guard, take.guard)
            self.assertEqual(recognize.call_args.kwargs["prompt"], "QCodex")
            transcribing.assert_called_once()
            self.words.apply.assert_called_once_with("New draft")

    def test_lock_or_cancel_after_capture_never_recognizes(self):
        for reason in ("lock", "cancel"):
            with self.subTest(reason=reason):
                take = quick.Take(self.opts, self.words)
                take.guard = Mock()
                take.guard.expired.side_effect = [False, reason == "lock"]
                with (
                    patch.object(quick.audio, "inputs"),
                    patch.object(quick.audio, "new_recording"),
                    patch.object(quick.audio, "capture"),
                    patch.object(quick.audio, "recognize") as recognize,
                    self.assertRaises(engine.Cancelled),
                ):
                    take.run(Mock(), Mock(), take.stop.set if reason == "cancel" else Mock(), Mock())
                recognize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
