"""Exercise recovery and report review with synthetic preferences and no user assets."""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import audio, health, health_view, paths, policy, preferences
from codi_voice.ui_parts import read
from codi_voice.window import VoiceWindow


def check(app, pump, output, save):
    startup_warning(pump)
    with (
        tempfile.TemporaryDirectory() as temp,
        tempfile.TemporaryDirectory() as exports,
        patch.object(paths, "DATA", Path(temp)),
        patch.object(paths, "SETTINGS", paths.private(Path(temp) / "settings") / "settings.json"),
        patch.object(paths, "RECORDINGS", paths.private(Path(temp) / "recordings")),
    ):
        bad = '{"microphone":"Private selection","other_days":2,"push_to_talk":true}'
        paths.SETTINGS.write_text(bad)
        w = VoiceWindow(app)
        pump(0.15)
        assert w.settings.warning and not w.push.binding
        with patch.object(audio, "inputs") as capture, patch.object(audio, "new_recording") as take:
            for mode in ("Dictate", "Screen", "Meeting", "Talk"):
                w.choose(mode)
                w.toggle_mic()
                assert "Settings" in w.status.get_text()
            assert not w.hands.get_visible()
            w.import_wav()
            assert not w.recording and not w.busy
            capture.assert_not_called()
            take.assert_not_called()
        problems = []

        def fit(dlg):
            width, height = dlg.get_size()
            root = Gdk.get_default_root_window()
            assert width <= root.get_width() and height + 40 <= root.get_height(), (width, height)

        def start():
            for dlg in Gtk.Window.list_toplevels():
                if not isinstance(dlg, Gtk.Dialog) or dlg.get_title() != "Codi Voice settings":
                    continue
                try:
                    fit(dlg)
                    save(dlg, output / "Repair-settings.png")
                    response = dlg.get_widget_for_response(Gtk.ResponseType.OK)
                    assert response.get_label() == "Keep original and save"
                    dlg.response(Gtk.ResponseType.OK)
                except Exception as e:
                    problems.append(e)
                    dlg.response(Gtk.ResponseType.CANCEL)
                return False
            return True

        with patch.object(preferences, "devices", return_value={}):
            GLib.timeout_add(260, start)
            w.preferences()
        if problems:
            raise problems[0]
        assert not w.settings.warning and w.hands.get_visible()
        assert not w.push.binding
        [backup] = paths.SETTINGS.parent.glob("settings-unreadable-*")
        assert backup.read_text() == bad and backup.stat().st_mode & 511 == 384
        assert json.loads(paths.SETTINGS.read_text())["other_days"] == 0

        def run(report, scope):
            panel = health_view.Setup(w)
            dest = Path(exports) / "report.json"

            def view():
                if not panel.refresh.get_sensitive():
                    return True
                try:
                    pump(0.15)
                    fit(panel.dialog)
                    assert not panel.export.get_visible() and panel.report == report
                    save(panel.dialog, output / f"Setup-{scope}.png")
                    panel.switch.clicked()
                    pump(0.15)
                    fit(panel.dialog)
                    assert panel.pages.get_visible_child_name() == "report"
                    assert read(panel.details) == report.text() and "Private selection" not in report.text()
                    assert panel.export.get_visible() == policy.allowed("files")
                    with patch.object(Gtk.FileChooserNative, "new") as chooser:
                        chooser.return_value.run.return_value = Gtk.ResponseType.CANCEL
                        chooser.return_value.get_filename.return_value = str(dest)
                        panel.export_report()
                        assert not dest.exists()
                        chooser.return_value.run.return_value = Gtk.ResponseType.ACCEPT
                        panel.export_report()
                        if policy.allowed("files"):
                            assert dest.read_text() == report.text() and dest.stat().st_mode & 511 == 384
                            panel.export_report()
                            assert (
                                "in use" in panel.message.get_text() and dest.read_text() == report.text()
                            )
                            dest.unlink()
                        else:
                            chooser.assert_not_called()
                            assert not dest.exists()
                    panel.switch.clicked()
                    assert not panel.export.get_visible()
                except Exception as exc:
                    problems.append(exc)
                finally:
                    panel.dialog.response(Gtk.ResponseType.CLOSE)
                return False

            with patch.object(health, "inspect", return_value=report):
                GLib.timeout_add(240, view)
                panel.open()
            if problems:
                raise problems[0]

        good = {key: "ok" for key in health.GROUPS}
        run(health.Report("personal", good), "ready")
        with patch.object(policy, "current", policy.parse('{"version":1,"profile":"managed"}')):
            run(
                health.Report("managed", dict(good, local="check", space="limited", voices="optional")),
                "attention",
            )
        w.close()
        pump(0.15)
        print(
            "Verified settings recovery, microphone refusal, exact preview, save, cancel and managed report limits."
        )


def startup_warning(pump):
    from codi_voice.__main__ import storage_error

    visited = []

    def close_dialog():
        for dialog in Gtk.Window.list_toplevels():
            if isinstance(dialog, Gtk.MessageDialog) and dialog.get_title() == "Codi Voice":
                visited.append(dialog.get_property("text"))
                dialog.response(Gtk.ResponseType.OK)
                return False
        return True

    with patch.object(health_view.Setup, "open") as offered:
        GLib.timeout_add(110, close_dialog)
        storage_error()
        pump(0.1)
        assert len(visited) == 1 and "private folders" in visited[0]
        offered.assert_called_once()
