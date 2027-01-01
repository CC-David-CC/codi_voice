"""Reviewed, local, one-project backups with no shell arguments or saved secrets."""

from __future__ import annotations

import time
from pathlib import Path

from gi.repository import Gtk, Pango

from . import archive, policy, policy_view, sealed
from . import project_backup as backup
from .ui_parts import add, button, dialog, label, row


def note(box, words, style="meta", width=63):
    widget = add(box, label(words, style, wrap=True))
    widget.set_max_width_chars(width)
    return widget


def page(w, box, accept):
    state = w.meetings
    add(box, label("Keep a separate encrypted copy", "recorded"))
    note(
        box,
        "Back up the open meeting, including its original audio, bookmarks, names, notes and earlier revisions. Unfinished transcription work stays here.",
    )
    actions = add(box, row())
    save = add(
        actions,
        button("Back up open meeting", lambda: accept("backup"), "document-save-as-symbolic", "primary"),
        True,
    )
    load = add(
        actions,
        button("Verify or restore", lambda: accept("verify_backup"), "document-open-symbolic"),
        True,
    )
    save.set_sensitive(bool(state.key) and not state.recovery and not state.checking)
    load.set_sensitive(not w.settings.warning and not state.checking)
    warning = (
        "Wait for the recordings check to finish and reopen Projects."
        if state.checking
        else "Review your recording settings before restoring a copy."
        if w.settings.warning
        else "Open a saved meeting first to create a backup."
        if not state.key or state.recovery
        else "Save the passphrase separately. Codi cannot recover it. Recording expiry and project deletion leave backup files in place."
    )
    note(box, warning, width=64)


def choose(w, saving):
    chooser = Gtk.FileChooserNative.new(
        "Save an encrypted backup" if saving else "Open a meeting backup",
        w,
        Gtk.FileChooserAction.SAVE if saving else Gtk.FileChooserAction.OPEN,
        "Choose" if saving else "Open",
        "Cancel",
    )
    chooser.set_local_only(True)
    filetype = Gtk.FileFilter()
    filetype.set_name("Codi Voice meeting backup")
    filetype.add_pattern("*.[cC][oO][dD][iI]")
    chooser.add_filter(filetype)
    if saving:
        chooser.set_current_name(time.strftime("Meeting-%Y-%m-%d-%H%M%S.codi"))
    try:
        if not policy_view.choose(chooser):
            return None
        selected = chooser.get_filename()
    finally:
        chooser.destroy()
    if not selected:
        return None
    path = Path(selected)
    return path.with_name(path.name + ".codi") if saving and path.suffix.lower() != ".codi" else path


def passphrase(w, saving):
    title = "Protect this backup" if saving else "Verify this backup"
    dlg, box, ok = dialog(w, title, "Save backup" if saving else "Verify", width=790)
    if w.compact:
        dlg.get_style_context().add_class("compact")
        box.set_spacing(10)
    if saving:
        heading = add(box, label(w.meetings.store.title(w.meetings.key), "title"))
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        note(
            box,
            "This file includes saved audio and all earlier revisions. Anyone with the file and passphrase can open it. Codi cannot recover a lost passphrase.",
            width=53,
        )
    else:
        add(box, label("Check before restoring", "title"))
        note(
            box,
            "Open only a file you trust. Codi checks the entire backup in private temporary storage before you choose whether to add a project.",
            width=53,
        )
    fields = []
    for prompt in ("New backup passphrase", "Confirm passphrase") if saving else ("Backup passphrase",):
        entry = add(box, Gtk.Entry())
        entry.set_name("person")
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        entry.set_input_hints(Gtk.InputHints.NO_SPELLCHECK)
        entry.set_placeholder_text(prompt)
        entry.get_accessible().set_name(prompt)
        fields.append(entry)
    help_text = note(box, "", width=55)

    def changed(*_):
        text = fields[0].get_text()
        ok.set_sensitive(False)
        try:
            sealed.password(text)
        except ValueError as exc:
            help_text.set_text(str(exc) if saving or text else "Codi never saves this passphrase.")
            return
        if saving and text != fields[-1].get_text():
            help_text.set_text("Enter the same passphrase in both fields.")
            return
        help_text.set_text(
            "Keep the passphrase in a separate safe place."
            if saving
            else "Verification leaves your library unchanged."
        )
        ok.set_sensitive(True)

    for entry in fields:
        entry.connect("changed", changed)
    if saving:
        fields[0].connect("activate", lambda *_: fields[1].grab_focus())
    fields[-1].connect("activate", lambda *_: ok.grab_focus() if ok.get_sensitive() else None)
    changed()
    dlg.show_all()
    fields[0].grab_focus()
    try:
        if dlg.run() == Gtk.ResponseType.OK and ok.get_sensitive():
            return fields[0].get_text()
        return None
    finally:
        for entry in fields:
            entry.set_text("")
        dlg.destroy()


def review(w, verified, days):
    dlg, box, ok = dialog(w, "Backup verified", "Restore a copy", width=810)
    if w.compact:
        dlg.get_style_context().add_class("compact")
        box.set_spacing(12)
    dlg.get_widget_for_response(Gtk.ResponseType.CANCEL).set_label("Verify only")
    info = verified.index.manifest
    heading = add(box, label(info["title"], "title"))
    heading.set_ellipsize(Pango.EllipsizeMode.END)
    date = time.strftime("%b %d, %Y  %H:%M", time.localtime(info["created"]))
    add(box, label(f"Backed up {date} · {verified.index.size / 1024**2:,.1f} MiB", "meta"))
    add(
        box,
        label(
            f"Tracks · {verified.index.tracks}      Revisions · {info['revisions']}      Recordings · {len(info['recordings'])}",
            "recorded",
        ),
    )
    note(
        box,
        "Restore creates a separate project. Audio, notes and earlier versions will be readable in your local library. Codi does not encrypt the working files.",
        width=54,
    )
    note(
        box,
        "New audio retention · "
        + archive.RETENTION[days]
        + ". Text and backup files remain until separately deleted.",
        "notice",
        54,
    )
    dlg.show_all()
    try:
        return dlg.run() == Gtk.ResponseType.OK and ok.get_sensitive()
    finally:
        dlg.destroy()


def preview(w, verified):
    committed = False
    try:
        state = w.meetings
        days = policy.current.retention(w.options["meeting_days"])
        if not review(w, verified, days):
            w.info("Backup verified. No copy added.")
            return

        def work(stop, report):
            try:
                return backup.restore(state.store, verified, days, stop, report)
            finally:
                verified.close()

        def done(key):
            if state.load(key):
                w.info("Restored a separate meeting. Earlier versions are in Projects → History.")

        if not w.busy and not w.closing:
            w.run_job("Restoring a separate project…", work, done, committed=True)
            committed = True
    finally:
        if not committed:
            verified.close()


def begin(w, saving):
    state = w.meetings
    if (
        w.busy
        or w.closing
        or w.mode != "Meeting"
        or not (policy.allowed("files") and policy.allowed("project_backup"))
    ):
        return
    if (not saving and w.settings.warning) or state.checking:
        w.info(w.settings.warning or "Wait until Codi has checked the recording library.")
        return
    if saving and (not state.key or state.recovery):
        w.info("Open a saved meeting before making a backup.")
        return
    path = choose(w, saving)
    if not path:
        return
    if saving and (path.exists() or path.is_symlink()):
        w.info("That filename is already taken. Choose a new name for the backup.")
        return
    secret = passphrase(w, saving)
    if not secret or w.busy or w.closing:
        return
    if saving:
        key = state.key
        w.run_job(
            "Preparing encrypted backup…",
            lambda stop, report: backup.create(state.store, key, path, secret, stop, report),
            lambda _: w.info("Saved and verified the encrypted backup. Keep the passphrase separately."),
            committed=True,
        )
    else:
        w.run_job(
            "Verifying backup…",
            lambda stop, report: backup.verify(path, secret, stop, report),
            lambda verified: preview(w, verified),
            discard=lambda verified: verified.close(),
        )
