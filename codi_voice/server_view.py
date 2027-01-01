"""Named computers and project folders. Remote checks run off the GTK thread."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path, PurePosixPath

from gi.repository import Gtk, Pango

from . import bridge, policy, policy_view, servers
from .terminal_view import background, later
from .ui_parts import add, button, column, confirm, dialog, label, pad, row
from .workspace import Scope, directory


def roots(body, folders):
    scroll = add(body, Gtk.ScrolledWindow())
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(38 if len(folders) == 1 else 88)
    box = column(4)
    for value in folders:
        add(box, label(value, "meta"))
    scroll.add(box)


def connect_machine(parent):
    dlg, body, _ = dialog(parent, "Connect another computer", "Check SSH", width=735)
    add(body, label("Connect over SSH", "title"))
    name = add(body, Gtk.Entry())
    name.set_placeholder_text("Display name")
    name.set_max_length(32)
    alias = add(body, Gtk.Entry())
    alias.set_placeholder_text("SSH alias or user@host")
    alias.set_max_length(160)
    add(
        body,
        label(
            "Use an existing SSH connection with key login and a trusted host key. Codi uses each server’s own login. It stores the alias and selected folders on this device.",
            "meta",
            wrap=True,
        ),
    ).set_max_width_chars(52)
    dlg.show_all()
    try:
        if dlg.run() == Gtk.ResponseType.OK:
            return name.get_text(), alias.get_text()
    finally:
        dlg.destroy()


def locations(p):
    w = p.owner
    if w.busy:
        return
    dlg, body, apply = dialog(
        w, "Computer and projects", "Use selection", width=930, height=524 if w.compact else 688
    )
    if w.compact:
        dlg.get_style_context().add_class("compact")
    body.set_spacing(9 if w.compact else 12)
    controls = add(body, row(7))
    hosts = add(controls, Gtk.ComboBoxText(), True)
    hosts.get_accessible().set_name("Computer")
    for cell in hosts.get_cells():
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        cell.set_property("max-width-chars", 26)
    available = p.machines.known.copy()
    for key, m in available.items():
        hosts.append(key, m.name + (" · " + m.alias if m.alias else ""))
    hosts.set_active_id(p.machine.key)
    project = add(body, row(8))
    project.set_homogeneous(True)
    all_button = add(
        project, button("All projects", lambda: set_scope(""), style="scope", toggle=True), True
    )
    single = add(
        project,
        button(
            "Single project",
            lambda: set_scope(current["folder"] or current["machine"].scope.base),
            style="scope",
            toggle=True,
        ),
        True,
    )
    detail = add(body, label("", "meta", wrap=True))
    detail.set_max_width_chars(76)
    detail.set_lines(2)
    detail.set_ellipsize(Pango.EllipsizeMode.END)
    scroll = add(body, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(95)
    box = Gtk.ListBox()
    box.set_name("recordings")
    box.set_selection_mode(Gtk.SelectionMode.NONE)
    scroll.add(box)
    edit = add(body, row(7))
    path = add(edit, Gtk.Entry(), True)
    path.set_placeholder_text("Another folder on this computer, such as ~/work")
    path.set_max_length(1024)
    current = {"folder": "", "updating": False, "stop": threading.Event(), "serial": 0, "busy": False}
    result = add(body, label("", "meta"))
    result.set_ellipsize(Pango.EllipsizeMode.END)
    result.set_max_width_chars(72)

    def show(message):
        result.set_text(message)
        result.get_accessible().set_description(message)

    def lock(flag):
        current["busy"] = flag
        for widget in (controls, project, box, edit, apply):
            widget.set_sensitive(not flag)

    def task(message, work, done):
        if current["busy"]:
            return
        show(message)
        lock(True)
        token = current["stop"]

        def returned(value, error):
            if token.is_set():
                return
            lock(False)
            if error:
                show(error)
            else:
                done(value)

        def run():
            try:
                value = work()
                later(returned, value, "")
            except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
                later(
                    returned,
                    None,
                    str(exc)
                    if isinstance(exc, (ValueError, RuntimeError))
                    else "Could not read this computer or its project list.",
                )
            except Exception:
                later(returned, None, "The server did not respond. Check the connection.")

        threading.Thread(target=run, daemon=True, name="server-check").start()

    def set_scope(selected):
        if current["updating"]:
            return
        current["selected"] = selected
        if selected:
            current["folder"] = selected
        current["updating"] = True
        all_button.set_active(not selected)
        single.set_active(bool(selected))
        current["updating"] = False
        m = current["machine"]
        detail.set_text(
            f"Only {selected} is selected. The list shows chats opened in that folder."
            if selected
            else f"Show all chats. New chats can edit {m.scope.base} and checked folders."
        )
        for item in box.get_children():
            item.check.set_visible(not selected and not item.included)
            item.always.set_visible(not selected and item.included)
            item.choose.set_label("Selected" if selected == item.path else "Use only")
            item.choose.set_sensitive(selected != item.path)

    def populate():
        for child in box.get_children():
            child.destroy()
        m = current["machine"]

        def extra(b, value):
            if b.get_active():
                current["extra"].add(value)
            else:
                current["extra"].discard(value)

        for entry in dict.fromkeys(
            (m.scope.base, *current["paths"], *sorted(current["extra"]), current["folder"])
        ):
            if not entry:
                continue
            item = Gtk.ListBoxRow()
            item.path = entry
            item.included = PurePosixPath(entry).is_relative_to(m.scope.base)
            line = pad(row(9), 8)
            item.add(line)
            pretty = "~" + entry[len(m.home) :] if entry.startswith(m.home + "/") else entry
            name = add(line, label(pretty, "recorded"), True)
            name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            item.always = add(line, label("Included", "meta"))
            item.check = add(line, Gtk.CheckButton(label="Include"))
            item.check.set_active(entry in current["extra"])
            item.check.connect("toggled", extra, entry)
            item.choose = add(line, button("Use only", lambda value=entry: set_scope(value), style="plain"))
            box.add(item)
        box.show_all()
        set_scope(current["selected"])

    def folder(*_, browse=False):
        m = current["machine"]
        value = path.get_text().strip()
        if browse:
            chooser = Gtk.FileChooserNative.new(
                "Select a project folder", dlg, Gtk.FileChooserAction.SELECT_FOLDER, "Choose", "Cancel"
            )
            if policy_view.choose(chooser):
                value = str(Path(chooser.get_filename()).resolve())
            else:
                value = ""
            chooser.destroy()
        if not value:
            show("Enter a folder path.")
            return
        if value.startswith("~/"):
            value = m.home + value[1:]
        try:
            value = directory(value)
        except ValueError as e:
            show(str(e))
            return
        path.set_text("")
        current["paths"].insert(0, value)
        current["folder"] = value
        if current["selected"]:
            current["selected"] = value
        elif not PurePosixPath(value).is_relative_to(m.scope.base):
            current["extra"].add(value)
        populate()
        show("Folder added to this selection. Check the folders before saving.")

    add(edit, button("Add folder", folder, "list-add-symbolic"))
    browse = add(edit, button("Browse", lambda: folder(browse=True)))
    path.connect("activate", folder)

    def load(*_):
        key = hosts.get_active_id()
        if key is None:
            return
        m = available[key]
        current.update(
            machine=m,
            extra=set(m.scope.extra),
            selected=m.scope.selected,
            folder=m.scope.selected,
            paths=[],
        )
        path.set_text("")
        browse.set_visible(not m.alias)
        remove.set_sensitive(bool(m.alias))
        populate()

        def loaded(data):
            exists, values = data
            create.set_visible(not exists)
            current["paths"] = list(values)
            populate()
            show(
                f"{m.name}   ·   {len(values)} project folders. Existing chats keep their original permissions."
                if exists
                else "Create ~/Projects here or choose a single existing folder."
            )

        create.set_visible(False)
        task("Reading project folders…", m.projects, loaded)

    def make_folder():
        m = current["machine"]
        task("Creating ~/Projects…", lambda: m.projects(create=True), lambda _: load())

    def add_host():
        choice = connect_machine(dlg)
        if not choice:
            return

        def loaded(m):
            if any(x.name.casefold() == m.name.casefold() and x.key != m.key for x in available.values()):
                show("That name is already used. Choose another name.")
                return
            if m.key not in available:
                available[m.key] = m
                hosts.append(m.key, m.name + " · " + m.alias)
            hosts.set_active_id(m.key)

        task("Checking SSH…", lambda: servers.Machine.discover(*choice), loaded)

    def test():
        m = current["machine"]
        token = current["stop"]

        def run():
            results = []
            for product in policy.current.providers:
                if token.is_set():
                    return ""
                conn = servers.Connection(m, product)
                try:
                    with bridge.connect(product, token, start=True, connection=conn):
                        results.append(f"{product} ready")
                except Exception:
                    results.append(f"{product} unavailable")
                finally:
                    conn.close()
            return "   ·   ".join(results)

        task("Checking both app servers without sending a message…", run, show)

    def forget():
        m = current["machine"]
        if not m.alias:
            return
        if any(t.link.connection.machine.key == m.key for t in p.terminals.active):
            show("Close the terminals for this computer first.")
            return
        if confirm(
            dlg,
            "Remove this computer?",
            f"Forget the saved alias and folders for {m.name}? SSH and the remote files will stay unchanged.",
            "Remove",
            risk=True,
        ):
            try:
                p.machines.save(remove=m.key)
            except OSError:
                show("Could not save the computer list.")
                return
            for key in list(p.connections):
                if key[0] == m.key:
                    background(p.connections.pop(key).close)
            current["removed"] = True
            dlg.response(Gtk.ResponseType.CANCEL)

    create = add(edit, button("Create ~/Projects", make_folder))
    if policy.current.hosts is None or policy.current.hosts:
        add(controls, button("Add server", add_host, "list-add-symbolic"))
    add(controls, button("Test", test))
    remove = add(controls, button("Remove", forget))
    hosts.connect("changed", load)
    dlg.show_all()
    load()

    def use(m, scope):
        m.validate(scope)
        return replace(m, scope=scope)

    def saved(m):
        try:
            p.machines.save(m)
        except ValueError, OSError:
            show("Cannot save this computer. Check its name and local storage.")
            return
        current["saved"] = True
        dlg.response(Gtk.ResponseType.ACCEPT)

    try:
        while dlg.run() == Gtk.ResponseType.OK:
            if not current["busy"]:
                try:
                    m = current["machine"]
                    scope = Scope(m.scope.base, tuple(sorted(current["extra"])), current["selected"])
                except ValueError as e:
                    show(str(e))
                    continue
                task("Checking folder access…", lambda m=m, scope=scope: use(m, scope), saved)
    finally:
        current["stop"].set()
        dlg.destroy()
    if current.get("saved") or current.get("removed"):
        p.set_machine()
