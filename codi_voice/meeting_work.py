"""GTK-side meeting state and a single local transcription queue."""

from __future__ import annotations

import json
import sqlite3
import threading

from gi.repository import GLib

from . import archive, audio, engine, evidence, projects
from .ui_parts import put, read


class Meetings:
    def __init__(self, owner):
        self.owner = owner
        self.store = projects.Store()
        self.key = self.store.active()
        self.loading = False
        self.timer = None
        self.job = None
        self.token = None
        self.pending = []
        self.evidence = []
        self.categories = {}
        self.memo = ""
        self.dirty = False
        self.open_dialog = False
        protected = self.store.recover()
        self.recovered = archive.maintain(protected)
        GLib.idle_add(self.next_job)

    def ensure(self):
        if not self.key:
            self.key = self.store.new()
            self.title()
        return self.key

    def title(self):
        if self.owner.mode == "Meeting":
            value = self.store.title(self.key) if self.key else ""
            self.owner.heading.set_text(value or "Meeting transcript")
            self.owner.heading.get_accessible().set_description(value or "New meeting")

    def change(self):
        if self.loading or self.owner.mode != "Meeting":
            return
        self.dirty = True
        if self.evidence:
            # Only a surviving original utterance can inherit a review decision.
            self.categories = {e["uid"]: e["category"] for e in self.evidence if e["uid"]}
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
        if self.loading or self.owner.mode != "Meeting":
            return True
        if self.categories:
            w = self.owner
            rows = list(evidence.entries(read(w.draft), w.names.snapshot()))
            selections = {r["offset"]: self.categories[r["id"]] for r in rows if r["id"] in self.categories}
            w.notes, self.evidence = evidence.reviewed(rows, selections)
            self.categories = {}
            w.refresh()
        doc = self.current()
        if not self.key and not any(doc.values()):
            return True
        try:
            self.store.save(self.ensure(), doc, reason)
            self.dirty = False
            return True
        except OSError, sqlite3.Error:
            self.owner.info("Could not save this meeting. Check storage or export your text.")
            return False

    def load(self, key):
        self.key = key
        self.store.select(key)
        w = self.owner
        doc = self.store.read(key) if key else projects.blank()
        self.loading = True
        try:
            w.names.restore([])
            put(w.draft, doc["text"])
            w.names.restore(doc["links"])
            w.drafts["Meeting"] = doc["text"]
            w.notes = doc["notes"]
            self.evidence = doc["evidence"]
            self.categories = {}
            self.memo = doc["memo"]
            self.dirty = False
            w.finder.close()
            w.refresh()
        finally:
            self.loading = False
        self.title()

    def new(self):
        if self.flush():
            self.load(None)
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
        self.flush()
        key = self.ensure()
        job = self.store.attach(key, folder, self.options(), "recording" if recording else "queued")
        if not recording:
            self.next_job()
        return job

    def captured(self, job, transcribe):
        self.store.state(job, "queued" if transcribe else "saved")
        if transcribe:
            self.next_job()

    def next_job(self):
        w = self.owner
        if self.job or w.closing:
            return False
        jobs = self.store.jobs()
        self.pending = [j for j in jobs if j["state"] in ("queued", "paused", "failed")]
        next_one = next((j for j in self.pending if j["state"] == "queued"), None)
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
        self.store.state(item["id"], "running")
        w.work_button.show()
        self.progress("Preparing audio", item)

        def work():
            result = None
            error = ""
            try:
                tracks = projects.tracks_for(item)
                cache = projects.Checkpoint(self.store, item["id"], tracks)
                reports = []
                text = audio.recognize(
                    tracks,
                    token,
                    lambda msg: GLib.idle_add(self.progress, msg, item),
                    meeting=True,
                    checkpoint=cache,
                    report=reports.append,
                    **json.loads(item["options"]),
                )
                result = (text, tracks, reports[0] if reports else "")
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
        if self.job is item and not self.owner.closing:
            self.owner.work_button.set_label("Pause job")
            self.owner.work_button.get_accessible().set_description(message)
            if not self.owner.busy and self.owner.mode == "Meeting" and self.key == item["project"]:
                self.owner.info(message)
        return False

    def toggle(self):
        if self.job:
            self.token.set()
            self.owner.work_button.set_label("Pausing…")
        elif self.pending:
            self.store.state(self.pending[0]["id"], "queued")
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
                if current and not self.flush():
                    self.store.state(uid, "paused")
                else:
                    text, tracks, summary = result
                    doc = projects.append_transcript(self.store.read(key), text, tracks)
                    if self.store.save(key, doc, "Added recording", job=uid, summary=summary):
                        if current:
                            self.load(key)
                        if not w.busy:
                            w.info(
                                "Saved · " + summary
                                if current and summary
                                else f"Transcript saved in {self.store.title(key)}. Review words and speakers."
                            )
        except OSError, sqlite3.Error, ValueError:
            w.info("Could not save transcript. Resume the job after checking storage.")
            self.store.state(uid, "failed", "Check storage.")
        self.job = self.token = None
        self.next_job()
        return False

    def close(self):
        self.flush()
        if self.token:
            # Leave the durable job in 'running' so the next launch resumes it.
            self.token.set()
