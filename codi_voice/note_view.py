"""Generate local meeting notes and let the reviewer protect existing categories."""

from __future__ import annotations

import sqlite3

from gi.repository import Gtk

from . import evidence, note_progress, policy
from .ui_parts import add, dialog, editor, label, put


def compare(w, before, candidate):
    """Review proposed changes without replacing anything by default."""
    additional, combined = evidence.combine(before, candidate[1])
    dlg, body, accept = dialog(
        w, "Review new notes", "Add quotations", width=890, height=510 if w.compact else 680
    )
    if w.compact:
        dlg.get_style_context().add_class("compact")
    status = add(body, label("", "meta", wrap=True))
    status.set_width_chars(45)
    status.set_max_width_chars(70)
    tabs = add(body, Gtk.Notebook(), True)

    def page(name, text):
        box, view, _ = editor("", False, "response")
        view.get_accessible().set_name(name)
        tabs.append_page(box, label(name))
        put(view, text)
        return view

    preview = page("Suggestion preview", "")
    page("Current notes", before["notes"])
    replace = add(body, Gtk.CheckButton(label="Replace current quotations and categories"))
    replace.set_name("replace-notes")

    def changed(*_):
        reset = replace.get_active()
        tabs.set_current_page(0)
        accept.set_label("Replace notes" if reset else "Add quotations")
        accept.set_sensitive(reset or bool(additional[1]))
        if reset:
            status.set_text("The current version stays in History. Personal notes are unchanged.")
            put(preview, candidate[0])
        elif additional[1]:
            status.set_text(
                "Add the quotations below. Existing categories and personal notes will stay as they are."
            )
            put(preview, additional[0])
        else:
            status.set_text("No new quotations to add. To review a different selection, choose Replace.")
            put(preview, "No additions. Keep your current notes with Cancel.")

    replace.connect("toggled", changed)
    try:
        dlg.show_all()
        changed()
        if dlg.run() == Gtk.ResponseType.OK and accept.get_sensitive():
            return candidate if replace.get_active() else combined
        return None
    finally:
        dlg.destroy()


def start(w):
    state = w.meetings
    if state.recovery or not state.flush() or not state.key:
        return
    before = state.current()
    if not before["text"].strip():
        return
    try:
        cache = note_progress.Progress(state.store, state.key)
    except OSError, sqlite3.Error, ValueError:
        w.info("Could not start note review. Check the saved project.")
        return
    cpu = w.options["cpu"]

    def interrupted(message):
        if state.key != cache.key or w.closing:
            return
        state.check_notes()
        w.refresh()
        if state.notes_pending:
            message = message.rstrip() + " Tap Resume notes to continue."
        w.info(message)

    def save(answer):
        if w.closing or not policy.fresh() or state.key != cache.key or w.mode != "Meeting":
            return
        state.open_dialog = True
        try:
            if state.current() != before:
                raise ValueError(note_progress.CHANGED)
            if answer == (before["notes"], before["evidence"]):
                cache.discard()
                state.notes_pending = False
                w.refresh()
                w.info("No changes to your meeting notes.")
                return
            if before["notes"]:
                answer = compare(w, before, answer)
                if w.closing or not policy.fresh():
                    return
                if answer is None:
                    cache.discard()
                    state.notes_pending = False
                    w.refresh()
                    w.info("Kept your existing meeting notes.")
                    return
            updated = dict(before, notes=answer[0], evidence=answer[1])
            if not evidence.verified(updated):
                raise ValueError("Could not verify the new quotations. Your existing notes are unchanged.")
            if state.current() != before or state.key != cache.key:
                raise ValueError(note_progress.CHANGED)
            state.store.save(cache.key, updated, "Generated notes", note_revision=cache.revision)
            w.notes, state.evidence = answer
            state.review_source = updated
            state.notes_pending = False
            w.refresh()
            w.info("Tap an underlined item to hear its source. Review categories and wording.")
        except OSError, sqlite3.Error:
            interrupted("Could not save notes. Check storage.")
        except ValueError as exc:
            interrupted(str(exc))
        finally:
            state.open_dialog = False

    w.run_job(
        "Checking meeting sources locally…",
        lambda stop, report: cache.generate(w.backend, before["text"], before["links"], stop, cpu, report),
        save,
        on_error=interrupted,
    )
