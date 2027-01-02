"""Exercise deployment rules before any audio process, browser or assistant starts."""

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from codi_voice import __main__, audio, bridge, chats, native, paths, policy, projects, servers


def make(**fields):
    return json.dumps({"version": 1, "profile": "managed", **fields})


class PolicyTests(unittest.TestCase):
    def test_changed_policy_stays_closed_if_reinstated(self):
        cfg = policy.parse(make(providers=["Codex"], allow=["microphone"], audit=True))
        with (
            patch.object(policy, "_watch", None),
            patch.object(policy, "current", cfg),
            patch.object(policy, "load", return_value=cfg) as load,
            patch.object(policy.syslog, "syslog") as sink,
        ):
            policy.observe(cfg)
            policy.require("microphone")
            wire = Mock()
            session = bridge.Session(wire, "Codex", threading.Event())
            session.send({"id": 1})
            wire.send.assert_called_once()
            wire.reset_mock()
            load.return_value = policy.Policy()
            with self.assertRaisesRegex(PermissionError, "policy changed"):
                session.send({"id": 2})
            wire.send.assert_not_called()
            load.return_value = cfg
            self.assertFalse(policy.fresh(force=True))
            self.assertFalse(policy.allowed("microphone"))
            with self.assertRaises(PermissionError):
                policy.require_provider("Codex")
            with self.assertRaises(PermissionError):
                audio.new_recording("Meeting")
            with self.assertRaises(PermissionError):
                servers.ssh("studio", "info")
            sink.assert_called_once()
            self.assertEqual(
                sink.call_args.args[1], "codi-voice profile=managed event=policy_changed category=app"
            )

    def test_change_or_read_error_blocks_each_session(self):
        launch = policy.parse(make(allow=["microphone"], recording_days=1))
        for new in [
            policy.Policy(),
            policy.parse(make(allow=["microphone"], recording_days=7)),
            policy.Invalid("missing"),
            PermissionError("unavailable"),
        ]:
            with (
                self.subTest(new=new),
                patch.object(policy, "_watch", None),
                patch.object(policy, "load", side_effect=[launch, new]),
            ):
                policy.observe(launch)
                self.assertTrue(policy.fresh(force=True))
                self.assertFalse(policy.fresh(force=True))
                self.assertFalse(policy.fresh())

    def test_policy_monitor_in_personal_and_temporary_sessions(self):
        for temporary in (False, True):
            with (
                self.subTest(temporary=temporary),
                patch.object(policy, "_watch", None),
                patch.object(policy, "current", policy.current),
                patch.object(policy, "load", return_value=policy.Policy()) as load,
            ):
                launch = policy.initialize(shared=temporary)
                policy.observe(launch)
                self.assertEqual(policy.current.shared, temporary)
                self.assertTrue(policy.fresh(force=True))
                load.return_value = policy.parse(make(profile="shared", allow=["microphone"]))
                self.assertFalse(policy.fresh(force=True))

    def test_default_and_narrowing(self):
        standard = policy.Policy()
        self.assertTrue(standard.permits_host("demo"))
        self.assertEqual(standard.providers, ("QCodex", "Codex"))
        temporary = standard.temporary()
        self.assertTrue(temporary.shared)
        self.assertEqual(temporary.allow, {"microphone"})
        self.assertFalse(temporary.providers)
        self.assertFalse(temporary.permits_host("demo"))
        locked = policy.parse(make())
        self.assertFalse(locked.allow)
        self.assertFalse(locked.temporary().allow)

    def test_bad_configuration_never_falls_back(self):
        for sample in (
            "",
            "null",
            "{}",
            "[]",
            "{",
            '{"version":1,"profile":"shared","profile":"managed"}',
            make(profile="personal"),
            make(profile="SHARED"),
            make(version=True),
            make(version=2),
            make(allow=["typo"]),
            make(audit=1),
            make(extra=True),
            make(allow="microphone"),
            make(providers=["Unknown"]),
            make(providers=["Codex", "Codex"]),
            make(providers=["Codex"], ssh_hosts=["--bad"]),
            make(ssh_hosts=["test"]),
            make(allow=["terminal"]),
            make(allow=["share_passage"], providers=["Codex"]),
            make(allow=["share_image", "agent_tasks"], providers=["Codex"]),
            make(allow=["control"]),
            make(allow=["hands_free"]),
            make(allow=["computer_audio"]),
            make(profile="shared", providers=["Codex"]),
            make(profile="shared", recording_days=0),
            make(allow=["global_shortcut"]),
            make(allow=["learn_words"]),
            make(allow=["undo_paste"]),
            make(recording_days=2),
            make(recording_days=False),
            make(recording_days=None),
            make(allow=["files", "files"]),
            make(version=1.0),
            b"\xff",
            make() + " " * policy.MAX_POLICY,
        ):
            with self.subTest(sample=sample[:76]), self.assertRaises(policy.Invalid):
                policy.parse(sample)

    def test_trusted_system_file_and_ownership(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "codi-voice"
            f = folder / "policy.json"

            def load():
                return policy.load(f, owner=os.getuid())

            self.assertEqual(load().profile, "personal")
            folder.mkdir(mode=0o700)
            with self.assertRaises(policy.Invalid):
                load()
            f.write_text(make(allow=["microphone"]))
            f.chmod(0o644)
            self.assertTrue(load().managed)
            with self.assertRaises(policy.Invalid):
                policy.load(f, owner=os.getuid() + 1)
            for path in (folder, f):
                before = path.stat().st_mode
                path.chmod(before | 0o020)
                with self.assertRaises(policy.Invalid):
                    load()
                path.chmod(before)
            other = f.with_name("other")
            f.rename(other)
            f.symlink_to(other)
            with self.assertRaises(policy.Invalid):
                load()
            f.unlink()
            os.mkfifo(f)
            with self.assertRaises(policy.Invalid):
                load()
            f.unlink()
            folder.rename(folder.with_name("actual"))
            folder.symlink_to(folder.with_name("actual"))
            with self.assertRaises(policy.Invalid):
                load()

    def test_approved_hosts_only(self):
        cfg = policy.parse(make(providers=["Codex"], ssh_hosts=["studio"]))
        with patch.object(policy, "current", cfg):
            self.assertEqual(servers.ssh("studio", "info")[-2], "studio")
            for alias in ("admin@studio", "studio2", "STUDIO", "studio.local"):
                with self.assertRaises(PermissionError):
                    servers.ssh(alias, "info")
            with self.assertRaises(PermissionError):
                bridge.endpoint("QCodex", threading.Event(), start=True)

    def test_reading_is_distinct_from_tasks(self):
        cfg = policy.parse(make(providers=["Codex"]))
        session = bridge.Session(Mock(), "Codex", threading.Event())
        with patch.object(policy, "current", cfg):
            policy.require_provider("Codex")
            with self.assertRaises(PermissionError):
                session.ask("Example", None)
            with self.assertRaises(PermissionError):
                chats.submit(session, None, "Example")
            with self.assertRaises(PermissionError):
                native.TerminalLink(Mock(), None, None, threading.Event(), Mock())
            session.ws.send.assert_not_called()
        cfg = policy.parse(make(providers=["Codex"], allow=["agent_tasks", "screen"]))
        with patch.object(policy, "current", cfg), self.assertRaises(PermissionError):
            session.ask("Example", b"photo")
        session.ws.send.assert_not_called()

    def test_locked_audio_without_device_access(self):
        with patch.object(policy, "current", policy.parse(make())), patch("subprocess.Popen") as spawn:
            for action in (
                lambda: audio.inputs(False),
                lambda: audio.short_take(None, None, None, None),
                lambda: audio.capture(None, {}, None, None, None),
                lambda: projects.import_audio(Path("missing"), 0, None),
            ):
                with self.assertRaises(PermissionError):
                    action()
            spawn.assert_not_called()
        with patch.object(policy, "current", policy.Policy().temporary()):
            with self.assertRaises(PermissionError):
                audio.new_recording("Meeting")
            with self.assertRaises(PermissionError):
                audio.inputs(True)
            with (
                patch("subprocess.check_output", return_value="speakers.monitor"),
                self.assertRaises(RuntimeError),
            ):
                audio.inputs(False)
            with self.assertRaises(PermissionError):
                audio.capture(Path("test"), {audio.MIC: "mic"}, None, None, None)

    def test_retention_is_fixed_only_for_new_data(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(paths, "RECORDINGS", Path(temp)):
            old = audio.new_recording("Dictate")
            with patch.object(
                policy, "current", policy.parse(make(allow=["microphone"], recording_days=7))
            ):
                new = audio.new_recording("Meeting", 0)
                self.assertEqual(audio.archive.metadata(new)["days"], 7)
                self.assertEqual(audio.archive.metadata(old)["days"], 0)

    def test_events_are_categorical_and_optional(self):
        with patch.object(policy.syslog, "syslog") as sink:
            policy.audit("prompt", "Codex")
            sink.assert_not_called()
            with patch.object(policy, "current", policy.parse(make(audit=True))):
                policy.audit("prompt", "Codex")
                self.assertEqual(
                    sink.call_args.args[1], "codi-voice profile=managed event=prompt category=Codex"
                )
                with self.assertRaises(ValueError):
                    policy.audit("prompt", "sensitive name")
                with self.assertRaises(ValueError):
                    policy.audit("sensitive name")
                sink.assert_called_once()

    def test_cli_blocks_before_gtk_or_storage(self):
        for config, requests in (
            (make(), ("--screen", "--dictate", "--chats")),
            (
                make(profile="shared", allow=["microphone"]),
                (
                    "--notes",
                    "--dictate",
                    "--screen",
                    "--recordings",
                    "--chats",
                    "--probe-assistants",
                    "--talk",
                ),
            ),
        ):
            with (
                patch.object(policy, "load", return_value=policy.parse(config)),
                patch.object(policy, "current", policy.current),
                patch.object(paths, "prepare") as prepare,
                patch.object(__main__, "gui") as gui,
                redirect_stderr(io.StringIO()),
            ):
                for flag in requests:
                    with patch.object(sys, "argv", ["codi-voice", flag]):
                        self.assertEqual(__main__.main(), 2)
                prepare.assert_not_called()
                gui.assert_not_called()

    def test_cli_validation_cannot_apply_a_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "candidate"
            file.write_text(make(profile="shared"))
            before = policy.current
            with (
                patch.object(sys, "argv", ["codi-voice", "--check-policy", str(file)]),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(__main__.main(), 0)
                self.assertIs(policy.current, before)

    def test_packaged_launcher_resolves_relative_paths(self):
        from tools.setup import ROOT, launcher

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            command = folder / "codi voice"
            command.write_text(launcher(ROOT, Path(sys.executable)))
            command.chmod(0o700)
            candidate = folder / "test profile.json"
            candidate.write_text(make(profile="shared"))
            for args in (
                ["--check-policy", candidate.name],
                ["--check-policy=" + candidate.name],
                ["--check-policy", str(candidate)],
            ):
                out = subprocess.check_output([str(command), *args], cwd=folder, text=True)
                self.assertEqual(json.loads(out)["profile"], "shared")
