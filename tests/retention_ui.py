"""Review a small prepopulated archive on a private GTK display."""

import tempfile
import threading
import time
import wave
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from codi_voice import archive, audio, paths, policy, storage_view
from codi_voice.window import VoiceWindow


def take(mode, days, age):
    folder = audio.new_recording(mode, days)
    with wave.open(str(folder / "Microphone.wav"), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(b"\x08\x04" * 16000 * 4)
    end = time.time() - age * 86400
    archive.write(folder, dict(archive.metadata(folder), finished=end, created=end - 4, status="complete"))
    title = time.strftime("%Y-%m-%d %H.%M.%S - ", time.localtime(end - 4)) + mode
    return folder.rename(folder.with_name(title))


def check(app, pump, output, save):
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(paths, "DATA", Path(tmp)),
        patch.object(paths, "RECORDINGS", paths.private(Path(tmp) / "recordings")),
    ):
        startup(app, pump)
        w = VoiceWindow(app)
        w.choose("Meeting")
        pump(0.15)
        state = w.meetings
        store = state.store
        expired = take("Talk", 7, 8)
        held = take("Meeting", 7, 9)
        other = take("Dictate", 0, 10)
        take("Screen", 30, 4)
        take("Chats", 7, 5)
        job = store.attach(store.new("Classroom rehearsal"), held, {}, "paused")
        panel = storage_view.Storage(w, w)
        errors = []

        def check_bounds():
            root = Gdk.get_default_root_window()
            width, height = panel.dialog.get_size()
            assert width <= root.get_width() and height + 40 <= root.get_height(), (width, height)

        def inspect():
            if panel.loading:
                return True
            try:
                pump(0.18)
                check_bounds()
                assert panel.filter.get_active_text() == "Overdue"
                assert panel.take().folder == expired
                assert panel.move.get_sensitive()
                panel.filter.set_active(0)
                pump(0.16)
                check_bounds()
                save(panel.dialog, output / "Storage.png")
                panel.filter.set_active(1)
                panel.days.set_active_id("0")
                assert panel.apply.get_sensitive()
                with patch.object(storage_view, "confirm", return_value=False):
                    panel.apply.clicked()
                assert archive.metadata(expired)["days"] == 7
                with patch.object(storage_view, "confirm", return_value=True):
                    panel.apply.clicked()
                assert archive.metadata(expired)["days"] == 0 and panel.loading
                GLib.timeout_add(240, queue)
            except Exception as exc:
                errors.append(exc)
                panel.dialog.response(Gtk.ResponseType.CLOSE)
            return False

        def queue():
            if panel.loading:
                return True
            try:
                assert not panel.take()
                panel.filter.set_active(2)
                assert panel.take().folder == held and not panel.move.get_sensitive()
                assert not panel.days.get_sensitive()
                panel.pages.set_current_page(1)
                pump(0.25)
                check_bounds()
                save(panel.dialog, output / "Pending-work.png")
                assert panel.pending()["id"] == job and panel.discard.get_sensitive()
                with patch.object(storage_view, "confirm", return_value=False):
                    panel.discard.clicked()
                assert store.pending()[0]["state"] == "paused"
                with patch.object(storage_view, "confirm", return_value=True):
                    panel.discard.clicked()
                assert store.pending() == []
                GLib.timeout_add(240, summary)
            except Exception as exc:
                errors.append(exc)
                panel.dialog.response(Gtk.ResponseType.CLOSE)
            return False

        def summary():
            if panel.loading:
                return True
            try:
                panel.filter.set_active(1)
                assert panel.take().folder == held and panel.move.get_sensitive()
                panel.pages.set_current_page(2)
                pump(0.2)
                check_bounds()
                save(panel.dialog, output / "Local-data.png")
                assert archive.metadata(other)["days"] == 0 and held.is_dir()
            except Exception as exc:
                errors.append(exc)
            finally:
                panel.dialog.response(Gtk.ResponseType.CLOSE)
            return False

        GLib.timeout_add(300, inspect)
        dirty = panel.open()
        if errors:
            raise errors[0]
        assert dirty and held.is_dir()
        with patch.object(
            policy, "current", policy.parse('{"version":1,"profile":"managed","recording_days":30}')
        ):
            locked = storage_view.Storage(w, w)

            def check_locked():
                if locked.loading:
                    return True
                try:
                    assert (
                        not locked.days.get_visible()
                        and not locked.apply.get_visible()
                        and locked.fixed.get_visible()
                    )
                    assert not locked.apply.get_sensitive()
                    check_bounds()
                except Exception as exc:
                    errors.append(exc)
                finally:
                    locked.dialog.response(Gtk.ResponseType.CLOSE)
                return False

            GLib.timeout_add(300, check_locked)
            assert not locked.open()
            if errors:
                raise errors[0]
        w.close()
        pump(0.15)
    print(
        "Verified retention filtering, change review, queue dismissal, fixed policy and local data overview."
    )


def startup(app, pump):
    started = threading.Event()
    done = threading.Event()

    def slow_check(held, *, report, stop, started=None):
        done.set()
        assert stop.wait(6)
        return []

    with patch.object(archive, "maintain", side_effect=slow_check):
        w = VoiceWindow(app)
        assert done.wait(1)
        pump(0.08)
        assert w.meetings.checking and not w.library.get_sensitive()
        w.choose("Talk")
        assert w.mode == "Talk"
        w.set_busy(True)
        w.set_busy(False)
        assert not w.library.get_sensitive()
        w.close()
        pump(0.1)
        assert w.meetings.check_stop.is_set() and not w.meetings.worker.is_alive()

    gate = threading.Event()

    def held(keep, *, report, stop, **kwargs):
        started.set()
        assert gate.wait(4)
        report.failed = 1
        return []

    with patch.object(archive, "maintain", side_effect=held):
        w = VoiceWindow(app)
        assert started.wait(1)
        from codi_voice.recording_view import recordings

        recordings(w)
        assert w.meetings.on_checked and w.meetings.checking
        pending = []
        w.meetings.on_checked = lambda owner: pending.append(owner)
        gate.set()
        pump(0.2)
        assert pending == [w] and not w.meetings.checking
        assert "Storage and privacy" in w.status.get_text() and w.library.get_sensitive()
        w.close()
        pump(0.15)
    print("Verified responsive startup, cancel on close, delayed archive and cleanup warning.")
