"""Meeting library, personal notes, source playback and revision review."""

from __future__ import annotations

import sqlite3
import time

from gi.repository import GLib, Gtk, Pango

from . import archive, audio, backup_view, evidence, policy, projects
from .ui_parts import add, button, column, confirm, dialog, editor, label, pad, put, read, row


def short(value):
    return time.strftime("%b %d  %H:%M", time.localtime(value))


def attach_evidence(w):
    view = w.result
    buf = view.get_buffer()
    w.evidence_tag = buf.create_tag("play-quote", foreground="#12593c", underline=Pango.Underline.SINGLE)

    def tap(widget, pos):
        if w.mode != "Meeting" or w.busy:
            return False
        for item in w.meetings.evidence:
            if item["start"] <= pos.get_offset() < item["end"]:
                GLib.idle_add(replay, w, item)
                return True
        return False

    view.tap_action = tap


def highlight(w):
    buf = w.result.get_buffer()
    buf.remove_tag(w.evidence_tag, *buf.get_bounds())
    if w.mode != "Meeting" or not w.notes:
        return
    for item in w.meetings.evidence:
        if item["uid"] and 0 <= item["start"] < item["end"] <= buf.get_char_count():
            buf.apply_tag(
                w.evidence_tag, buf.get_iter_at_offset(item["start"]), buf.get_iter_at_offset(item["end"])
            )


def replay(w, item):
    if w.mode != "Meeting" or w.busy or w.closing or item not in w.meetings.evidence:
        return False
    buf = w.draft.get_buffer()
    position = buf.get_iter_at_offset(item["offset"])
    w.draft.scroll_to_iter(position, 0.04, True, 0, 0.5)
    segment = evidence.clip(item["uid"], w.names.snapshot())
    if segment:
        source, start, seconds = segment
        file = projects.resolve_link(source)
        if file:
            play(w, file, start, seconds, f"{item['category']} · {source['source']} · {source['time']}")
        else:
            w.info("The source recording is no longer available.")
    else:
        w.info("This line came from text. There is no linked recording.")
    return False


def play(w, path, start, length, title):
    w.run_job(
        "Playing " + title,
        lambda stop, _: audio.play(
            path, start, stop, lambda _: None, seconds=length, device=w.options["output"]
        ),
        lambda _: w.info("Finished playing this excerpt."),
    )


def assistant_reply(w, product, reply):
    state = w.meetings
    dlg, body, save = dialog(w, product + " reply", "Add to personal notes", width=840, height=530)
    save.set_sensitive(bool(state.store) and not state.recovery)
    add(body, label("Assistant text can be wrong. It has no linked audio.", "meta", wrap=True))
    box, view, _ = editor("", False, "response")
    add(body, box, True)
    put(view, reply)
    dlg.show_all()
    keep = dlg.run() == Gtk.ResponseType.OK and save.get_sensitive()
    dlg.destroy()
    if not keep or w.closing:
        return
    if state.flush():
        state.memo = (state.memo + "\n\n" if state.memo else "") + product + " · unverified reply\n" + reply
        if state.flush("Saved assistant reply"):
            w.info("Saved in Projects → Notes. Linked quotations are unchanged.")


def review_table(content, rows, categories):
    search = add(content, Gtk.SearchEntry())
    search.set_name("transcript-find")
    search.set_placeholder_text("Search for a quotation to include, move or remove")
    scroll = add(content, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    model = Gtk.ListStore(str, str, str, int)
    view = Gtk.TreeView(model=model)
    view.set_name("quotations")
    view.set_fixed_height_mode(True)
    for i, (caption, width) in enumerate((("Category", 180), ("Source", 185), ("Transcript", 300))):
        cell = Gtk.CellRendererText()
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        cell.set_property("ypad", 11)
        col = Gtk.TreeViewColumn(caption, cell, text=i)
        col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        col.set_fixed_width(width)
        col.set_expand(i == 2)
        view.append_column(col)
    scroll.add(view)
    line = add(content, row())
    select = add(line, Gtk.ComboBoxText(), True)
    select.get_accessible().set_name("Note category")
    for name in (*evidence.SECTIONS, "Remove from notes"):
        select.append_text(name)
    select.set_active(0)

    def assign():
        _, it = view.get_selection().get_selected()
        if it is None:
            return
        pos = evidence.key(rows[model[it][3]])
        category = select.get_active_text()
        if category in evidence.SECTIONS:
            categories[pos] = category
        else:
            categories.pop(pos, None)
        model[it][0] = categories.get(pos, "—")

    apply = add(line, button("Apply", assign))
    apply.set_sensitive(False)

    def changed(selection):
        _, it = selection.get_selected()
        apply.set_sensitive(it is not None)
        if it is not None and model[it][0] in evidence.SECTIONS:
            select.set_active(evidence.SECTIONS.index(model[it][0]))

    view.get_selection().connect("changed", changed)

    def populate(*_):
        query = search.get_text().strip().casefold()
        model.clear()
        for index, item in enumerate(rows):
            category = categories.get(evidence.key(item), "—")
            speaker = (item["time"] or "Text") + " " + item["speaker"]
            if query and query not in (category + " " + speaker + " " + item["quote"]).casefold():
                continue
            model.append((category, speaker, item["quote"], index))

    search.connect("search-changed", populate)
    populate()


def library(w):
    state = w.meetings
    if w.busy or not state.flush():
        return
    state.open_dialog = True
    dlg, body, ok = dialog(
        w, "Meeting projects", "Open project", width=995, height=532 if w.compact else 705
    )
    if w.compact:
        dlg.get_style_context().add_class("compact")
    title = add(body, label(state.store.title(state.key) or "Meeting projects", "title"))
    title.set_ellipsize(Pango.EllipsizeMode.END)
    pages = add(body, Gtk.Notebook(), True)
    problem = add(body, label("", "notice", wrap=True))
    problem.set_no_show_all(True)
    selected = None
    action = []
    store = state.store

    def message(text):
        problem.set_text(text)
        problem.show()

    def page(name):
        content = pad(column(10), 14)
        pages.append_page(content, label(name))
        return content

    def listbox(content):
        scroll = add(content, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.ListBox()
        box.set_name("recordings")
        box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scroll.add(box)
        return box

    def entry(box, name, description, key):
        r = Gtk.ListBoxRow()
        r.key = key
        content = pad(column(2), 11)
        r.add(content)
        for value, style in ((name, "recorded"), (description, "meta")):
            line = add(content, label(value, style, wrap=style == "meta"))
            if style == "meta":
                line.set_max_width_chars(60)
            else:
                line.set_ellipsize(Pango.EllipsizeMode.END)
        box.add(r)
        return r

    def accept(kind, *params):
        action[:] = [kind, *params]
        dlg.response(Gtk.ResponseType.OK)

    projects_page = page("Projects")
    line = add(projects_page, row())
    query = add(line, Gtk.SearchEntry(), True)
    query.set_placeholder_text("Search meeting names, transcripts and notes")
    query.set_name("transcript-find")
    add(line, button("New", lambda: accept("new"), "list-add-symbolic"))
    delete = add(
        line,
        button("Delete", lambda: accept("forget", listing.get_selected_row().key), "user-trash-symbolic"),
    )
    listing = listbox(projects_page)
    listing.set_activate_on_single_click(False)

    def populate(*_):
        for child in listing.get_children():
            listing.remove(child)
        default = None
        for item in store.list(query.get_text()):
            r = entry(listing, item["title"], f"Updated {short(item['updated'])}", item["id"])
            if not default or item["id"] == state.key:
                default = r
        listing.show_all()
        if default:
            listing.select_row(default)
        ok.set_sensitive(bool(default))
        delete.set_sensitive(bool(default))

    query.connect("search-changed", populate)
    listing.connect("row-activated", lambda _, r: accept("open", r.key))
    populate()
    notes = page("Notes")
    name = add(notes, Gtk.Entry())
    name.set_name("person")
    name.set_placeholder_text("Meeting name")
    name.set_max_length(125)
    name.set_text(store.title(state.key))
    name.get_accessible().set_name("Meeting name")
    add(notes, label("Personal notes · saved with this project", "meta"))
    widget, memo, _ = editor("Add a decision, a deadline or a question…")
    add(notes, widget, True)
    put(memo, state.memo)
    items = list(evidence.passages(read(w.draft), w.names.snapshot(), state.evidence))
    original = {evidence.key(e): e["category"] for e in state.evidence}
    changes = original.copy()
    review_page = page("Review")
    review_table(review_page, items, changes)
    if state.recovery:
        notes.set_sensitive(False)
        review_page.set_sensitive(False)
    media = page("Audio")
    add(media, label("Tap a track or bookmark to hear the original audio.", "meta"))
    clips = listbox(media)
    for job in reversed(store.jobs(state.key) if state.key else []):
        try:
            warnings = []
            tracks = projects.tracks_for(job, warnings.append)
        except ValueError, OSError:
            entry(clips, job["folder"], "Audio unavailable", None)
            continue
        description = job["message"] or job["state"]
        if warnings and warnings[0] not in description:
            description = warnings[0] + " · " + description
        for source, path in tracks.items():
            entry(clips, f"{source} · {job['folder']}", description, (path, 0))
            for n, at in enumerate(archive.bookmarks(path.parent), 1):
                entry(clips, f"Bookmark {n} · {audio.stamp(at)}", source, (path, at))
    clips.connect("row-activated", lambda _, r: accept("play", *r.key) if r.key else None)
    revisions = page("History")
    split = add(revisions, row(), True)
    side = add(split, column())
    side.set_size_request(275, -1)
    revs = listbox(side)
    restore = add(side, button("Restore revision", lambda: accept("restore", revs.get_selected_row().key)))
    restore.set_sensitive(False)
    preview, view, _ = editor("Revisions appear after the first edit.", False, "response")
    add(split, preview, True)

    def display(_, r):
        restore.set_sensitive(bool(r))
        if r:
            try:
                doc = store.read(state.key, r.key)
            except projects.Unreadable, sqlite3.Error:
                restore.set_sensitive(False)
                put(view, "This revision is unreadable. Choose an earlier version.")
                return
            put(view, "\n\n".join(doc[k] for k in ("memo", "notes", "text") if doc[k]))

    revs.connect("row-selected", display)
    for revision in store.history(state.key):
        entry(revs, short(revision["created"]), revision["reason"], revision["id"])
    if revs.get_children():
        revs.select_row(revs.get_children()[0])

    if policy.allowed("project_backup") and policy.allowed("files"):
        backup_view.page(w, page("Backups"), accept)

    def change_page(_, widget, index):
        ok.set_label(("Open project", "Save notes", "Save categories", "Done", "Done", "Done")[index])
        ok.set_sensitive(bool(listing.get_selected_row()) if not index else True)

    pages.connect("switch-page", change_page)
    dlg.show_all()
    if state.recovery:
        pages.set_current_page(4)
        message("Restoring creates a new revision. Earlier versions stay in History.")
    try:
        while dlg.run() == Gtk.ResponseType.OK:
            if action and action[0] == "forget":
                target = action[1]
                if not confirm(
                    dlg,
                    "Delete this meeting project?",
                    f"Delete “{store.title(target)}”, all its revisions, notes and unfinished progress? Audio stays in Recordings. This cannot be undone.",
                    "Delete project",
                    risk=True,
                ):
                    action.clear()
                    continue
                try:
                    store.forget(target)
                except (ValueError, OSError, sqlite3.Error) as exc:
                    message(str(exc))
                    action.clear()
                    continue
                break
            if not action and pages.get_current_page() == 0:
                selected = listing.get_selected_row()
                if selected:
                    action[:] = ["open", selected.key]
            title_text = name.get_text().strip()
            note_text = read(memo)
            if not state.recovery and (
                note_text != state.memo
                or title_text
                and title_text != store.title(state.key)
                or changes != original
            ):
                key = state.ensure()
                if title_text:
                    try:
                        store.rename(key, title_text)
                    except ValueError as e:
                        message(str(e))
                        action.clear()
                        continue
                state.memo = note_text
                if changes != original:
                    w.notes, state.evidence = evidence.reviewed(items, changes)
                    w.refresh()
                if not state.flush("Edited notes"):
                    message("Could not save. Check storage.")
                    action.clear()
                    continue
                state.title()
            if (
                action
                and action[0] == "restore"
                and not confirm(
                    dlg,
                    "Restore this revision?",
                    "The current version will remain in History. Recordings are unchanged.",
                    "Restore",
                )
            ):
                action.clear()
                continue
            break
        else:
            return
    finally:
        dlg.destroy()
        state.open_dialog = False
    if not action:
        w.info("Meeting saved.")
    elif action[0] in ("backup", "verify_backup"):
        backup_view.begin(w, action[0] == "backup")
    elif action[0] == "open":
        if state.load(action[1]):
            w.info("Opened the saved meeting.")
    elif action[0] == "new":
        state.new()
    elif action[0] == "forget":
        if action[1] == state.key:
            state.load(None)
        state.next_job()
        w.info("Project deleted. Audio stays in Recordings.")
    elif action[0] == "restore":
        try:
            store.save(state.key, store.read(state.key, action[1]), "Restored revision")
        except OSError, sqlite3.Error, ValueError:
            w.info("Could not restore that version. Check storage or try another revision.")
        else:
            if state.load(state.key):
                w.info("Restored the selected revision. All versions are in History.")
    elif action[0] == "play":
        path, at = action[1:]
        play(w, path, at, None if not at else 20, path.stem + " · " + audio.stamp(at))
