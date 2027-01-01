"""Touch editor for reviewed, local spelling hints."""

from __future__ import annotations

import copy

from gi.repository import Gtk, Pango

from . import policy, vocabulary
from .ui_parts import add, button, column, confirm, dialog, editor, label, put, read, row


def note(box, text, style="meta"):
    info = add(box, label(text, style, wrap=True))
    info.set_max_width_chars(60)
    return info


def project_name(parent, projects):
    dlg, body, ok = dialog(parent, "New project dictionary", "Create", width=640)
    note(
        body, "Choose a short name. A dictionary is a list of words. It grants no access to project files."
    )
    field = add(body, Gtk.Entry())
    field.set_max_length(40)
    field.set_placeholder_text("Project name")
    field.get_accessible().set_name("New dictionary name")

    def validate(*_):
        name = field.get_text().strip()
        ok.set_sensitive(
            vocabulary.clean(name, 40) and name.casefold() not in {p.casefold() for p in projects}
        )

    field.connect("changed", validate)
    validate()
    dlg.show_all()
    try:
        if dlg.run() == Gtk.ResponseType.OK and ok.get_sensitive():
            return field.get_text().strip()
    finally:
        dlg.destroy()


def suggestions(parent, words, compact):
    dlg, body, _ = dialog(
        parent, "Review spellings", "Add checked", width=840, height=495 if compact else 610
    )
    note(
        body,
        "Only checked spellings will be added. Suggestions come from repeated corrections in drafts you copied or pasted.",
    )
    scroll = add(body, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    rows = column(8)
    scroll.add(rows)
    choices = {}
    for heard, preferred in words.suggestions():
        field = add(rows, Gtk.CheckButton())
        content = column(2)
        field.add(content)
        note(content, heard)
        note(content, "→ " + preferred, "status")
        field.get_accessible().set_name(heard + " becomes " + preferred)
        choices[heard, preferred] = field
    warning = note(body, "", "notice")
    dlg.show_all()
    try:
        while dlg.run() == Gtk.ResponseType.OK:
            selected = [(a, b) for (a, b), w in choices.items() if w.get_active()]
            try:
                words.accept(selected)
            except ValueError as error:
                warning.set_text(str(error))
                continue
            return True
    finally:
        dlg.destroy()


def edit(owner):
    if not policy.allowed("dictionary"):
        return
    words = copy.deepcopy(owner.words)
    compact = owner.compact
    dlg, body, _ = dialog(
        owner, "Dictation dictionary", "Save dictionary", width=902, height=542 if compact else 702
    )
    if compact:
        dlg.get_style_context().add_class("compact")
        body.set_spacing(10)
    line = add(body, row(8))
    scope = add(line, Gtk.ComboBoxText(), True)
    scope.get_accessible().set_name("Active dictionary")
    for cell in scope.get_cells():
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        cell.set_property("max-width-chars", 23)
    new = add(line, button("New project", lambda: new_project(), "list-add-symbolic"))
    remove = add(line, button("Remove", lambda: remove_project(), style="plain"))
    note(
        body,
        "Personal words apply to all dictations and voice drafts in Chats. The selected project takes priority. Start with the most important terms.",
    )
    hint = "One spelling per line, like Qwen or QCodex = cue codex | q codecs"
    note(body, hint)
    box, text, _ = editor("Add a spelling…")
    text.get_accessible().set_name("Dictionary terms and spoken alternatives")
    add(body, box, True)
    learn = policy.allowed("learn_words")
    if learn:
        remember = add(body, Gtk.CheckButton(label="Remember corrected word pairs on this device"))
        remember.set_active(words.learn)
        remember.get_accessible().set_description(
            "Offer a spelling after two corrections. Turn off and save to erase suggestions."
        )
        actions = add(body, row(8))
        review = add(actions, button("Review", lambda: check()))
        forget = add(actions, button("Forget suggestions", lambda: purge(), style="plain"))
    warning = note(body, "", "notice")
    updating = False
    names = []

    def draft():
        return words.projects[words.active] if words.active else words.personal

    def store():
        try:
            words.set_current(read(text))
            return True
        except ValueError as error:
            warning.set_text(str(error))
            return False

    def refresh():
        nonlocal updating
        updating = True
        names[:] = ["", *sorted(words.projects, key=str.casefold)]
        scope.remove_all()
        scope.append_text("Personal only")
        for project in names[1:]:
            scope.append_text("Personal + " + project)
        scope.set_active(names.index(words.active))
        updating = False
        put(text, draft())
        remove.set_sensitive(bool(words.active))
        new.set_sensitive(len(words.projects) < 50)
        if learn:
            count = len(words.suggestions())
            review.set_label(f"Review suggestions ({count})")
            review.set_sensitive(bool(count) and remember.get_active())
            forget.set_sensitive(bool(words.candidates))
        warning.set_text("Saved locally as plain text. Avoid passwords and confidential codes.")

    def choose(*_):
        nonlocal updating
        if updating:
            return
        selected = scope.get_active()
        if selected < 0:
            return
        if not store():
            updating = True
            scope.set_active(names.index(words.active))
            updating = False
            return
        words.active = names[selected]
        refresh()

    def new_project():
        if store() and (name := project_name(dlg, words.projects)):
            words.projects[name] = ""
            words.active = name
            refresh()
            text.grab_focus()

    def remove_project():
        name = words.active
        if name and confirm(
            dlg,
            "Remove dictionary?",
            f"Remove the terms and suggestions for {name} when you save? Personal terms stay available.",
            "Remove",
            risk=True,
        ):
            del words.projects[name]
            for key in list(words.candidates):
                if key[0] == name:
                    del words.candidates[key]
            words.active = ""
            refresh()

    def check():
        if store() and suggestions(dlg, words, compact):
            refresh()

    def purge():
        if confirm(
            dlg,
            "Forget all suggestions?",
            "Saving the dictionary will remove all remembered correction pairs. Dictionary entries will stay.",
            "Forget",
            risk=True,
        ):
            words.candidates.clear()
            review.set_label("Review suggestions (0)")
            review.set_sensitive(False)
            forget.set_sensitive(False)

    def remembering(*_):
        review.set_sensitive(bool(words.suggestions()) and remember.get_active())
        warning.set_text(
            "Saves pairs locally after copy or paste. Add a suggestion only after review."
            if remember.get_active()
            else "Saving with this off erases all remembered corrections."
        )

    scope.connect("changed", choose)
    if learn:
        remember.connect("toggled", remembering)
    refresh()
    if words.document and words.document.repair:
        warning.set_text(
            "The dictionary could not be read. Review the defaults before saving. Codi will keep the original separately if it can."
        )
    dlg.show_all()
    try:
        while dlg.run() == Gtk.ResponseType.OK:
            if not store():
                continue
            words.learn = learn and remember.get_active()
            try:
                words.save()
            except ValueError as error:
                warning.set_text(str(error))
                continue
            except OSError:
                warning.set_text("Could not save your dictionary. Check storage and permissions.")
                continue
            owner.words = words
            owner.voice_draft.clear()
            owner.refresh()
            owner.info("Saved dictionary on this computer.")
            break
    finally:
        dlg.destroy()
