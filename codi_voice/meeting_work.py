"""GTK-side meeting state and a single local transcription queue."""

from __future__ import annotations

import json
import sqlite3
import threading
import time

from gi.repository import GLib

from . import archive, audio, engine, evidence, policy, projects
from .ui_parts import put, read


class Meetings:
    def __init__(self, owner):
        self.owner = owner
        self.store = None
        self.problem = ""
        self.recovery = ""
        self.key = None
        self.loading = False
        self.timer = None
        self.job = None
        self.token = None
        self.pending = []
        self.retry = False
        self.completed = None
        self.states = {}
        self.evidence = []
        self.previous_notes = None
        self.review_source = None
        self.memo = ""
        self.notes_pending = False
        self.dirty = False
        self.open_dialog = False
        self.recovered = []
        self.maintenance = archive.Maintenance()
        self.checking = False
        self.on_checked = None
        self.check_stop = threading.Event()
        try:
            self.store = projects.Store(reserve=True)
            self.key = self.store.active()
            protected = self.store.recover()
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            if self.store:
                self.store.release()
            self.store = self.key = None
            self.problem = (
                str(exc)
                if isinstance(exc, projects.InUse)
                else ("Meetings unavailable. Check storage and the meeting database before reopening Codi.")
            )
            return
        self.checking = True
        self.owner.library.set_sensitive(False)
        self.worker = threading.Thread(
            target=self.check_archive, args=(protected, time.time()), name="check-recordings"
        )
        self.worker.start()

    def check_archive(self, protected, started):
        report = archive.Maintenance()
        report.failed += self.store.restore_issues
        recovered = []
        try:
            recovered = archive.maintain(protected, report=report, stop=self.check_stop, started=started)
        except OSError, ValueError, RuntimeError:
            report.failed += 1
        finally:
            GLib.idle_add(self.checked, recovered, report)

    def checked(self, recovered, report):
        self.checking = False
        w = self.owner
        if w.closing:
            return False
        self.recovered = recovered
        self.maintenance = report
        w.library.set_sensitive(not w.busy)
        if not w.busy and w.mode != "Chats" and not self.recovery:
            if recovered:
                w.info("Recovered unfinished audio. Open Recordings to listen or transcribe.")
            elif report.held or report.failed:
                w.info(report.summary() + ". Open Recordings → Storage and privacy.")
        self.next_job()
        if self.on_checked and not w.busy:
            GLib.idle_add(self.on_checked, w)
        self.on_checked = None
        return False

    def ensure(self):
        if not self.key:
            self.key = self.store.new()
            self.title()
        return self.key

    def title(self):
        if self.owner.mode == "Meeting":
            try:
                value = self.store.title(self.key) if self.key else ""
            except sqlite3.Error:
                value = ""
            self.owner.heading.set_text(value or "Meeting transcript")
            self.owner.heading.get_accessible().set_description(value or "New meeting")

    def change(self):
        if self.loading or self.recovery or self.owner.mode != "Meeting":
            return
        self.dirty = True
        if self.notes_pending:
            self.notes_pending = False
            self.owner.primary.set_label("Make notes")
        if self.evidence:
            # Only a surviving original utterance can inherit a review decision.
            self.previous_notes = self.review_source
        self.evidence = []
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(650, self.autosave)

    def autosave(self):
        self.timer = None
        self.flush()
        return False

    def current(self):
        w = self.owner
        return {
            "text": read(w.draft),
            "notes": w.notes,
            "links": w.names.snapshot(),
            "evidence": self.evidence,
            "memo": self.memo,
        }

    def flush(self, reason="Transcript edit"):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.loading or self.recovery or self.owner.mode != "Meeting":
            return True
        if self.previous_notes:
            w = self.owner
            proofs = self.previous_notes["evidence"]
            w.notes, self.evidence = evidence.revise(read(w.draft), w.names.snapshot(), self.previous_notes)
            self.previous_notes = None
            w.refresh()
            if len(self.evidence) < len(proofs):
                w.info("Some quotations changed. Check Projects → Review to add them again.")
        doc = self.current()
        self.review_source = doc if self.evidence else None
        if not self.key and not any(doc.values()):
            return True
        try:
            if self.store.save(self.ensure(), doc, reason):
                self.notes_pending = False
            self.dirty = False
            return True
        except ValueError as exc:
            self.owner.info(str(exc))
            return False
        except OSError, sqlite3.Error:
            self.owner.info("Could not save this meeting. Check storage or export your text.")
            return False

    def check_notes(self):
        self.notes_pending = False
        if self.key and not self.recovery:
            try:
                self.notes_pending = bool(self.store.note_status(self.key))
            except OSError, sqlite3.Error:
                pass

    def load(self, key):
        try:
            self.store.select(key)
            doc = self.store.read(key) if key else projects.blank()
        except projects.Unreadable as exc:
            self.present(key, projects.blank(), str(exc))
        except sqlite3.Error, OSError:
            self.present(key, projects.blank(), "Cannot open this project. Check storage and reopen it.")
        else:
            self.present(key, doc)
        if self.recovery:
            self.owner.info(self.recovery)
        return not self.recovery

    def present(self, key, doc, recovery=""):
        self.key = key
        self.recovery = recovery
        w = self.owner
        self.loading = True
        try:
            w.names.restore([])
            put(w.draft, doc["text"])
            w.names.restore(doc["links"])
            w.drafts["Meeting"] = doc["text"]
            w.notes = doc["notes"]
            self.evidence = doc["evidence"]
            self.review_source = doc if self.evidence else None
            self.previous_notes = None
            self.memo = doc["memo"]
            self.dirty = False
            self.check_notes()
            w.finder.close()
            w.refresh()
        finally:
            self.loading = False
        self.title()

    def new(self):
        if self.flush() and self.load(None):
            self.owner.info("New meeting. Reopen earlier work in Projects.")

    def options(self):
        settings = self.owner.speaker_options()
        settings.pop("first_speaker", None)
        return dict(
            settings,
            quick=self.owner.options["quick"],
            cpu=self.owner.options["cpu"],
            meeting_engine=self.owner.options["meeting_engine"],
        )

    def attach(self, folder, recording=False):
        if not self.store or self.recovery or not self.flush():
            raise RuntimeError("Could not save this project. Check available storage.")
        key = self.ensure()
        job = self.store.attach(key, folder, self.options(), "recording" if recording else "queued")
        if not recording:
            self.next_job()
        return job

    def captured(self, job, transcribe):
        self.states[job] = "queued" if transcribe else "saved"
        self.next_job()

    def blocked(self):
        self.retry = True
        button = self.owner.work_button
        button.set_label("Retry save")
        button.get_accessible().set_description("Retry saving the pending meeting after checking storage")
        button.show()
        self.owner.info("Meeting save failed. Check storage and tap Retry save. Keep Codi open.")

    def next_job(self):
        w = self.owner
        if self.retry or w.closing or self.checking or not self.store or not policy.fresh():
            return False
        try:
            for job, state in list(self.states.items()):
                self.store.state(job, state)
                del self.states[job]
            if self.job:
                return False
            jobs = self.store.jobs()
            self.pending = [j for j in jobs if j["state"] in ("queued", "paused", "failed")]
            next_one = next((j for j in self.pending if j["state"] == "queued"), None)
            if next_one:
                self.store.state(next_one["id"], "running")
        except OSError, sqlite3.Error:
            self.blocked()
            return False
        if not next_one:
            w.work_button.set_visible(bool(self.pending))
            if self.pending:
                w.work_button.set_label("Resume meeting")
                w.work_button.get_accessible().set_description(
                    self.pending[0]["message"] or "Resume transcription"
                )
            return False
        item = self.job = next_one
        token = self.token = threading.Event()
        w.work_button.show()
        self.progress("Preparing audio", item)

        def work():
            result = None
            error = ""
            try:
                reports = []
                tracks = projects.tracks_for(item, reports.append)
                cache = projects.Checkpoint(self.store, item["id"], tracks)
                text = audio.recognize(
                    tracks,
                    token,
                    lambda msg: GLib.idle_add(self.progress, msg, item),
                    meeting=True,
                    checkpoint=cache,
                    report=reports.append,
                    **json.loads(item["options"]),
                )
                result = (text, tracks, " · ".join(reports), cache.signature)
            except engine.Cancelled:
                pass
            except (ValueError, RuntimeError) as exc:
                error = str(exc)[:160]
            except Exception:
                error = "Processing failed. Check the saved audio and available storage."
            GLib.idle_add(self.finished, item, result, error)

        threading.Thread(target=work, name="meeting-transcription", daemon=False).start()
        return False

    def progress(self, message, item):
        if self.job is item and not self.owner.closing and not self.retry:
            self.owner.work_button.set_label("Pause job")
            self.owner.work_button.get_accessible().set_description(message)
            if not self.owner.busy and self.owner.mode == "Meeting" and self.key == item["project"]:
                self.owner.info(message)
        return False

    def toggle(self):
        if self.retry:
            self.retry = False
            if self.completed:
                self.finished(*self.completed)
            else:
                self.next_job()
                if self.job and not self.retry:
                    self.progress("Processing meeting", self.job)
        elif self.job:
            self.token.set()
            self.owner.work_button.set_label("Pausing…")
        elif self.pending:
            self.states[self.pending[0]["id"]] = "queued"
            self.next_job()

    def finished(self, item, result, error):
        w = self.owner
        if w.closing:
            return False
        if self.job is not item:
            return False
        if self.open_dialog or (w.busy and self.key == item["project"] and w.mode == "Meeting"):
            GLib.timeout_add(250, self.finished, item, result, error)
            return False
        key, uid = item["project"], item["id"]
        try:
            if self.token.is_set() or result is None:
                self.store.state(uid, "failed" if error else "paused", error)
                w.info(error or "Meeting paused. Completed clips are saved.")
            else:
                current = key == self.key and w.mode == "Meeting"
                text, tracks, summary, signature = result
                if current and not self.flush():
                    self.completed = (item, result, error)
                    self.blocked()
                    return False
                try:
                    if not projects.unchanged(item, signature):
                        raise ValueError("The audio changed. Check Recordings before transcribing again.")
                    doc = projects.append_transcript(self.store.read(key), text, tracks)
                    saved = self.store.save(key, doc, "Added recording", job=uid, summary=summary)
                except ValueError as exc:
                    self.store.state(uid, "failed", str(exc)[:160])
                    w.info(str(exc)[:160])
                else:
                    if saved:
                        if current:
                            self.present(key, doc)
                        if not w.busy:
                            w.info(
                                "Saved · " + summary
                                if current and summary
                                else "Meeting transcript saved. Review words and speakers in Projects."
                            )
        except OSError, sqlite3.Error:
            self.completed = (item, result, error)
            self.blocked()
            return False
        self.completed = None
        self.job = self.token = None
        if self.retry:
            self.blocked()
            return False
        self.next_job()
        return False

    def close(self):
        saved = self.flush()
        self.check_stop.set()
        self.on_checked = None
        if self.checking:
            self.worker.join(timeout=0.25)
        if self.token:
            # Leave the durable job in 'running' so the next launch resumes it.
            self.token.set()
        elif self.store and not self.owner.busy and not self.worker.is_alive():
            self.store.release()
        return saved
