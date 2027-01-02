"""Review a second recognition pass. The previous project is never edited."""

from __future__ import annotations

import sqlite3

from gi.repository import Gtk, Pango

from . import archive, audio, cohere_asr, meeting_asr, policy
from .ui_parts import add, dialog, label, row


def choose(owner, w, folder, take, expected, title=""):
    state = w.meetings
    if w.busy or w.closing or not state.store or not policy.fresh() or policy.current.shared:
        return None
    report = audio.recording_report(folder)
    fingerprints = {name: archive.fingerprint(path) for name, path in report.tracks.items()}
    if (
        not take
        or report.metadata.get("id") != take
        or not expected
        or not all(identity and identity == fingerprints.get(name) for name, identity in expected.items())
    ):
        raise ValueError("The recording changed. Reopen it before transcribing.")
    dlg, body, ok = dialog(owner, "New transcript", "Start new transcript", width=790)
    if w.compact:
        dlg.get_style_context().add_class("compact")
        body.set_spacing(10)
    try:
        add(body, label("Transcribe in a separate project", "title"))
        when = add(
            body,
            label(
                f"{folder.name} · {' + '.join(fingerprints)} · {audio.stamp(max(report.lengths.values()))}",
                "recorded",
            ),
        )
        when.set_ellipsize(Pango.EllipsizeMode.END)
        detail = add(
            body,
            label(
                "Uses the same audio and bookmarks. Existing text, corrections and notes stay in their original project. Deleting the recording affects every project using it.",
                "meta",
                wrap=True,
            ),
        )
        detail.set_max_width_chars(62)
        name = add(body, Gtk.Entry())
        name.set_name("person")
        name.set_placeholder_text("New project name")
        name.set_max_length(125)
        name.get_accessible().set_name("New project name")
        choice = add(body, row())
        add(choice, label("Meeting speech"))
        model = add(choice, Gtk.ComboBoxText(), True)
        model.get_accessible().set_name("Speech model for this transcript")
        for key, caption in meeting_asr.CHOICES.items():
            if key == "cohere" and not cohere_asr.installed():
                continue
            model.append(key, caption)
        controls = add(body, row())
        labels = add(controls, Gtk.CheckButton(label="Label speakers"), True)
        labels.set_active(w.label_speakers.get_active())
        add(controls, label("People on mic", "meta"))
        count = add(controls, Gtk.ComboBoxText())
        count.append_text("Auto")
        for n in range(1, audio.MAX_SPEAKERS + 1):
            count.append_text(str(n))
        count.set_active(max(w.speaker_count.get_active(), 0))
        count.get_accessible().set_name("Microphone speaker count for this transcript")
        count.set_sensitive(labels.get_active())
        labels.connect("toggled", lambda x: count.set_sensitive(x.get_active()))
        notice = add(body, label("", "meta", wrap=True))
        notice.set_max_width_chars(60)
        generated = None

        def update(*_):
            nonlocal generated
            key = model.get_active_id()
            if not key:
                return
            caption = meeting_asr.CHOICES[key].split(" · ")[0]
            if generated is None or name.get_text() == generated:
                generated = (title or folder.name)[:98] + " · " + caption
                name.set_text(generated)
            message = "Only this run uses these settings. Check Projects → Audio for the engine used."
            if key == "cohere":
                message = (
                    "Cohere keeps fillers and repetitions. If it fails, Codi tries other local models."
                )
            if report.warning:
                message = report.warning + " · " + message
            notice.set_text(message)
            notice.set_name("notice" if report.warning else "meta")

        model.connect("changed", update)
        if not model.set_active_id(w.options["meeting_engine"]):
            model.set_active_id("auto")
        name.connect("changed", lambda x: ok.set_sensitive(bool(x.get_text().strip())))
        dlg.show_all()
        while not w.closing and policy.fresh() and dlg.run() == Gtk.ResponseType.OK:
            if w.closing or not policy.fresh(force=True) or not ok.get_sensitive():
                continue
            options = dict(
                meeting_engine=model.get_active_id(),
                quick=False,
                cpu=w.options["cpu"],
                label_speakers=labels.get_active(),
                speaker_count=count.get_active(),
                nemotron=w.options["nemotron"],
            )
            try:
                return state.store.reprocess(folder, take, fingerprints, name.get_text(), options)
            except ValueError as exc:
                notice.set_text(str(exc))
            except OSError, sqlite3.Error:
                notice.set_text("Could not queue this transcript. Check storage and try again.")
            notice.set_name("notice")
    finally:
        dlg.destroy()
    return None


def start(w, key):
    if w.closing or not key or not policy.fresh():
        return
    if w.mode != "Meeting":
        w.choose("Meeting")
    if w.mode == "Meeting" and w.meetings.load(key):
        w.info("Queued a separate transcript. Earlier projects are unchanged.")
    w.meetings.next_job()
