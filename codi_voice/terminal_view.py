"""Embedded native client. The server retains control of prompts and approvals."""

from __future__ import annotations

import os
import signal
import threading

import gi
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from . import chats, desktop, native, paths, policy, touch
from .ui_parts import add, button, column, confirm, dialog, editor, label, pad, put, read, row

try:
    gi.require_version("Vte", "2.91")
    from gi.repository import Vte
except ValueError, ImportError:
    Vte = None


def later(fn, *args):
    def main():
        fn(*args)
        return False

    GLib.idle_add(main)


def background(fn):
    threading.Thread(target=fn, name="terminal-close", daemon=False).start()


def color(value):
    shade = Gdk.RGBA()
    shade.parse(value)
    return shade


def clean(text):
    # A voice paste is always one printable line. Only a deliberate Enter submits it.
    return desktop.single_line(text)


class Terminal:
    def __init__(self, book, link, key):
        self.book = book
        self.link = link
        self.key = key
        self.pid = None
        self.ended = False
        self.screen = row(0)
        self.screen.set_name("console")
        term = self.term = add(self.screen, Vte.Terminal(), True)
        term.set_name("native-client")
        term.get_accessible().set_name(f"{link.product} terminal on {link.connection.machine.name}")
        term.set_color_background(color("#112723"))
        term.set_color_foreground(color("#f3f6ee"))
        term.set_color_cursor(color("#dbfa9c"))
        term.set_color_highlight(color("#3b7561"))
        term.set_color_highlight_foreground(color("#ffffff"))
        term.set_scroll_unit_is_pixels(True)
        term.set_enable_fallback_scrolling(False)
        term.set_allow_hyperlink(False)
        term.set_enable_sixel(False)
        term.set_mouse_autohide(True)
        term.set_scrollback_lines(6000)
        term.set_scroll_on_output(False)
        term.set_scroll_on_keystroke(True)
        term.set_audible_bell(False)
        term.set_size(30, 5)
        font = Pango.FontDescription.from_string("DejaVu Sans Mono")
        font.set_absolute_size((17 if book.pane.owner.compact else 20) * Pango.SCALE)
        term.set_font(font)
        term.set_font_scale(min(book.pane.owner.appearance.scale, 1.5))
        add(self.screen, Gtk.Scrollbar.new(Gtk.Orientation.VERTICAL, term.get_vadjustment()))
        self.swipe = touch.Swipe(term, term.get_vadjustment(), lambda *_: term.grab_focus())
        term.connect("child-exited", self.exited)
        term.connect("selection-changed", lambda *_: book.selection())
        book.stack.add_named(self.screen, "term" + str(id(self)))
        self.screen.show_all()

    def spawn(self):
        args, home = self.link.command()
        env = [f"CODEX_HOME={home}", "TERM=xterm-256color", "COLORTERM=truecolor"]
        # The native renderer connects to the selected daemon via a private
        # Unix socket. No provider password or API key travels in its argv.
        self.term.spawn_async(
            Vte.PtyFlags.DEFAULT,
            str(paths.WORK),
            args,
            env,
            GLib.SpawnFlags.DEFAULT,
            None,
            None,
            7000,
            None,
            self.spawned,
            None,
        )

    def spawned(self, term, pid, error, *_):
        if error or pid < 1:
            self.link.error = "The terminal could not open. Check the installed client."
            self.exited(term, 1)
            return
        self.pid = pid
        if self.ended:
            self.stop_client()
        elif self.book.current is self:
            term.grab_focus()

    def stop_client(self):
        if self.pid:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            self.pid = None

    def exited(self, _, status):
        self.pid = None
        if self.ended:
            return
        self.book.remove(self)
        if not self.book.pane.owner.closing:
            self.book.pane.owner.info(
                self.link.error
                or (
                    "Terminal disconnected. Reopen the chat to reconnect." if status else "Terminal closed."
                )
            )

    def close(self):
        if self.ended:
            return
        self.ended = True
        self.swipe.cancel()
        self.stop_client()
        self.screen.destroy()
        background(self.link.close)


class TerminalBook:
    def __init__(self, pane, sheet):
        self.pane = pane
        self.enabled = policy.allowed("terminal") and Vte is not None
        self.expanded = False
        self.active = []
        self.current = None
        self._syncing = False
        self.stack = add(sheet, Gtk.Stack(), True)
        self.stack.set_homogeneous(False)
        self.stack.add_named(pane.transcript_box, "reader")
        self.landing = pad(column(8), 4)
        self.landing.set_valign(Gtk.Align.CENTER)
        self.stack.add_named(self.landing, "launch")
        self.explain = add(self.landing, label("", "meta", wrap=True, align=0.5))
        self.explain.set_max_width_chars(55)
        self.explain.set_justify(Gtk.Justification.CENTER)
        self.launch = add(
            self.landing, button("Open terminal", self.open, "utilities-terminal-symbolic", "primary")
        )
        self.launch.set_halign(Gtk.Align.CENTER)
        keys = self.keys = add(sheet, row(5))
        keys.set_name("terminal-keys")
        for name, value in (
            ("Esc", b"\x1b"),
            ("Tab", b"\t"),
            ("↑", b"\x1b[A"),
            ("↓", b"\x1b[B"),
            ("←", b"\x1b[D"),
            ("→", b"\x1b[C"),
            ("Ctrl+C", b"\x03"),
            ("Enter", b"\r"),
        ):
            b = add(keys, button(name, lambda code=value: self.keypress(code), style="key"), True)
            b.get_accessible().set_name(
                dict(zip("↑↓←→", ["Up", "Down", "Left", "Right"], strict=True)).get(name, name)
            )
        add(keys, button("Close", self.dismiss, "window-close-symbolic", "key"))

    def sync(self):
        if self._syncing:
            return
        self._syncing = True
        try:
            self._sync()
        finally:
            self._syncing = False

    def _sync(self):
        p = self.pane
        w = p.owner
        chat = p.view.chat if p.view else None
        blocked = bool(p.archived or (chat and chat.child))
        self.current = next((s for s in self.active if s.key == p.key and not s.ended), None)
        terminal = bool(self.enabled and not blocked)
        live = self.current if terminal else None
        if not live and self.expanded:
            self.expand(False)
        self.stack.set_visible_child(
            live.screen if live else self.landing if terminal else p.transcript_box
        )
        self.keys.set_visible(bool(live))
        self.keys.set_sensitive(not w.busy)
        p.keyboard.set_visible(bool(live))
        p.keyboard.set_sensitive(not w.busy)
        p.clear_draft.set_visible(bool(terminal and read(p.draft).strip()))
        p.clear_draft.set_sensitive(not w.busy)
        p.switcher.set_visible(not blocked and policy.allowed("terminal"))
        p.switcher.set_label("Transcript" if terminal else "Terminal")
        p.switcher.set_sensitive(not w.busy)
        p.expand.set_visible(bool(live))
        p.expand.set_sensitive(not w.busy)
        p.earlier.set_visible(bool(not terminal and p.view and p.view.cursor))
        p.reload_chat.set_visible(bool(not terminal and chat))
        p.speak.set_visible(not terminal)
        p.copy.set_visible(bool(not terminal or live))
        if terminal:
            p.copy.set_sensitive(bool(live and live.term.get_has_selection() and not w.busy))
            p.notice.set_visible(False)
            p.compose.set_visible(bool(read(p.draft).strip()) and not self.expanded)
            p.primary.set_visible(bool(live and read(p.draft).strip()))
            p.primary.set_label("Insert text")
            p.primary.set_sensitive(
                bool(
                    live
                    and live.link.binding.attached
                    and live.link.binding.input_version() is not None
                    and not w.busy
                    and read(p.draft).strip()
                )
            )
            self.launch.set_sensitive(not w.busy and Vte is not None)
            self.launch.set_label("Resume terminal" if chat else f"Open {p.product} terminal")
            name = chat.cwd if chat else p.machine.scope.cwd
            folder = p.friendly(name)
            short = folder if len(folder) <= 55 else "…" + folder[-54:]
            note = (
                "Continue this chat in its original project."
                if chat
                else "New chats can edit the selected folders."
            )
            self.explain.set_text(
                f"{p.product} on {p.machine.name}    ·    {short}\n{note}"
                if Vte is not None
                else "Install gir1.2-vte-2.91 to use the terminal. Transcript is available."
            )
            if live:
                live.term.set_input_enabled(not w.busy and not w.select_text.get_active())
        else:
            p.notice.set_visible(True)
        p.owner.chat_new.set_sensitive(not w.busy and policy.allowed("agent_tasks"))

    def expand(self, value=None):
        p = self.pane
        self.expanded = not self.expanded if value is None else value
        p.sidebar.set_visible(not self.expanded)
        p.owner.tabs_box.set_visible(not self.expanded)
        p.owner.top_box.set_visible(not self.expanded)
        p.expand.set_label("Restore" if self.expanded else "Expand")
        if self.expanded:
            p.owner.select_text.set_active(False)
        self.sync()

    def selection(self):
        if self.current and self.enabled and self.pane.owner.mode == "Chats":
            self.pane.copy.set_sensitive(self.current.term.get_has_selection())

    def keyboard(self):
        """Toggle the optional desktop keyboard without blocking the terminal."""
        w = self.pane.owner
        if not self.current or not self.enabled or w.busy:
            return
        w.select_text.set_active(False)
        self.current.term.grab_focus()

        def ready(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error:
                if not w.closing:
                    w.info("Onboard is unavailable. Use Dictate or a physical keyboard.")

        try:
            Gio.bus_get_sync(Gio.BusType.SESSION).call(
                "org.onboard.Onboard",
                "/org/onboard/Onboard/Keyboard",
                "org.onboard.Onboard.Keyboard",
                "ToggleVisible",
                None,
                None,
                Gio.DBusCallFlags.NONE,
                3500,
                None,
                ready,
            )
        except GLib.Error:
            w.info("Cannot reach the desktop keyboard. Use Dictate or a physical keyboard.")

    def clear_draft(self):
        p = self.pane
        if not p.owner.busy and confirm(
            p.owner,
            "Clear voice draft?",
            "Remove the uninserted text for this chat?",
            "Clear draft",
            risk=True,
        ):
            put(p.draft, "")
            p.drafts.pop(p.key, None)
            if self.current:
                self.current.term.grab_focus()

    def copy_text(self):
        if self.current and self.enabled:
            return self.current.term.get_text_selected(Vte.Format.TEXT) or ""
        return ""

    def keypress(self, value):
        if self.current and self.enabled and not self.pane.owner.busy:
            self.pane.owner.select_text.set_active(False)
            self.current.term.grab_focus()
            self.current.term.feed_child(value)

    def toggle(self):
        p = self.pane
        if p.owner.busy or not policy.allowed("terminal"):
            return
        self.enabled = not self.enabled
        p._render()
        if self.enabled and self.current:
            if p.owner.compact:
                self.expand(True)
            self.current.term.grab_focus()
        elif not self.enabled and p.view:
            p.refresh()

    def open(self):
        p = self.pane
        w = p.owner
        if w.busy or self.current or Vte is None or p.archived or not policy.allowed("terminal"):
            return
        shown = p.view.chat if p.view else None
        target = p.endpoint()
        key = p.key
        scope = p.machine.scope
        if (
            not shown
            and len(scope.roots) > 1
            and not confirm(
                w,
                "Open a writable session?",
                f"{p.product} on {p.machine.name} can edit these project folders.\n"
                + "\n".join(scope.roots),
                "Open terminal",
            )
        ):
            return

        def notify(link, kind, item):
            later(self.event, link, kind, item)

        def prepare(stop, _):
            link = native.TerminalLink(target, scope, shown, stop, notify)
            if stop.is_set() or w.closing:
                link.close()
            return link

        def opened(link):
            if w.closing or p.key != key or link.closed:
                background(link.close)
                return
            try:
                term = Terminal(self, link, key)
                self.active.append(term)
                self.expand(w.compact)
                term.spawn()
                w.info("Terminal input goes directly to the native client. Review its prompts here.")
            except (RuntimeError, OSError, ValueError, GLib.Error, TypeError) as exc:
                if self.current and self.current.link is link:
                    self.remove(self.current)
                else:
                    background(link.close)
                w.info(
                    str(exc) if isinstance(exc, RuntimeError) else "Could not start the native terminal."
                )

        w.run_job("Connecting to the native client…", prepare, opened, remote=p.product)

    def event(self, link, kind, item):
        p = self.pane
        if p.owner.closing or link.closed:
            return
        term = next((s for s in self.active if s.link is link), None)
        if not term:
            return
        selected = term is self.current
        if kind == "disconnected":
            self.remove(term)
            if selected and p.owner.mode == "Chats":
                p.cancel_watch()
                p.owner.info(item)
        elif kind == "error" and selected:
            p.owner.info(item)
        elif kind == "attached":
            old = term.key
            term.key = item.key
            if old != item.key and old[-1] is None and old in p.drafts:
                p.drafts[item.key] = p.drafts.pop(old)
            if (
                not selected
                and p.machine.key == item.host
                and p.product == item.product
                and not p.archived
                and not p.search
                and (not p.machine.scope.selected or item.cwd == p.machine.scope.selected)
            ):
                p.entries = [item] + [e for e in p.entries if e.key != item.key]
                p._rows()
            if selected and (not p.view or p.view.chat.key != item.key):
                if p.view:
                    p._remember()
                    put(p.draft, p.drafts.get(item.key, ""))
                p.view = chats.History(item, (), None)
                p.waiting = None
                p.entries = [item] + [e for e in p.entries if e.key != item.key]
                p._rows()
                p._render()
                term.term.grab_focus()
            elif selected:
                self.sync()
        elif kind == "prompt" and selected and p.view and item == p.view.chat.id:
            p.sync()
            p.watch(immediate=True, force=True)
        elif kind == "changed" and selected and p.view and item == p.view.chat.id:
            if p.owner.mode == "Chats" and not p.owner.busy:
                p.owner.info("Checking the latest turn…")
            p.watch(immediate=True, force=True)

    def insert(self):
        p = self.pane
        w = p.owner
        term = self.current
        if not term or not term.link.binding.attached or w.busy:
            return
        version = term.link.binding.input_version()
        if version is None:
            w.info("Answer the current terminal prompt first. Your draft is still here.")
            return
        dest = term.key
        dlg, body, _ = dialog(w, "Review terminal text", "Insert text", width=825, height=450)
        add(
            body,
            label(
                f"{p.product} on {p.machine.name}    ·    {p.friendly(term.link.binding.attached.cwd)}",
                "meta",
                wrap=True,
            ),
        )
        add(
            body,
            label(
                "This places one line in the terminal. Check the prompt first. Press Enter separately when ready.",
                "notice",
                wrap=True,
            ),
        ).set_max_width_chars(55)
        field, edit, _ = editor()
        add(body, field, True)
        put(edit, clean(read(p.draft)))
        dlg.show_all()
        try:
            if dlg.run() != Gtk.ResponseType.OK:
                return
            value = clean(read(edit))
        finally:
            dlg.destroy()
        if (
            not value
            or term.ended
            or self.current is not term
            or term.key != dest
            or term.link.closed
            or term.link.binding.input_version() != version
            or term.link.binding.attached.key != dest
        ):
            w.info("Terminal changed. Your draft is still here.")
            return
        w.select_text.set_active(False)
        term.term.paste_text(value)
        put(p.draft, "")
        p.drafts.pop(dest, None)
        term.term.grab_focus()
        w.info("Inserted. Check the terminal before pressing Enter.")

    def dismiss(self):
        term = self.current
        if term and confirm(
            self.pane.owner,
            "Close this terminal?",
            "Unsent terminal input will be lost. The app server may keep working. Use the native interrupt control to stop a task.",
            "Close terminal",
            risk=True,
        ):
            self.remove(term)

    def remove(self, term):
        if term in self.active:
            self.active.remove(term)
        if self.current is term:
            self.current = None
        term.close()
        if not self.pane.owner.closing:
            self.sync()
            self.pane._rows()

    def close(self):
        for term in self.active[:]:
            self.remove(term)
