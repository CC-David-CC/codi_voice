"""Review local storage and unfinished work without exposing transcript contents."""

from __future__ import annotations

import sqlite3
import threading
import time

from gi.repository import GLib, Gtk, Pango

from . import archive, paths, policy, storage
from .ui_parts import add, button, column, confirm, label, pad, row, style_button


def amount(n, noun):
    return f"{n} {noun}" + ("" if n == 1 else "s")


def recording_title(folder):
    when, _, mode = folder.partition(" - ")
    if not mode:
        return folder
    return f"{mode}    {when[:10]}   {when[11:].replace('.', ':')}"


def note(box, text="", style="meta"):
    message = add(box, label(text, style, wrap=True))
    message.set_max_width_chars(68)
    return message


def list_box(box, name):
    scroll = add(box, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(100)
    listing = Gtk.ListBox()
    listing.set_name("recordings")
    listing.get_accessible().set_name(name)
    listing.set_selection_mode(Gtk.SelectionMode.SINGLE)
    listing.set_activate_on_single_click(False)
    scroll.add(listing)
    return listing


def entry(listing, record, title, detail, status):
    item = Gtk.ListBoxRow()
    item.record = record
    bar = pad(row(9), 9)
    item.add(bar)
    text = add(bar, column(3), True)
    for line, style in ((title, "recorded"), (detail, "meta")):
        field = add(text, label(line, style))
        field.set_ellipsize(Pango.EllipsizeMode.END)
        field.get_accessible().set_description(line)
    add(bar, label(status, "badge"))
    listing.add(item)
    return item


class Storage:
    def __init__(self, parent, owner):
        self.meetings = owner.meetings
        self.store = self.meetings.store
        self.dialog = Gtk.Dialog(
            title="Storage and privacy", transient_for=parent, modal=True, destroy_with_parent=True
        )
        self.dialog.set_default_size(977, 548 if owner.compact else 710)
        if owner.compact:
            self.dialog.get_style_context().add_class("compact")
        body = self.dialog.get_content_area()
        body.set_spacing(9)
        body.set_border_width(15)
        top = add(body, row(10))
        self.head = add(top, label("Checking local storage…", "title"), True)
        self.head.set_ellipsize(Pango.EllipsizeMode.END)
        self.refresh = add(top, button("Refresh", self.reload, "view-refresh-symbolic", "plain"))
        add(
            top,
            button(
                "Done",
                lambda: self.dialog.response(Gtk.ResponseType.CLOSE),
                "window-close-symbolic",
                "primary",
            ),
        )
        self.pages = add(body, Gtk.Notebook(), True)
        audio = self.page("Audio retention")
        filter_row = add(audio, row(10))
        self.filter = add(filter_row, Gtk.ComboBoxText())
        self.filter.get_accessible().set_name("Recording status")
        for status in storage.FILTERS:
            self.filter.append_text(status)
        self.filter.set_active(0)
        self.count = add(filter_row, label("", "meta"), True)
        self.previous = add(filter_row, button("Previous", lambda: self.turn(-1)))
        self.next = add(filter_row, button("Next", lambda: self.turn(1)))
        self.listing = list_box(audio, "Recordings and retention status")
        self.detail = note(audio)
        bar = add(audio, row(8))
        self.days = add(bar, Gtk.ComboBoxText(), True)
        self.days.get_accessible().set_name("Retention from the end of this recording")
        for n, title in archive.RETENTION.items():
            self.days.append(str(n), title)
        self.apply = add(bar, button("Change limit", self.change))
        self.move = add(bar, button("Move to Trash", self.trash, "user-trash-symbolic", "risk"))
        self.fixed = add(bar, label("Limits set by your administrator", "meta"), True)
        jobs = self.page("Pending work")
        note(
            jobs,
            "Unfinished transcriptions protect their recordings from automatic cleanup. Pause a job before discarding progress.",
        )
        self.queue = list_box(jobs, "Pending meeting transcriptions")
        self.job_detail = note(jobs)
        actions = add(jobs, row())
        self.toggle = add(actions, button("Resume", self.toggle_job, "media-playback-start-symbolic"))
        self.discard = add(actions, button("Discard progress", self.discard_job, None, "risk"))
        local = self.page("Other local data")
        scroll = add(local, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.data = pad(column(12), 8)
        scroll.add(self.data)
        self.status = note(body, "", "notice")
        self.status.set_no_show_all(True)
        self.pages.connect("switch-page", lambda *_: self.say(""))
        self.filter.connect("changed", lambda *_: self.populate(reset=True))
        self.listing.connect("row-selected", self.select)
        self.days.connect("changed", self.enable)
        self.queue.connect("row-selected", self.job)
        self.stop = None
        self.snapshot = None
        self.number = 0
        self.dirty = False
        self.loading = False
        self.initial = True
        self.dialog.connect("destroy", self.cancel)

    def page(self, name):
        page = pad(column(9), 13)
        self.pages.append_page(page, label(name))
        return page

    def cancel(self, *_):
        if self.stop:
            self.stop.set()

    def open(self):
        self.dialog.show_all()
        fixed = policy.current.recording_days is not None
        self.fixed.set_visible(fixed)
        self.days.set_visible(not fixed)
        self.apply.set_visible(not fixed)
        self.reload()
        try:
            self.dialog.run()
        finally:
            self.cancel()
            self.dialog.destroy()
        return self.dirty

    def say(self, text):
        self.status.set_text(text)
        self.status.set_visible(bool(text))

    def reload(self, feedback=""):
        self.cancel()
        token = self.stop = threading.Event()
        self.pages.set_sensitive(False)
        self.loading = True
        self.head.set_text("Checking local storage…")
        self.say(feedback)

        def worker():
            try:
                snapshot = storage.scan(self.store, token)
            except ValueError, OSError, sqlite3.Error, RuntimeError:
                snapshot = None
            if not token.is_set():
                GLib.idle_add(self.ready, token, snapshot)

        threading.Thread(target=worker, daemon=True, name="storage-summary").start()

    def ready(self, token, snapshot):
        if token.is_set() or token is not self.stop:
            return False
        self.loading = False
        self.snapshot = snapshot
        if not snapshot:
            self.head.set_text("Storage check failed")
            self.say("Check storage and permissions, then tap Refresh.")
            return False
        self.pages.set_sensitive(True)
        self.head.set_text(
            f"{storage.size(sum(i.size for i in snapshot.audio))} of audio · {amount(len(snapshot.audio), 'take')}"
        )
        if self.initial:
            self.initial = False
            for status in ("Overdue", "Check", "Held"):
                if snapshot.count(status):
                    self.filter.set_active(storage.FILTERS.index(status))
                    break
        self.populate()
        self.jobs()
        self.describe()
        if snapshot.inaccessible:
            self.say(f"Could not read {snapshot.inaccessible} recording folders. Totals may be incomplete.")
        return False

    def turn(self, delta):
        self.number += delta
        self.populate()

    def populate(self, reset=False):
        if not self.snapshot or self.loading:
            return
        selected = self.filter.get_active_text()
        items = self.snapshot.audio
        if selected != storage.FILTERS[0]:
            items = [t for t in items if t.status == selected]
        if reset:
            self.number = 0
        page = 40
        self.number = max(0, min(self.number, (len(items) - 1) // page))
        first = self.number * page
        visible = items[first : first + page]
        self.previous.set_visible(len(items) > page)
        self.next.set_visible(len(items) > page)
        self.previous.set_sensitive(first > 0)
        self.next.set_sensitive(first + page < len(items))
        self.count.set_text(
            f"{first + 1}–{first + len(visible)} of {len(items)}" if items else "None in this group"
        )
        for child in self.listing.get_children():
            self.listing.remove(child)
        for take in visible:
            summary = storage.size(take.size)
            if take.identity:
                summary += " · " + archive.RETENTION[take.days]
                if take.days:
                    summary += " · Due " + storage.date(take.finished + take.days * 86400)
            entry(self.listing, take, recording_title(take.folder.name), summary, take.status)
        self.listing.show_all()
        self.listing.select_row(self.listing.get_row_at_index(0))
        self.select()

    def take(self):
        selected = self.listing.get_selected_row()
        return selected.record if selected else None

    def select(self, *_):
        take = self.take()
        self.detail.set_text(take.detail() if take else "Choose a recording group to review its limits.")
        if take and take.identity:
            self.days.set_active_id(str(take.days))
        else:
            self.days.set_active(-1)
        self.enable()

    def enable(self, *_):
        item = self.take()
        valid = bool(item and item.identity and item.status not in ("Held", "Check"))
        editable = valid and policy.current.recording_days is None
        self.days.set_sensitive(editable)
        self.apply.set_sensitive(editable and self.days.get_active_id() not in (None, str(item.days)))
        self.move.set_sensitive(valid and item.status == "Overdue")

    def change(self):
        item = self.take()
        days = self.days.get_active_id()
        if self.loading or not item or days is None or policy.current.recording_days is not None:
            return
        value = int(days)
        if value == item.days:
            return
        message = f"{item.folder.name}\n\n{item.consequence(value, time.time())}\n\nThe limit starts when recording ended. Removing audio breaks replay links. This affects only this take."
        if not confirm(self.dialog, "Change this recording’s limit?", message, "Change limit", risk=True):
            return
        try:
            storage.change(item, value, self.store)
        except OSError, ValueError, sqlite3.Error:
            self.reload("Could not confirm the change. Review the refreshed limit and check storage.")
            return
        self.dirty = True
        self.reload("Updated one recording. The defaults in Settings are unchanged.")

    def trash(self):
        item = self.take()
        if self.loading or not item or item.status != "Overdue":
            return
        if not confirm(
            self.dialog,
            "Move overdue recording to Trash?",
            f"{item.folder.name}\n\nThis moves all its audio tracks. Linked timestamps will stop playing. Project notes and revisions stay on this device.",
            "Move to Trash",
            risk=True,
        ):
            return
        try:
            storage.move(item, self.store)
        except OSError, ValueError, sqlite3.Error, GLib.Error:
            self.reload("Could not move this recording. Review the refreshed status and check Trash.")
            return
        self.dirty = True
        self.reload("Moved the selected take to Trash.")

    def jobs(self):
        for child in self.queue.get_children():
            self.queue.remove(child)
        for job in self.snapshot.jobs:
            entry(self.queue, job, job["title"], recording_title(job["folder"]), job["state"].capitalize())
        self.queue.show_all()
        self.queue.select_row(self.queue.get_row_at_index(0))
        self.job()

    def pending(self):
        selected = self.queue.get_selected_row()
        return selected.record if selected else None

    def job(self, *_):
        job = self.pending()
        state = job["state"] if job else ""
        problem = self.meetings.retry
        if state in ("running", "queued"):
            style_button(self.toggle, "Pause", "media-playback-pause-symbolic")
        else:
            style_button(self.toggle, "Resume", "media-playback-start-symbolic")
        self.toggle.set_sensitive(not problem and state in ("running", "queued", "failed", "paused"))
        self.discard.set_sensitive(not problem and state in ("failed", "paused"))
        self.job_detail.set_text(
            "Use Retry save in the main window first."
            if problem
            else (job["message"] or "Choose Pause or Resume to change this job.")
            if job
            else "No unfinished transcription jobs."
        )

    def toggle_job(self):
        job = self.pending()
        if self.loading or not job or self.meetings.retry:
            return
        state = job["state"]
        if state == "running":
            current = self.meetings.job
            if current and current["id"] == job["id"] and self.meetings.token:
                self.meetings.token.set()
                self.say("Pausing. Tap Refresh to check the new status.")
                self.toggle.set_sensitive(False)
            else:
                self.reload("The job changed. Check its status.")
            return
        self.update_job(job, "pause" if state == "queued" else "resume")

    def discard_job(self):
        job = self.pending()
        if self.loading or not job or self.meetings.retry or job["state"] not in ("failed", "paused"):
            return
        if confirm(
            self.dialog,
            "Discard this transcription’s progress?",
            f"{job['title']}\n{job['folder']}\n\nThis removes the unfinished work. Existing text and recordings stay. Overdue audio may move to Trash on the next launch. You can transcribe again from Recordings while the audio is available.",
            "Discard progress",
            risk=True,
        ):
            self.update_job(job, "discard")

    def update_job(self, job, action):
        try:
            self.store.change_pending(job, action)
        except OSError, ValueError, sqlite3.Error:
            self.reload("Could not update this job. Check pending work and storage.")
            return
        self.meetings.next_job()
        self.dirty = True
        self.reload(
            {
                "resume": "Queued for transcription.",
                "pause": "Job paused.",
                "discard": "Discarded unfinished work. The audio limit still applies.",
            }[action]
        )

    def describe(self):
        data = self.snapshot
        for child in self.data.get_children():
            self.data.remove(child)

        def section(title, text):
            add(self.data, label(title, "recorded"))
            note(self.data, text)

        section(
            f"{amount(data.projects, 'meeting project')} · {amount(data.revisions, 'revision')} · {storage.size(data.database)}",
            "The local database also stores notes, speaker names and progress. Delete a project in Meeting → Projects. Its audio has a separate lifetime.",
        )
        section(
            "Audio on this device",
            f"{data.count('Overdue')} overdue · {data.count('Held')} held for work · {data.count('Check')} need review. "
            "The archive counts WAV files only. Settings → Recordings sets defaults for new takes. "
            "Codi attempts to move expired takes to Trash when it opens. Empty Trash separately when appropriate.",
        )
        if policy.allowed("talk_history"):
            section(
                "Talk history · " + storage.size(storage.on_disk(paths.DATA / "talk.json")),
                "Use Clear in Talk to remove remembered local conversations. Microphone audio stays in Recordings.",
            )
        if policy.allowed("dictionary"):
            section(
                "Dictionary · " + storage.size(storage.on_disk(paths.SETTINGS.parent / "vocabulary.json")),
                "Edit words in Dictionary. Turn off learning in Settings → Dictation to clear pending suggestions.",
            )
        section(
            "Copies elsewhere",
            "This view excludes models, temporary files, Trash, exports, clipboard history, backups and assistant accounts. Local audio and project text are unencrypted. Deleting an item here cannot erase other copies.",
        )
        self.data.show_all()
