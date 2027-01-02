"""Browse saved WAVs by date, mode and source without indexing any speech."""

from __future__ import annotations

import shutil
import sqlite3
import threading
import wave

from gi.repository import Gio, GLib, Gtk, Pango

from . import archive, audio, bookmark_names, engine, paths, policy, reprocess_view
from .ui_parts import add, button, column, confirm, dialog, label, pad, row, style_button


class Player(Gtk.Box):
    """One local track at a time. Closing the dialog always stops playback."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.set_no_show_all(True)
        self.token = None
        self.pending = None
        self.path = None
        self.session = None
        self.updating = False
        self.source = add(self, Gtk.ComboBoxText())
        self.source.get_accessible().set_name("Audio track")
        self.source.connect("changed", self.track)
        self.play = add(self, button("Play", self.toggle, "media-playback-start-symbolic", "primary"))
        self.back = add(self, button("−10", lambda: self.skip(-10)))
        self.back.get_accessible().set_description("Back ten seconds")
        self.slider = add(self, Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.1), True)
        self.slider.set_draw_value(False)
        self.slider.set_size_request(100, -1)
        self.slider.get_accessible().set_name("Recording position")
        self.slider.connect("value-changed", self.seek)
        self.position = add(self, label("00:00", "meta"))
        self.forward = add(self, button("+10", lambda: self.skip(10)))
        self.forward.get_accessible().set_description("Forward ten seconds")
        self.marks = add(self, Gtk.MenuButton())
        self.marks.add(Gtk.Image.new_from_icon_name("bookmark-new-symbolic", Gtk.IconSize.BUTTON))
        self.marks.get_accessible().set_description("Jump to a bookmark")
        self.marks.get_accessible().set_name("Jump to a bookmark")
        for widget in self.get_children():
            widget.show_all()

    def select(self, item):
        if self.session is item:
            return
        self.stop()
        self.session = item
        self.source.remove_all()
        self.set_visible(item is not None)
        self.marks.set_visible(False)
        if item:
            for name in item.lengths:
                self.source.append_text(name)
            self.source.set_sensitive(len(item.lengths) > 1)
            self.source.set_active(0)

    def track(self, *_):
        self.stop()
        name = self.source.get_active_text()
        self.path = None
        if name and self.session:
            self.path = self.session.directory / (name + ".wav")
            self.duration = self.session.lengths[name]
            self.marks.set_visible(False)
            self.marks.set_popup(None)
            menu = Gtk.Menu()
            try:
                marks, _ = bookmark_names.read(self.session.directory)
            except OSError, ValueError, RecursionError:
                marks = []
            for mark in marks:
                at = mark.when(name)
                if at is None:
                    continue
                suffix = "    " + mark.label if mark.label else ""
                jump = Gtk.MenuItem(label=f"{mark.number}    {audio.stamp(at)}{suffix}")
                jump.get_child().set_max_width_chars(45)
                jump.get_child().set_ellipsize(Pango.EllipsizeMode.END)
                jump.connect("activate", lambda _, at=at: self.slider.set_value(at))
                menu.append(jump)
            if menu.get_children():
                menu.show_all()
                self.marks.set_popup(menu)
                self.marks.set_visible(True)
            self.slider.set_range(0, max(0.1, self.duration))
            self.display(0)

    def display(self, seconds):
        self.updating = True
        self.slider.set_value(seconds)
        self.position.set_text(audio.stamp(seconds))
        self.updating = False

    def skip(self, seconds):
        self.slider.set_value(self.slider.get_value() + seconds)

    def seek(self, *_):
        if self.updating:
            return
        self.position.set_text(audio.stamp(self.slider.get_value()))
        if self.token or self.pending:
            self.stop()
            self.pending = GLib.timeout_add(175, self.start)

    def stop(self):
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = None
        if self.token:
            self.token.set()
            self.token = None
        style_button(self.play, "Play", "media-playback-start-symbolic")

    def toggle(self):
        if self.token or self.pending:
            self.stop()
        else:
            self.start()

    def start(self):
        self.pending = None
        if not self.path:
            return False
        self.problem.hide()
        if self.slider.get_value() >= self.duration - 0.05:
            self.display(0)
        path = self.path
        identity = self.session.identities[path.stem]
        offset = self.slider.get_value()
        token = self.token = threading.Event()
        style_button(self.play, "Pause", "media-playback-pause-symbolic")

        def event(at=None, error=""):
            if self.token is token:
                if at is None:
                    self.stop()
                    if error:
                        self.problem.set_text(error)
                        self.problem.show()
                else:
                    self.display(at)
            return False

        def run():
            try:
                if not identity:
                    raise ValueError("Reopen the recording to check its identity.")
                audio.play(
                    path,
                    offset,
                    token,
                    lambda t: GLib.idle_add(event, t),
                    device=self.device,
                    expected=identity,
                )
            except engine.Cancelled:
                return
            except (RuntimeError, ValueError, OSError) as exc:
                GLib.idle_add(event, None, str(exc))
            else:
                GLib.idle_add(event)

        threading.Thread(target=run, name="saved-audio").start()
        return False


def recordings(owner):
    if owner.closing or owner.busy:
        return False
    if owner.meetings.checking:
        owner.info("Checking the audio archive… Recordings will open when ready.")
        owner.meetings.on_checked = recordings
        return False
    try:
        root = paths.private(paths.RECORDINGS)
        dates = sorted(root.iterdir(), reverse=True)
        free = shutil.disk_usage(root).free / 1e9
    except OSError, RuntimeError:
        owner.info("Could not open the recordings folder.")
        return False
    dlg, body, transcribe = dialog(
        owner, "Recordings", "Transcribe in Meeting", width=880, height=540 if owner.compact else 690
    )
    if owner.compact:
        dlg.get_style_context().add_class("compact")
    separate = dlg.add_button("New transcript…", 101)
    header = add(body, row())
    add(header, label("Recordings", "title"), True)
    add(header, label(f"{free:.1f} GB free", "badge"))
    manage = add(header, button("Storage and privacy", lambda: review(), "drive-harddisk-symbolic"))
    help_text = add(
        body,
        label(
            "Enabled recording modes save audio here, even if you stop or never send a message. "
            "Transcribe in Meeting appends to the open project. New transcript keeps it separate.",
            "meta",
            wrap=True,
        ),
    )
    help_text.set_max_width_chars(74)
    scroller = add(body, Gtk.ScrolledWindow(), True)
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.set_min_content_height(140)
    listing = Gtk.ListBox()
    listing.set_name("recordings")
    listing.get_accessible().set_name("Saved recordings")
    listing.set_selection_mode(Gtk.SelectionMode.SINGLE)
    scroller.add(listing)
    player = add(body, Player())
    player.device = owner.options["output"]
    foot = add(body, row(8))
    shown = add(foot, label("", "meta"), True)
    shown.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    shown.get_accessible().set_description(str(root))
    problem = add(body, label("", "notice"))
    problem.set_no_show_all(True)
    player.problem = problem
    if owner.meetings.problem:
        help_text.set_text(owner.meetings.problem + " Playback is available.")

    elif owner.meetings.maintenance.summary():
        help_text.set_text(
            owner.meetings.maintenance.summary()
            + ". Review audio limits and pending work in Storage and privacy."
        )

    def review():
        from .storage_view import Storage

        nonlocal dates, position
        if not owner.meetings.store:
            return
        player.stop()
        if Storage(dlg, owner).open():
            try:
                dates = sorted(root.iterdir(), reverse=True)
            except OSError:
                problem.set_text("Check the recordings folder before reopening.")
                problem.show()
                return
            position = 0
            for child in listing.get_children():
                listing.remove(child)
            load_more()

    def open_location(directory):
        if not policy.allowed("files"):
            return
        try:
            if directory.is_symlink() or not directory.is_dir():
                raise ValueError()
            Gio.AppInfo.launch_default_for_uri(directory.as_uri(), None)
            dlg.response(Gtk.ResponseType.CANCEL)
        except GLib.Error, OSError, ValueError:
            problem.set_text("Could not open that folder. Check the local file manager.")
            problem.show()

    def selected():
        item = listing.get_selected_row()
        return item.directory if item else None

    def show_folder():
        directory = selected()
        if directory:
            open_location(directory)

    def remove():
        item = listing.get_selected_row()
        if item is None or not owner.meetings.store:
            return

        def snapshot():
            if any(job["folder"] == item.directory.name for job in owner.meetings.store.pending()):
                raise ValueError("Finish the job or discard progress in Storage and privacy first.")
            return item.directory.stat().st_ino, archive.checked_files(item.directory)

        try:
            before = snapshot()
        except (ValueError, OSError, sqlite3.Error) as exc:
            problem.set_text(
                str(exc) if isinstance(exc, ValueError) else "Check the recording and project storage."
            )
            problem.show()
            return
        player.stop()
        if not confirm(
            dlg,
            "Move recording to Trash?",
            f"Remove all audio tracks from {item.directory.name}? Linked timestamps will no longer play.",
            "Move to Trash",
            risk=True,
        ):
            return
        try:
            if snapshot() != before:
                raise ValueError("The recording changed.")
            archive.trash(item.directory)
            policy.audit("trash")
        except ValueError, OSError, GLib.Error, sqlite3.Error:
            problem.set_text("Could not move the recording to Trash. Open the folder to review it.")
            problem.show()
            return
        listing.remove(item)
        load_more()

    def changed(*_):
        item = listing.get_selected_row()
        active = item is not None
        playable = active and bool(item.lengths)
        transcribe.set_sensitive(playable and bool(owner.meetings.store))
        separate.set_sensitive(bool(playable and item.take and owner.meetings.store))
        folder.set_sensitive(active)
        delete.set_sensitive(active and bool(owner.meetings.store))
        player.select(item if playable else None)

    position = 0

    def load_more():
        nonlocal position
        found = 0
        while position < len(dates) and found < 40:
            directory = dates[position]
            position += 1
            try:
                report = audio.recording_report(directory)
                if not report.tracks and not (report.size and report.metadata):
                    continue
                lengths = report.lengths
                info = (
                    f"{' + '.join(report.tracks) or 'No playable tracks'}   ·   {report.size / 1e6:.1f} MB"
                )
                duration = audio.stamp(max(lengths.values())) if lengths else "—"
            except OSError, EOFError, wave.Error, ValueError, ZeroDivisionError:
                continue
            item = Gtk.ListBoxRow()
            item.directory = directory
            item.lengths = lengths
            item.take = report.metadata.get("id")
            item.identities = {name: archive.fingerprint(path) for name, path in report.tracks.items()}
            box = pad(row(), 13)
            item.add(box)
            meta = add(box, column(5), True)
            when, _, mode = directory.name.partition(" - ")
            stamp = when[:10] + "   " + when[11:].replace(".", ":")
            state = report.metadata
            if state.get("status") in ("recovered", "interrupted"):
                info += " · " + state["status"].capitalize()
            if type(state.get("days")) is int and state["days"] in archive.RETENTION and state["days"]:
                info += f" · {state['days']} day retention"
            title = add(meta, label(f"{mode}    {stamp}", "recorded"))
            title.set_ellipsize(Pango.EllipsizeMode.END)
            add(meta, label(info, "meta", wrap=True)).set_max_width_chars(55)
            if report.warning:
                add(meta, label(report.warning, "notice", wrap=True)).set_max_width_chars(51)
            add(box, label(duration, "badge"))
            listing.add(item)
            found += 1
        listing.show_all()
        more.set_visible(position < len(dates))
        rows = listing.get_children()
        if not rows:
            shown.set_text("No recordings yet.")
        else:
            shown.set_text(f"{len(rows)} recordings shown" if len(rows) > 1 else "1 recording shown")
            if not selected():
                listing.select_row(rows[0])
        changed()

    more = add(foot, button("More", load_more, "go-down-symbolic"))
    more.set_no_show_all(True)
    folder = add(foot, button("Open folder", show_folder, "folder-open-symbolic"))
    delete = add(foot, button("Trash", remove, "user-trash-symbolic"))
    all_files = add(foot, button("All files", lambda: open_location(root)))
    listing.connect("row-selected", changed)
    dlg.show_all()
    manage.set_visible(bool(owner.meetings.store))
    all_files.set_visible(policy.allowed("files"))
    folder.set_visible(policy.allowed("files"))
    load_more()
    queued = None
    try:
        while True:
            response = dlg.run()
            if (
                response not in (Gtk.ResponseType.OK, 101)
                or not owner.meetings.store
                or owner.closing
                or not policy.fresh()
            ):
                return False
            directory = selected()
            current = listing.get_selected_row()
            expected = current.identities if directory else {}
            if response != 101:
                break
            player.stop()
            if not directory or not owner.meetings.flush():
                problem.set_text("Check the project and recording first.")
                problem.show()
                continue
            owner.meetings.open_dialog = True
            try:
                queued = reprocess_view.choose(dlg, owner, directory, current.take, expected)
            except OSError, ValueError:
                problem.set_text("The recording changed. Open Recordings again.")
                problem.show()
            finally:
                owner.meetings.open_dialog = False
            if queued:
                break
    finally:
        player.stop()
        dlg.destroy()
    if queued:
        reprocess_view.start(owner, queued)
        return False
    try:
        tracks = audio.recording_report(directory).tracks if directory else {}
    except OSError:
        tracks = {}
    if (
        not tracks
        or not all(expected.values())
        or expected != {name: archive.fingerprint(path) for name, path in tracks.items()}
    ):
        owner.info("The recording changed or was removed. Open Recordings again.")
        return False
    owner.choose("Meeting")
    owner.transcribe_tracks(tracks)
    return False
