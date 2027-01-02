"""Exercise explicit export, selection, retry and editing in a disposable desktop."""

from unittest.mock import patch

from gi.repository import GLib, Gtk

from codi_voice import export_view, paths, policy
from codi_voice.ui_parts import put, read
from codi_voice.window import VoiceWindow
from tests.access_ui import children, fits
from tests.test_evidence import meeting


def check(app, output, pump, activate, save):
    w = VoiceWindow(app)
    activate(w)
    w.choose("Meeting")
    store = w.meetings.store
    key = store.new("Friday")
    doc = dict(meeting(), memo="A private comment")
    store.save(key, doc)
    assert w.meetings.load(key)
    pump()
    original = read(w.draft)
    old = paths.HOME / "Previous.txt"
    old.write_text("Preserve this")
    new = paths.HOME / "Copy.txt"
    sent = []
    problems = []
    final = "Only this passage.\n"

    def visit():
        for dlg in Gtk.Window.list_toplevels():
            if isinstance(dlg, Gtk.Dialog) and dlg.get_title() == "Save text" and dlg.get_visible():
                break
        else:
            return True
        try:
            current = len(sent)
            sent.append(current)
            widgets = list(children(dlg))
            checks = {x.get_label(): x for x in widgets if x.get_name() == "text-section"}
            numbers = next(x for x in widgets if x.get_name() == "numbered")
            tab = next(x for x in widgets if isinstance(x, Gtk.Stack))
            view = next(x for x in widgets if isinstance(x, Gtk.TextView))
            ok = dlg.get_widget_for_response(Gtk.ResponseType.OK)
            back = next(
                x for x in widgets if isinstance(x, Gtk.Button) and x.get_label() == "Choose sections"
            )
            fits(dlg)
            if current == 0:
                assert tab.get_visible_child_name() == "options"
                assert (
                    not checks["Personal notes"].get_active() and not checks["Full transcript"].get_active()
                )
                assert checks["Action items"].get_active()
                for x in checks.values():
                    x.set_active(False)
                assert not ok.get_sensitive()
                checks["Action items"].set_active(True)
                numbers.set_active(True)
                pump(0.09)
                save(dlg, output / "Export-selection.png")
            elif current == 1:
                assert tab.get_visible_child_name() == "preview"
                text = read(view)
                assert "Speaker 2" in text and "cameras" in text
                assert not any(s in text for s in ("Morgan", "Private", "blue", "comment", "sign"))
                save(dlg, output / "Export-review.png")
                put(view, "  \n")
                assert not ok.get_sensitive()
                put(view, final)
                back.clicked()
                assert tab.get_visible_child_name() == "options"
                checks["Personal notes"].set_active(True)
            elif current == 2:
                assert tab.get_visible_child_name() == "options"
                checks["Personal notes"].set_active(False)
            else:
                assert tab.get_visible_child_name() == "preview" and read(view) == final
                if current == 5:
                    assert any(
                        isinstance(x, Gtk.Label) and "name is in use" in x.get_text() for x in widgets
                    )
            assert current <= 5
            dlg.response(Gtk.ResponseType.OK)
        except Exception as exc:
            problems.append(exc)
            dlg.response(Gtk.ResponseType.CANCEL)
            return False
        return current < 5

    with (
        patch.object(export_view, "destination", side_effect=[None, old, new]) as choose,
        patch.object(export_view, "confirm", return_value=False) as confirm,
    ):
        GLib.timeout_add(190, visit)
        w.save()
        if problems:
            raise problems[0]
        assert choose.call_count == 3 and confirm.call_count == 1 and len(sent) == 6
    assert read(w.draft) == original and store.read(key) == doc == w.meetings.current()
    assert old.read_text() == "Preserve this" and new.read_text() == final
    with (
        patch.object(policy, "current", policy.Policy("managed", frozenset())),
        patch.object(export_view, "dialog") as block,
    ):
        w.save()
        block.assert_not_called()
    print(
        "Verified opt-in personal notes, reviewed labels, cancel, collision, exact edits and managed denial."
    )
    w.close()
    pump()
