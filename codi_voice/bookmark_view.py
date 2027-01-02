"""Name an existing timestamp without stopping a recording or changing any audio."""

from gi.repository import Gtk

from . import audio, bookmark_names, policy
from .ui_parts import add, dialog, label


def edit(owner, folder, mark, *, live=False):
    dlg, box, ok = dialog(owner, "Name bookmark", "Save name", width=680)
    if owner.get_style_context().has_class("compact"):
        dlg.get_style_context().add_class("compact")
    try:
        add(box, label(f"Bookmark {mark.number} · {audio.stamp(mark.when())}", "title"))
        help_text = (
            "The time is already saved. Recording continues unless paused."
            if live
            else "This name stays with the audio in every project using it."
        )
        add(box, label(help_text, "meta", wrap=True)).set_max_width_chars(55)
        entry = add(box, Gtk.Entry())
        entry.get_accessible().set_name("Bookmark name")
        entry.set_placeholder_text("For example, neural networks")
        entry.set_max_length(bookmark_names.LENGTH)
        entry.set_text(mark.label)
        entry.set_name("person")
        entry.connect("activate", lambda *_: dlg.response(Gtk.ResponseType.OK))
        status = add(box, label("Leave blank to keep just the timestamp.", "meta", wrap=True))
        status.set_max_width_chars(55)
        dlg.show_all()
        entry.grab_focus()
        while policy.fresh() and dlg.run() == Gtk.ResponseType.OK:
            if not policy.fresh(force=True):
                break
            try:
                return bookmark_names.rename(folder, mark, entry.get_text())
            except ValueError, OSError, RecursionError:
                status.set_name("notice")
                status.set_text("Could not save the name. Check the recording and available storage.")
        return None
    finally:
        dlg.destroy()


def last(w):
    state = w.capture_state
    if not w.recording or w.mode != "Meeting" or not state.bookmarks or w.closing:
        return
    try:
        marks, issues = bookmark_names.read(state.folder)
        if (
            issues
            or not marks
            or marks[-1].number != len(state.bookmarks)
            or marks[-1].positions != state.bookmarks[-1]
        ):
            raise ValueError()
    except OSError, ValueError, RecursionError:
        w.info("Could not read the latest bookmark. Check Projects after recording.")
        return
    result = edit(w, state.folder, marks[-1], live=True)
    if result is not None and not w.closing and w.recording and w.capture_state is state:
        w.info("Saved the bookmark name." if result else "Kept the timestamp without a name.")
