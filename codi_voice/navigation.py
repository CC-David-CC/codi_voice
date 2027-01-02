"""Keyboard equivalents for touch navigation. Never forward a key to a different app."""

from __future__ import annotations

from gi.repository import Gdk, Gtk

from . import meeting_view, policy, research_view, speakers
from .ui_parts import add, button, column, label, pad, read, row

CTRL = Gdk.ModifierType.CONTROL_MASK
SHIFT = Gdk.ModifierType.SHIFT_MASK
ALT = Gdk.ModifierType.MOD1_MASK
RETURN = (Gdk.KEY_Return, Gdk.KEY_KP_Enter)


def cycle(w, direction):
    if w.numbers.active:
        p = w.numbers
        targets = [p.back, *p.buttons[:1], p.prev, p.next, p.field, p.review, p.mic]
    elif w.reader.active:
        r = w.reader
        targets = [r.current, r.first, r.second, r.smaller, r.larger, r.speak, r.done]
    elif w.mode == "Chats":
        p = w.chat
        targets = [p.draft, p.transcript, p.query, p.location, p.switcher, p.mic, p.primary]
    else:
        targets = [w.draft, w.result, w.mic, w.primary]
        if w.mode == "Screen":
            targets[1:1] = [w.preview, w.numbers_button]
        elif w.mode == "Meeting":
            targets.extend((w.projects_button, w.find_button))
    targets.extend((w.tabs[w.mode], w.library, w.pref))
    targets = [v for v in targets if v.get_mapped() and v.is_sensitive() and v.get_can_focus()]
    if not targets:
        return
    focus = w.get_focus()
    n = targets.index(focus) + direction if focus in targets else (0 if direction == 1 else -1)
    targets[n % len(targets)].grab_focus()


def seek(w, direction, times):
    items = w.meetings.evidence
    if times or not items:
        view = w.draft
        keys = w.names.bindings()
        points = [
            (*match.span("time"), "Recording")
            for match in speakers.TIMED.finditer(read(view))
            if w.names.linked(match, keys)
        ]
    else:
        view = w.result
        points = [(item["start"], item["end"], item["category"]) for item in items]
    if not points:
        w.info("No linked timestamps yet. Choose a recorded transcript or make meeting notes.")
        return
    buf = view.get_buffer()
    here = buf.get_iter_at_mark(buf.get_insert()).get_offset()
    order = range(len(points)) if direction == 1 else range(len(points) - 1, -1, -1)
    index = next(
        (n for n in order if not view.is_focus() or (points[n][0] - here) * direction > 0), order[0]
    )
    start, end, kind = points[index]
    if w.reader.active:
        w.reader.display(view)
    view.grab_focus()
    buf.select_range(buf.get_iter_at_offset(start), buf.get_iter_at_offset(end))
    view.scroll_to_mark(buf.get_insert(), 0.04, True, 0, 0.5)
    w.info(f"{kind} · {index + 1} of {len(points)}. Alt+Enter plays the source.")


def source(w, edit=False):
    if edit and w.reader.active:
        w.info("Restore the workspace to edit a speaker.")
        return
    if w.result.is_focus() and not edit:
        buf = w.result.get_buffer()
        pos = buf.get_iter_at_mark(buf.get_insert())
        for item in w.meetings.evidence:
            if item["start"] <= pos.get_offset() < item["end"]:
                meeting_view.replay(w, item)
                return
        w.info("Press F7 to choose a note first.")
        return
    if not w.draft.is_focus():
        w.info("Focus the transcript with F6 or choose a timestamp with F9.")
        return
    buf = w.draft.get_buffer()
    pos = buf.get_iter_at_mark(buf.get_insert())
    pos.set_line_offset(0)
    at = pos.get_offset()
    text = read(w.draft)
    if edit:
        if speakers.HEADER.match(text, at):
            w.names.edit(at)
        else:
            w.info("Put the caret on a line with a speaker label.")
    else:
        match = speakers.TIMED.match(text, at)
        uid = w.names.linked(match, w.names.bindings()) if match else None
        if uid:
            w.names.preview(uid)
        else:
            w.info("No audio is linked to this line. F9 finds the next timestamp.")


def shortcuts(w):
    if w.busy:
        return
    dlg = Gtk.Dialog(title="Keyboard shortcuts", transient_for=w, modal=True, destroy_with_parent=True)
    if w.compact:
        dlg.get_style_context().add_class("compact")
    dlg.set_default_size(800, 500 if w.compact else 690)
    body = dlg.get_content_area()
    body.set_spacing(10)
    body.set_border_width(18)
    top = add(body, row())
    add(top, label("Keyboard shortcuts", "title"), True)
    close = add(
        top,
        button("Done", lambda: dlg.response(Gtk.ResponseType.CLOSE), "window-close-symbolic", "primary"),
    )
    scroll = add(body, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    entries = pad(column(9), 6)
    scroll.add(entries)

    def pair(keys, action):
        line = add(entries, row(12))
        name = add(line, label(keys, "badge", align=0.5))
        name.set_size_request(213 if w.compact else 254, -1)
        add(line, label(action, wrap=True), True).set_max_width_chars(34)

    pair("F6   ·   Shift+F6", "Move between sections in either direction")
    pair("Tab   ·   Shift+Tab", "Move between controls")
    pair("Ctrl+1 to 5", "Switch modes in the order shown")
    pair("Ctrl+,", "Open Settings")
    pair("F11", "Expand or restore the reading area outside Chats")
    pair("Ctrl +   ·   Ctrl −", "Zoom text in or out. Ctrl+0 restores your saved size.")
    if policy.allowed("microphone"):
        pair("F8", "Start or finish a voice turn")
    pair("Esc", "Stop the current operation or close a dialog")
    pair("Ctrl+Enter", "Use the main action in the current mode")
    add(entries, label("Meeting", "recorded"))
    pair("Ctrl+F", "Find a word or timestamp")
    pair("Ctrl+Shift+F", "Find passages and bookmarks across meetings")
    pair("F7   ·   Shift+F7", "Next or previous note, or a timestamp if there are no notes")
    pair("F9", "Next linked timestamp. Add Shift for the previous one.")
    pair("Alt+Enter", "Play the selected note or the transcript line at the caret")
    pair("Alt+S", "Review the speaker on the current transcript line")
    if policy.allowed("control"):
        add(entries, label("Screen", "recorded"))
        pair(
            "Show numbers",
            "Use the Screen button or say Show numbers. Type a number and press Enter to review. Page Up and Page Down change groups. Escape goes back.",
        )
        pair("Arrows", "Move the marker on a focused preview. Add Shift for finer steps.")
        pair("Enter", "Open the marker review. Tab to choose an action or Esc to cancel.")
    if policy.allowed("terminal") and policy.current.providers:
        add(entries, label("Terminal", "recorded"))
        pair("Ctrl+Shift+F6", "Return to chat controls. Other keys go to the native client.")
    dlg.show_all()
    close.grab_focus()
    try:
        dlg.run()
    finally:
        dlg.destroy()


def shortcut(w, event):
    key = event.keyval
    modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
    focus = w.get_focus()
    if focus is not None and focus.get_name() == "native-client":
        if key == Gdk.KEY_F6 and modifiers == CTRL | SHIFT:
            for target in (w.chat.draft, w.chat.switcher, w.cancel, w.chat.expand):
                if target.get_mapped() and target.is_sensitive():
                    target.grab_focus()
                    break
            return True
        # Let the native client see all its key combinations.
        return False
    if w.busy:
        return None
    if w.appearance.adjust(event):
        if w.reader.active:
            w.reader.zoom_label()
        return True
    if w.reader.active and key == Gdk.KEY_Escape:
        w.reader.close()
    elif w.reader.active and modifiers == CTRL and key in RETURN:
        w.info("Restore the workspace to use the main action.")
    elif w.reader.active and modifiers == CTRL and key in (Gdk.KEY_f, Gdk.KEY_F):
        w.reader.close()
        return None
    elif key == Gdk.KEY_F11 and not modifiers and w.mode != "Chats":
        w.reader.toggle()
    elif key == Gdk.KEY_F1 and not modifiers:
        shortcuts(w)
    elif key == Gdk.KEY_F6 and modifiers in (0, SHIFT):
        cycle(w, -1 if modifiers & SHIFT else 1)
    elif modifiers == CTRL and Gdk.KEY_1 <= key <= Gdk.KEY_5:
        choices = [name for name, tab in w.tabs.items() if tab.get_visible()]
        index = key - Gdk.KEY_1
        if index < len(choices):
            w.choose(choices[index])
            if w.mode == choices[index] and not w.busy:
                if w.mode == "Chats":
                    cycle(w, 1)
                else:
                    w.draft.grab_focus()
    elif modifiers == CTRL and key == Gdk.KEY_comma:
        w.preferences()
    elif w.mode == "Meeting" and modifiers == CTRL | SHIFT and key in (Gdk.KEY_f, Gdk.KEY_F):
        w.reader.close()
        research_view.find(w)
    elif w.mode == "Meeting" and key in (Gdk.KEY_F7, Gdk.KEY_F9) and modifiers in (0, SHIFT):
        seek(w, -1 if modifiers & SHIFT else 1, key == Gdk.KEY_F9)
    elif w.mode == "Meeting" and modifiers == ALT and key in RETURN:
        source(w)
    elif w.mode == "Meeting" and not modifiers and key in RETURN and w.result.is_focus():
        source(w)
    elif w.mode == "Meeting" and modifiers == ALT and key in (Gdk.KEY_s, Gdk.KEY_S):
        source(w, True)
    else:
        return None
    return True
