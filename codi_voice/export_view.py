"""Select sections, edit a plain text copy and choose a new destination."""

from __future__ import annotations

import time
from pathlib import Path

from gi.repository import Gtk

from . import exports, policy, policy_view
from .ui_parts import add, button, column, confirm, dialog, editor, label, put, read, row


def destination(owner, mode):
    choice = Gtk.FileChooserNative.new(
        "Save a new text file", owner, Gtk.FileChooserAction.SAVE, "Save new file", "Cancel"
    )
    choice.set_local_only(True)
    choice.set_current_name("Codi " + mode + time.strftime(" %Y-%m-%d %H%M%S") + ".txt")
    try:
        if policy_view.choose(choice):
            name = choice.get_filename()
            return Path(name) if name else None
    finally:
        choice.destroy()
    return None


def save(w):
    if w.busy or w.closing or not policy.allowed("files") or policy.current.shared or w.mode == "Chats":
        return
    state = w.meetings
    if state.open_dialog:
        return
    state.open_dialog = True
    mode = w.mode
    try:
        if mode == "Meeting" and state.previous_notes:
            # Reconcile annotations immediately. Keep export available if the local save fails.
            state.flush()
        parts = exports.sections(
            mode,
            read(w.draft),
            w.dialogue[mode],
            document=state.current() if mode == "Meeting" else None,
            selection=w.selected_text(),
        )
        if not parts:
            w.info("There is no text to save.")
            return
        dlg, body, ok = dialog(w, "Save text", "Review text", width=890, height=510 if w.compact else 660)
        try:
            if w.compact:
                dlg.get_style_context().add_class("compact")
            review(w, mode, parts, dlg, body, ok)
        finally:
            dlg.destroy()
    finally:
        state.open_dialog = False


def review(w, mode, parts, dlg, body, ok):
    tabs = add(body, Gtk.Stack(), True)
    tabs.set_homogeneous(False)
    select = column(12)
    tabs.add_named(select, "options")
    add(select, label("Choose what to save", "title"))
    hint = "Only checked sections go into this plain text copy."
    if mode == "Meeting":
        hint = "A plain text copy. Audio and interactive links stay in Codi."
    add(select, label(hint, "meta"))
    grid = add(select, Gtk.Grid(column_spacing=16, row_spacing=8, column_homogeneous=True), True)
    grid.set_valign(Gtk.Align.START)
    checks = {}
    for i, part in enumerate(parts):
        check = checks[part.name] = Gtk.CheckButton(label=part.name)
        check.set_name("text-section")
        check.set_size_request(-1, 44)
        check.set_active(part.enabled)
        grid.attach(check, i % 2, i // 2, 1, 1)
    numbered = add(select, Gtk.CheckButton(label="Use speaker numbers in transcript and quotation labels"))
    numbered.set_name("numbered")
    has_names = any(part.numbered for part in parts)
    if has_names:
        add(
            select,
            label("Names in spoken words, selections and personal notes can still appear.", "notice"),
        )
    else:
        numbered.set_no_show_all(True)
    page = column(10)
    tabs.add_named(page, "preview")
    top = add(page, row())
    add(top, label("Review the file", "title"), True)
    back = add(top, button("Choose sections", lambda: options(), style="key"))
    warning = add(
        page,
        label("Edit this copy to remove sensitive text. The original stays unchanged.", "meta", wrap=True),
    )
    warning.set_width_chars(42)
    warning.set_max_width_chars(77)
    panel, view, _ = editor("")
    view.get_accessible().set_name("Text to save")
    add(page, panel, True)
    message = add(body, label("", "notice", wrap=True))
    message.set_width_chars(40)
    message.set_max_width_chars(65)
    message.set_no_show_all(True)
    prior = None
    generated = None

    def selected():
        return frozenset(name for name, check in checks.items() if check.get_active())

    def update(*_):
        if tabs.get_visible_child_name() == "options":
            chosen = selected()
            ok.set_sensitive(bool(chosen))
            numbered.set_sensitive(any(part.numbered and part.name in chosen for part in parts))
        else:
            ok.set_sensitive(bool(read(view).strip()))

    def options():
        message.hide()
        tabs.set_visible_child_name("options")
        ok.set_label("Review text")
        update()

    def preview():
        nonlocal prior, generated
        current = selected(), numbered.get_active() and numbered.is_sensitive()
        if current != prior:
            if (
                prior is not None
                and read(view) != generated
                and not confirm(
                    dlg,
                    "Rebuild the preview?",
                    "Changing sections will discard edits you made to this copy. The original stays unchanged.",
                    "Rebuild",
                    risk=True,
                )
            ):
                return
            prior = current
            generated = exports.render(parts, *current)
            put(view, generated)
        message.hide()
        tabs.set_visible_child_name("preview")
        ok.set_label("Choose file…")
        update()

    for check in checks.values():
        check.connect("toggled", update)
    view.get_buffer().connect("changed", update)
    dlg.show_all()
    options()
    if len(parts) == 1 and parts[0].enabled and not has_names:
        back.hide()
        preview()
    while not w.closing and policy.fresh(force=True):
        if dlg.run() != Gtk.ResponseType.OK or w.closing or not policy.fresh(force=True):
            return
        if not ok.get_sensitive():
            continue
        if tabs.get_visible_child_name() == "options":
            preview()
            continue
        path = destination(dlg, mode)
        if path is None:
            continue
        try:
            exports.new_file(path, read(view))
        except FileExistsError:
            message.set_text("That name is in use. Choose another name to keep both files.")
        except exports.SavedWithWarning as exc:
            policy.audit("export", mode)
            w.info(str(exc))
            return
        except ValueError as exc:
            message.set_text(str(exc))
        except OSError, RuntimeError:
            message.set_text("Could not save. Check the location and space, then try again.")
        else:
            policy.audit("export", mode)
            w.info("Saved a new text file.")
            return
        message.show()
