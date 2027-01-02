"""Meeting library, personal notes, source playback and revision review."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from gi.repository import GLib, Gtk, Pango

from . import (
    audio,
    backup_view,
    bookmark_names,
    engine,
    evidence,
    policy,
    presence,
    project_lists,
    projects,
    research_view,
)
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
        play(w, source, start, seconds, f"{item['category']} · {source['source']} · {source['time']}")
    else:
        w.info("This line came from text. There is no linked recording.")
    return False


def play(w, source, start, length, title):
    path = projects.resolve_link(source)
    if not path:
        w.info("The source recording is no longer available.")
        return
    w.run_job(
        "Playing " + title,
        lambda stop, _: audio.play(
            path,
            start,
            stop,
            lambda _: None,
            seconds=length,
            device=w.options["output"],
            expected=source.get("file"),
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


def quote_details(owner, item, links, device):
    """Hear a bounded excerpt without committing or leaving the review."""
    dlg = Gtk.Dialog(title="Review quotation", transient_for=owner, modal=True, destroy_with_parent=True)
    dlg.set_default_size(780, 420)
    if owner.get_style_context().has_class("compact"):
        dlg.get_style_context().add_class("compact")
    dlg.add_button("Back to review", Gtk.ResponseType.CLOSE)
    body = dlg.get_content_area()
    body.set_spacing(12)
    body.set_border_width(20)
    excerpt = evidence.clip(item["id"], links) if item["id"] else None
    description = [item["speaker"] or "Transcript"]
    if excerpt:
        source, start, seconds = excerpt
        description.extend([source["time"], source["source"]])
    heading = add(body, label(" · ".join(description), "title"))
    heading.set_ellipsize(Pango.EllipsizeMode.END)
    if excerpt:
        take = add(body, label(Path(source["path"]).parent.name, "meta"))
        take.set_ellipsize(Pango.EllipsizeMode.END)
    panel, words, _ = editor("", False, "response")
    words.get_accessible().set_name("Full quotation")
    add(body, panel, True)
    put(words, item["quote"])
    controls = add(body, row())
    player = project_lists.Latest(dlg)
    message = add(controls, label("", "meta", wrap=True), True)
    message.set_width_chars(30)
    message.set_max_width_chars(48)

    def done(text):
        listen.set_label("Play excerpt")
        message.set_text(text)

    def toggle():
        if player.current:
            player.cancel()
            done("Stopped.")
            return
        guard = presence.Guard()

        def play_source(stop):
            path = projects.resolve_link(source)
            if not path:
                return "The original audio is missing or has changed."
            if guard.expired():
                return "Stopped."
            try:
                audio.play(
                    path,
                    start,
                    stop,
                    lambda _: None,
                    seconds=seconds,
                    device=device,
                    expected=source.get("file"),
                )
            except engine.Cancelled:
                return "Stopped."
            except (ValueError, RuntimeError) as exc:
                return str(exc)
            return "Finished playing the excerpt."

        listen.set_label("Stop")
        message.set_text("Playing from " + audio.stamp(start))
        player.run(play_source, done, lambda: done("Could not play this excerpt. Check the audio output."))

    if excerpt:
        listen = add(controls, button("Play excerpt", toggle, style="primary"))
        message.set_text("Includes nearby speech for context.")
    else:
        message.set_text("This text has no linked recording.")
    dlg.show_all()
    try:
        dlg.run()
    finally:
        dlg.destroy()


def review_table(content, rows, categories, links, device):
    search = add(content, Gtk.SearchEntry())
    search.set_name("transcript-find")
    search.get_accessible().set_name("Find a quotation")
    search.set_placeholder_text("Search for a quotation to include, move or remove")
    scroll = add(content, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    model = Gtk.ListStore(str, str, str, int)
    view = Gtk.TreeView(model=model)
    view.set_name("quotations")
    view.get_accessible().set_name("Transcript quotations")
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

    def inspect():
        _, it = view.get_selection().get_selected()
        if it is not None:
            quote_details(content.get_toplevel(), rows[model[it][3]], links, device)

    details = add(line, button("View source", inspect))
    details.set_sensitive(False)
    view.connect("row-activated", lambda *_: inspect())

    def changed(selection):
        _, it = selection.get_selected()
        apply.set_sensitive(it is not None)
        details.set_sensitive(it is not None)
        if it is not None and model[it][0] in evidence.SECTIONS:
            select.set_active(evidence.SECTIONS.index(model[it][0]))

    view.get_selection().connect("changed", changed)

    def display(matches):
        model.clear()
        scroll.get_vadjustment().set_value(0)
        for index in matches:
            item = rows[index]
            category = categories.get(evidence.key(item), "—")
            speaker = (item["time"] or "Text") + " " + item["speaker"]
            model.append((category, speaker, item["quote"], index))
        view.set_sensitive(True)

    pages = project_lists.Pages(content, "quotations", display, limit=120)

    def populate(*_):
        query = search.get_text().strip().casefold()
        if not query:
            pages.reset(range(len(rows)))
            return
        matches = []
        for index, item in enumerate(rows):
            category = categories.get(evidence.key(item), "—")
            speaker = (item["time"] or "Text") + " " + item["speaker"]
            if query in (category + " " + speaker + " " + item["quote"]).casefold():
                matches.append(index)
        pages.reset(matches)

    def reset(*_):
        pages.reset(())
        view.set_sensitive(False)

    search.connect("changed", reset)
    search.connect("search-changed", populate)
    populate()


def library(w):
    state = w.meetings
    if w.busy or not state.flush():
        return
    state.open_dialog = True
    try:
        open_library(w, state)
    except OSError, sqlite3.Error, ValueError, OverflowError:
        w.info("Could not open the meeting library. Check storage and try again.")
    finally:
        state.open_dialog = False


def open_library(w, state):
    dlg, body, ok = dialog(
        w, "Meeting projects", "Open project", width=995, height=532 if w.compact else 705
    )
    if w.compact:
        dlg.get_style_context().add_class("compact")
    try:
        action = show_library(w, state, dlg, body, ok)
    finally:
        dlg.destroy()
    state.open_dialog = False
    if action is not None:
        finish_library(w, state, action)


def show_library(w, state, dlg, body, ok):
    initial_title = state.store.title(state.key)
    title = add(body, label(initial_title or "Meeting projects", "title"))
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
    add(line, button("Find passage", lambda: accept("research", query.get_text()), style="key"))
    add(line, button("New", lambda: accept("new"), "list-add-symbolic"))

    def forget():
        chosen = listing.get_selected_row()
        if chosen is not None and chosen.get_parent() == listing:
            accept("forget", chosen.key)

    delete = add(
        line,
        button("Delete", forget, "user-trash-symbolic"),
    )
    listing = listbox(projects_page)
    listing.set_activate_on_single_click(False)

    empty = label("", "meta", align=0.5)
    empty.show()
    listing.set_placeholder(empty)
    lookup = project_lists.Latest(dlg)

    def selection(_, chosen):
        if pages.get_current_page() == 0:
            ok.set_sensitive(bool(chosen))
        delete.set_sensitive(bool(chosen))

    listing.connect("row-selected", selection)

    def show_projects(rows):
        selection(None, project_lists.replace_rows(listing, rows, entry, state.key))

    directory = project_lists.Pages(projects_page, "projects", show_projects)

    def invalidate(*_):
        lookup.cancel()
        empty.set_text("Searching…" if query.get_text() else "Opening projects…")
        directory.reset(())

    def populate(*_):
        text = query.get_text().strip()

        def collect(stop):
            return [
                (item["title"], f"Updated {short(item['updated'])}", item["id"])
                for item in store.list(text, stop=stop)
            ]

        def ready(rows):
            empty.set_text("No matching projects." if text else "No meetings saved yet.")
            index = (
                next((i for i, record in enumerate(rows) if record[2] == state.key), 0) if not text else 0
            )
            directory.reset(rows, index)

        lookup.run(collect, ready, lambda: empty.set_text("Cannot read the project list. Try again."))

    query.connect("changed", invalidate)
    query.connect("search-changed", populate)
    query.get_accessible().set_name("Search meeting projects")
    listing.connect(
        "row-activated", lambda _, r: accept("open", r.key) if r.get_parent() == listing else None
    )
    invalidate()
    populate()
    notes = page("Notes")
    name = add(notes, Gtk.Entry())
    name.set_name("person")
    name.set_placeholder_text("Meeting name")
    name.set_max_length(125)
    name.set_text(initial_title)
    name.get_accessible().set_name("Meeting name")
    add(notes, label("Personal notes · saved with this project", "meta"))
    widget, memo, _ = editor("Add a decision, a deadline or a question…")
    add(notes, widget, True)
    put(memo, state.memo)
    items = []
    original = {evidence.key(e): e["category"] for e in state.evidence}
    changes = original.copy()
    review_page = page("Review")
    if state.recovery:
        notes.set_sensitive(False)
        review_page.set_sensitive(False)
    media = page("Audio")
    add(media, label("Tap a track or bookmark to hear the original audio.", "meta"))
    clips = listbox(media)
    clips_status = label("Opening audio…", "meta", align=0.5)
    clips_status.show()
    clips.set_placeholder(clips_status)
    audio_load = project_lists.Latest(dlg)
    recordings = project_lists.Pages(
        media, "tracks and bookmarks", lambda rows: project_lists.replace_rows(clips, rows, entry)
    )

    def collect_audio(stop):
        rows = []
        for job in reversed(store.jobs(state.key) if state.key else []):
            if stop.is_set():
                break
            try:
                warnings = []
                tracks = projects.tracks_for(job, warnings.append)
            except ValueError, OSError:
                rows.append((job["folder"], "Audio unavailable", None))
                continue
            description = job["message"] or job["state"]
            if warnings and warnings[0] not in description:
                description = warnings[0] + " · " + description
            try:
                marks, issues = bookmark_names.read(next(iter(tracks.values())).parent)
            except OSError, ValueError, RecursionError:
                marks, issues = [], True
            if issues:
                description += " · Check bookmarks"
            for source, path in tracks.items():
                link = dict(
                    source=source, path=str(path), take=job["take"], file=projects.fingerprint(path)
                )
                rows.append((f"{source} · {job['folder']}", description, (link, 0, None)))
                for mark in marks:
                    at = mark.when(source)
                    if at is not None:
                        cue = f"Bookmark {mark.number} · {audio.stamp(at)}"
                        if mark.label:
                            cue += " · " + mark.label
                        rows.append(
                            (
                                cue,
                                f"{source} · {job['folder']}",
                                (dict(link, bookmark=at), max(0, at - 6), 24),
                            )
                        )
        return rows

    def show_clips(rows):
        clips_status.set_text("No recordings in this meeting.")
        recordings.reset(rows)

    clips.connect(
        "row-activated", lambda _, r: accept("play", *r.key) if r.get_parent() == clips and r.key else None
    )
    revisions = page("History")
    split = add(revisions, row(), True)
    side = add(split, column())
    side.set_size_request(275, -1)
    revs = listbox(side)
    revision_load = project_lists.Latest(dlg)
    preview_load = project_lists.Latest(dlg)
    displayed = None

    def restore_selected():
        chosen = revs.get_selected_row()
        if chosen and chosen.get_parent() == revs and chosen.key == displayed:
            accept("restore", displayed)

    restore = add(side, button("Restore revision", restore_selected))
    restore.set_sensitive(False)
    preview, view, _ = editor("Revisions appear after the first edit.", False, "response")
    add(split, preview, True)

    def display(_, r):
        nonlocal displayed
        displayed = None
        restore.set_sensitive(False)
        preview_load.cancel()
        put(view, "Opening revision…" if r else "")
        if not r:
            return
        key = r.key

        def collect(stop):
            doc = store.read(state.key, key)
            return "\n\n".join(doc[k] for k in ("memo", "notes", "text") if doc[k])

        def ready(text):
            nonlocal displayed
            if revs.get_selected_row() == r:
                put(view, text)
                displayed = key
                restore.set_sensitive(True)

        preview_load.run(
            collect, ready, lambda: put(view, "This revision is unreadable. Choose an earlier version.")
        )

    revs.connect("row-selected", display)
    history = project_lists.Pages(
        side, "revisions", lambda rows: project_lists.replace_rows(revs, rows, entry)
    )

    def collect_revisions(stop):
        return [(short(r["created"]), r["reason"], r["id"]) for r in store.history(state.key)]

    if policy.allowed("project_backup") and policy.allowed("files"):
        backup_view.page(w, page("Backups"), accept)

    visited = set()

    def change_page(_, widget, index):
        ok.set_label(("Open project", "Save notes", "Save categories", "Done", "Done", "Done")[index])
        ok.set_sensitive(bool(listing.get_selected_row()) if not index else True)
        if index in visited:
            return
        if index == 2:
            links = w.names.snapshot()
            items.extend(evidence.passages(read(w.draft), links, state.evidence))
            review_table(review_page, items, changes, links, w.options["output"])
            review_page.show_all()
        if index == 3:
            audio_load.run(
                collect_audio, show_clips, lambda: clips_status.set_text("Could not check audio.")
            )
        if index == 4:
            revision_load.run(
                collect_revisions,
                history.reset,
                lambda: message("Could not read meeting history. Reopen Projects to try again."),
            )
        visited.add(index)

    pages.connect("switch-page", change_page)
    dlg.show_all()
    if state.recovery:
        pages.set_current_page(4)
        message("Restoring creates a new revision. Earlier versions stay in History.")

    def persist():
        title_text = name.get_text().strip()
        note_text = read(memo)
        new_title = title_text if title_text and title_text != initial_title else None
        if state.recovery or (note_text == state.memo and not new_title and changes == original):
            return
        updated = state.current()
        updated["memo"] = note_text
        if changes != original:
            updated["notes"], updated["evidence"] = evidence.reviewed(items, changes)
        if new_title:
            store.clean_title(new_title)
        store.save(state.ensure(), updated, "Edited notes", title=new_title)
        state.check_notes()
        state.memo = updated["memo"]
        w.notes, state.evidence = updated["notes"], updated["evidence"]
        state.review_source = updated if state.evidence else None
        state.title()
        w.refresh()

    while dlg.run() == Gtk.ResponseType.OK:
        if not action and pages.get_current_page() == 0:
            selected = listing.get_selected_row()
            if not selected:
                continue
            action[:] = ["open", selected.key]
        try:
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
                if target != state.key:
                    persist()
                store.forget(target)
            else:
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
                persist()
        except ValueError as exc:
            message(str(exc))
        except sqlite3.Error, OSError:
            message("Could not save. Check storage and try again. Your edits are still here.")
        else:
            return action
        action.clear()
    return None


def finish_library(w, state, action):
    store = state.store
    if not action:
        w.info("Meeting saved.")
    elif action[0] in ("backup", "verify_backup"):
        backup_view.begin(w, action[0] == "backup")
    elif action[0] == "open":
        if state.load(action[1]):
            w.info("Opened the saved meeting.")
    elif action[0] == "research":
        research_view.find(w, action[1])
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
        source, at, length = action[1:]
        play(w, source, at, length, source["source"] + " · " + audio.stamp(source.get("bookmark", at)))
