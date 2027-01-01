"""Exercise the real Projects, file, passphrase and review dialogs on the test desktop."""

import secrets
import time
from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import audio, meeting_view, paths, policy, projects
from codi_voice.ui_parts import read
from codi_voice.window import VoiceWindow
from tests.access_ui import children, fits
from tests.test_backup import populate


def check(app, output, pump, save, activate):
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    state = w.meetings
    store = state.store
    original, doc = populate(store)
    state.load(original)
    pump(0.24)
    assert doc == state.current()
    target = paths.HOME / "Studio-backup.codi"
    secret = secrets.token_urlsafe(18)

    def visit(action):
        errors = []
        seen = []
        saving = action == "save"
        deadline = time.monotonic() + 16

        def step():
            for d in Gtk.Window.list_toplevels():
                if not isinstance(d, Gtk.Dialog) or not d.get_visible():
                    continue
                try:
                    title = d.get_title()
                    assert time.monotonic() < deadline, (title, seen)
                    if title == "Meeting projects":
                        pages = next(i for i in children(d) if isinstance(i, Gtk.Notebook))
                        titles = [
                            pages.get_tab_label(pages.get_nth_page(i)).get_text()
                            for i in range(pages.get_n_pages())
                        ]
                        if action == "denied":
                            assert "Backups" not in titles
                            seen.append("denied")
                            d.response(Gtk.ResponseType.CANCEL)
                            return False
                        pages.set_current_page(titles.index("Backups"))
                        pump(0.15)
                        fits(d)
                        if saving:
                            save(d, output / "Project-backups.png")
                        controls = list(children(pages.get_nth_page(pages.get_current_page())))
                        caption = "Back up open meeting" if saving else "Verify or restore"
                        button = next(
                            b for b in controls if isinstance(b, Gtk.Button) and b.get_label() == caption
                        )
                        assert button.get_sensitive()
                        seen.append("project")
                        button.clicked()
                        return True
                    if isinstance(d, Gtk.FileChooserDialog):
                        if "file" not in seen:
                            seen.append("file")
                            d.set_current_folder(str(target.parent))
                            if saving:
                                d.set_current_name(target.stem)
                            else:
                                d.set_filename(str(target))
                            return True
                        if "chosen" not in seen:
                            seen.append("chosen")
                            d.response(Gtk.ResponseType.ACCEPT)
                        return True
                    if title in ("Protect this backup", "Verify this backup"):
                        fields = [field for field in children(d) if isinstance(field, Gtk.Entry)]
                        ok = d.get_widget_for_response(Gtk.ResponseType.OK)
                        fits(d)
                        assert not ok.get_sensitive() and len(fields) == 1 + saving
                        assert all(
                            not f.get_visibility() and f.get_input_purpose() == Gtk.InputPurpose.PASSWORD
                            for f in fields
                        )
                        fields[0].set_text(secret)
                        if saving:
                            fields[1].set_text(secret + "x")
                            assert not ok.get_sensitive()
                            fields[1].set_text(secret)
                        assert ok.get_sensitive()
                        seen.append("secret")
                        d.response(Gtk.ResponseType.OK)
                        return not saving
                    if title == "Backup verified":
                        assert not saving
                        fits(d)
                        assert len(list(store.list())) == 1 and state.key == original
                        assert "3" in " ".join(
                            i.get_text() for i in children(d) if isinstance(i, Gtk.Label)
                        )
                        pump(0.18)
                        save(d, output / "Restore-copy.png")
                        seen.append("confirmed")
                        d.response(Gtk.ResponseType.OK if action == "restore" else Gtk.ResponseType.CANCEL)
                        return False
                    raise AssertionError((title, seen))
                except Exception as exc:
                    errors.append(exc)
                    d.response(Gtk.ResponseType.CANCEL)
                    return False
            return time.monotonic() < deadline

        GLib.timeout_add(190, step)
        w.projects_button.clicked()
        pump(0.15)
        while w.busy and time.monotonic() < deadline:
            pump(0.1)
        if errors:
            raise errors[0]
        if action == "denied":
            assert seen == ["denied"]
            return
        assert seen == ["project", "file", "chosen", "secret"] + ([] if saving else ["confirmed"]), (
            seen,
            w.status.get_text(),
        )
        assert not w.busy and not w.recording and target.exists(), w.status.get_text()

    visit("save")
    assert "Saved and verified" in w.status.get_text(), w.status.get_text()
    visit("check")
    assert "No copy" in w.status.get_text() and len(list(store.list())) == 1
    visit("restore")
    assert state.key != original and read(w.draft) == doc["text"] and w.notes == doc["notes"]
    history = store.history(state.key)
    assert len(list(store.list())) == 2 and len(history) == 2, (
        len(list(store.list())),
        [item["reason"] for item in store.history(original)],
        [item["reason"] for item in history],
    )
    action = next(i for i in state.evidence if i["category"] == "Action items")
    copied = projects.resolve_link(store.read(state.key)["links"][2])
    assert copied != projects.resolve_link(doc["links"][2])
    with patch.object(audio, "play") as play:
        meeting_view.replay(w, action)
        pump(0.28)
        assert play.call_count == 1 and play.call_args.args[0] == copied
    with patch.object(
        policy, "current", policy.parse('{"version":1,"profile":"managed","allow":["files"]}')
    ):
        visit("denied")
    w.close()
    pump(0.12)
    print(
        "Project backup, real file selection, password match, verify only, restore, exact replay and managed restrictions passed."
    )
