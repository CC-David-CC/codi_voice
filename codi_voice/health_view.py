"""A local setup review with a preview before saving any support file."""

from __future__ import annotations

import threading
from pathlib import Path

from gi.repository import GLib, Gtk, Pango

from . import exports, health, policy, policy_view
from .ui_parts import add, button, column, editor, label, pad, put, row

LABELS = {
    "ok": "OK",
    "check": "Check",
    "optional": "Optional",
    "new": "First launch",
    "limited": "Limited",
    "skipped": "Skipped",
}


def suggestion(key, status, managed):
    if status == "ok":
        return ""
    if status == "skipped":
        return "Check private folder permissions first."
    if status == "new":
        return "Open Codi once to create its folders and check again."
    if status == "optional":
        return "This additional model is not installed."
    if key == "space":
        if status == "limited":
            return "Less than four hours of space for two tracks. Check the live timer before recording."
        return "Free space on the recording drive. Codi needs 64 MiB in reserve."
    if key == "settings":
        return "Review microphone and recording limits in Settings. Save to repair a readable file."
    if key == "personal":
        return "Check the account’s app folders for ownership, permissions and free space."
    if managed:
        return "Ask your administrator to verify the installed release."
    if key in health.OPTIONAL:
        return "Repair the optional model pack or continue with the default engines."
    if key == "runtime":
        return "Check the Ubuntu desktop packages and the Codi environment."
    return "Check the desktop prerequisites and rerun the full installer for this account."


def save(report, file):
    policy.require("files")
    if policy.current.shared:
        raise PermissionError("Shared sessions cannot save reports.")
    exports.new_file(file, report.text())
    policy.audit("export")


class Setup:
    def __init__(self, parent):
        if policy.current.shared:
            raise PermissionError("Shared mode has no personal setup report.")
        self.dialog = Gtk.Dialog(
            title="Check setup", transient_for=parent, modal=True, destroy_with_parent=True
        )
        compact = parent.get_style_context().has_class("compact")
        if compact:
            self.dialog.get_style_context().add_class("compact")
        self.dialog.set_default_size(888, 536 if compact else 690)
        body = self.dialog.get_content_area()
        body.set_spacing(13)
        body.set_border_width(17)
        heading = add(body, row(9))
        self.title = add(heading, label("Checking setup…", "title"), True)
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        self.refresh = add(heading, button("Check again", self.review, "view-refresh-symbolic", "plain"))
        add(
            heading,
            button(
                "Done",
                lambda: self.dialog.response(Gtk.ResponseType.CLOSE),
                "window-close-symbolic",
                "primary",
            ),
        )
        self.note = add(body, label("", "meta", wrap=True))
        self.note.set_max_width_chars(65)
        self.pages = add(body, Gtk.Stack(), True)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.checks = pad(column(10), 8)
        scroll.add(self.checks)
        self.pages.add_named(scroll, "checks")
        box, self.details, _ = editor(editable=False, style="review-detail")
        self.details.get_accessible().set_name("Setup report as JSON")
        self.pages.add_named(box, "report")
        foot = add(body, row(9))
        self.message = add(foot, label("", "meta"), True)
        self.message.set_ellipsize(Pango.EllipsizeMode.END)
        self.switch = add(foot, button("Review report", self.toggle, "text-x-generic-symbolic"))
        self.export = add(
            foot, button("Save report", self.export_report, "document-save-symbolic", "primary")
        )
        self.export.set_no_show_all(True)
        self.report = None
        self.closed = False
        self.dialog.connect("destroy", self.close)

    def close(self, *_):
        self.closed = True

    def open(self):
        self.dialog.show_all()
        self.review()
        try:
            self.dialog.run()
        finally:
            self.dialog.destroy()

    def review(self):
        self.report = None
        self.switch.set_sensitive(False)
        self.refresh.set_sensitive(False)
        self.display(False)
        self.title.set_text("Checking setup…")
        self.message.set_text("This stays on your device.")
        for child in self.checks.get_children():
            child.destroy()

        def worker():
            try:
                result = health.inspect()
            except Exception:
                result = None
            GLib.idle_add(self.show, result)

        threading.Thread(target=worker, name="setup-check", daemon=True).start()

    def show(self, report):
        if self.closed:
            return False
        self.report = report
        self.refresh.set_sensitive(True)
        if not report:
            self.title.set_text("Setup check could not finish")
            self.message.set_text("Check storage and try again.")
            return False
        self.switch.set_sensitive(True)
        self.title.set_text("Setup files in place" if report.passed else "Review your setup")
        put(self.details, report.text())
        priority = {"check": 0, "limited": 1, "skipped": 2, "new": 3, "ok": 4, "optional": 5}
        for key, status in sorted(report.checks.items(), key=lambda pair: priority[pair[1]]):
            box = add(self.checks, column(4))
            heading = add(box, row())
            add(heading, label(health.GROUPS[key], "recorded"), True)
            add(heading, label(LABELS[status], "badge" if status == "ok" else "notice"))
            hint = suggestion(key, status, report.profile == "managed")
            if hint:
                add(box, label(hint, "meta", wrap=True)).set_max_width_chars(63)
            add(box, Gtk.Separator())
        self.checks.show_all()
        self.pages.get_child_by_name("checks").get_vadjustment().set_value(0)
        if report.checks["space"] == "limited":
            self.message.set_text("Recording time is limited.")
        return False

    def toggle(self):
        if self.report:
            self.display(self.pages.get_visible_child_name() != "report")

    def display(self, report):
        self.pages.set_visible_child_name("report" if report else "checks")
        self.switch.set_label("Back to checks" if report else "Review report")
        self.export.set_visible(report and policy.allowed("files"))
        self.note.set_text(
            "The report contains the Codi version, profile and setup results. No names, paths, recordings or messages are included. Nothing is sent."
            if report
            else "Checks local files and space. It doesn’t use the mic, open accounts, run models or verify file contents. Test your devices before an important recording."
        )

    def export_report(self):
        if (
            not policy.allowed("files")
            or self.pages.get_visible_child_name() != "report"
            or not self.report
        ):
            return
        choice = Gtk.FileChooserNative.new(
            "Save setup report", self.dialog, Gtk.FileChooserAction.SAVE, "Save", "Cancel"
        )
        choice.set_current_name("Codi setup.json")
        choice.set_local_only(True)
        try:
            if not policy_view.choose(choice) or not choice.get_filename():
                return
            save(self.report, Path(choice.get_filename()))
            self.message.set_text("Saved on this device.")
        except FileExistsError:
            self.message.set_text("That name is in use. Choose a new filename.")
        except exports.SavedWithWarning as exc:
            self.message.set_text(str(exc))
        except OSError, ValueError, RuntimeError:
            self.message.set_text("Choose a writable location.")
        finally:
            choice.destroy()
