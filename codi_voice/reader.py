"""Expand just the selected pane without copying or replacing any buffers."""

from __future__ import annotations

from .ui_parts import add, button, label, read, row


class Reader:
    def __init__(self, w, paper, header, buttons, side):
        self.w = w
        self.side = side
        self.header = header
        self.active = False
        self.current = None
        self.expand = add(buttons, button("Expand", self.toggle, None, "plain"))
        self.expand.get_accessible().set_description("Read one pane at a time. Press F11 to restore.")
        self.bar = add(paper, row(8))
        self.first = add(
            self.bar, button("Draft", lambda: self.display(w.draft), style="scope", toggle=True)
        )
        self.second = add(
            self.bar, button("Answer", lambda: self.display(w.result), style="scope", toggle=True)
        )
        add(self.bar, label(""), True)
        self.smaller = add(self.bar, button("−", lambda: self.resize(-1)))
        self.smaller.get_accessible().set_name("Smaller reading text")
        self.size = add(self.bar, label("", "meta"))
        self.larger = add(self.bar, button("+", lambda: self.resize(1)))
        self.larger.get_accessible().set_name("Larger reading text")
        self.speak = add(
            self.bar, button("Read aloud", w.read_aloud, "audio-volume-high-symbolic", "plain")
        )
        self.done = add(self.bar, button("Restore", self.close, "view-restore-symbolic", "primary"))
        self.syncing = False

    def resize(self, step):
        self.w.appearance.zoom(step)
        self.zoom_label()

    def zoom_label(self):
        size = int(self.w.appearance.value)
        self.smaller.set_sensitive(size > 100)
        self.larger.set_sensitive(size < 200)
        self.size.set_text(str(size) + "%")

    def toggle(self):
        w = self.w
        if w.mode == "Chats" or w.busy:
            return
        if self.active:
            self.close()
            return
        if not read(w.draft).strip() and not read(w.result).strip():
            w.info("Add some text before expanding the reading area.")
            return
        w.select_text.set_active(False)
        w.hands.set_active(False)
        w.finder.close()
        self.active = True
        self.first.set_label("Transcript" if w.mode == "Meeting" else "Draft")
        self.second.set_label("Notes" if w.mode == "Meeting" else "Answers")
        for widget in (w.top_box, w.tabs_box, self.side, self.header, w.writing, w.text_actions):
            widget.hide()
        self.bar.show()
        self.display(w.result if read(w.result).strip() else w.draft)
        w.info("Reading view. F11 or Escape restores editing.")

    def display(self, view):
        if not self.active or self.syncing:
            return
        self.current = view
        self.sync()
        view.grab_focus()
        view.scroll_to_mark(view.get_buffer().get_insert(), 0.05, False, 0, 0)

    def sync(self):
        w = self.w
        if not self.active:
            self.bar.hide()
            return
        self.syncing = True
        try:
            if not w.result.get_buffer().get_char_count():
                self.current = w.draft
            w.writing.hide()
            w.draft_box.set_visible(self.current is w.draft)
            w.result_box.set_visible(self.current is w.result)
            self.first.set_active(self.current is w.draft)
            self.second.set_active(self.current is w.result)
            self.first.set_visible(w.draft.get_buffer().get_char_count() > 0 or self.current is w.draft)
            self.second.set_visible(w.result.get_buffer().get_char_count() > 0)
            self.speak.set_sensitive(not w.busy and self.current.get_buffer().get_char_count() > 0)
            self.zoom_label()
            w.draft.set_editable(False)
        finally:
            self.syncing = False

    def close(self):
        if not self.active:
            return
        w = self.w
        self.active = False
        self.bar.hide()
        for widget in (w.top_box, w.tabs_box, self.side, self.header, w.draft_box, w.text_actions):
            widget.show()
        w.refresh()
        if self.current.get_mapped():
            self.current.grab_focus()
        if not w.busy:
            w.info("Restored the workspace.")
