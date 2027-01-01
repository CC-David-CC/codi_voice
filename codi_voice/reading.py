"""Text zoom and contrast for this app only. Shared sessions never read preferences."""

from __future__ import annotations

from gi.repository import Gdk, Gtk

from . import settings

# Keep light text on the dark microphone pane, distinct active states and
# a dark selection on a white reading surface. Ring widths don't move controls.
CONTRAST = """
window, dialog, .background, #entry, #panel, #recordings, notebook,
textview, textview text, #quotations, entry, textview#draft text {
    background:#fff; color:#000; caret-color:#000;
}
#title, #brand, #privacy, #meta, #status, #notice, #chat-status, #placeholder, #preview-text,
#recordings row label, textview#response text, textview#conversation text, textview#work-report text,
textview#review-detail text, #shared-words, #quotations, label, checkbutton label {
    color:#000;
}
button {background:#eef1f3;box-shadow:inset 0 0 0 2px #111;}
button label, button image, button#quick-help label {color:#000;}
button:disabled {background:#eee;box-shadow:inset 0 0 0 1px #878787;}
button:disabled label, button:disabled image {color:#555;opacity:1;}
button:hover {background:#c2e7ff;}
#tabs, notebook > header {background:#e9eef4;}
#tabs button label, #tabs button image {color:#000;}
#tabs button:checked, notebook > header tabs > tab:checked, button#scope:checked,
button#select-text:checked, button#primary {background:#002956;}
#tabs button:checked label, #tabs button:checked image, notebook > header tabs > tab:checked label,
button#select-text:checked label, button#select-text:checked image, button#scope:checked label,
button#primary label, button#primary image, button#risk label, button#risk image {color:#fff;}
button#primary:disabled, button#risk:disabled {background:#eee;}
button#primary:disabled label, button#primary:disabled image,
button#risk:disabled label, button#risk:disabled image {color:#555;}
button#risk {background:#820e00;}
#voice, #library, #servers {background:#00172a;}
#voice label, #voice #kicker, #voice #sub, #voice #time, #voice checkbutton label,
#library label, #library button image, #library #list-hint, #library button#filter label,
#library #thread #folder, #library #thread #activity {color:#fff;}
#voice button, #library button {background:#123661;box-shadow:inset 0 0 0 2px white;}
#voice button label, #voice button image {color:#fff;}
#voice button#record, #library #servers button:checked, #library button#thread.selected {background:#ffed81;}
#voice button#record label,#voice button#record image,
#voice button#listening label,#voice button#listening image,
#library #servers button:checked label, #library #thread.selected label,
#library #thread.selected #thread-title,#library #thread.selected #folder,#library #thread.selected #activity {
    color:#000;
}
#voice #speaker-count button, #voice checkbutton check {background:#fff;color:#000;}
checkbutton check {background:#fff;color:#000;border-color:#000;}
checkbutton check:checked {background:#040404;color:#fff;}
#voice checkbutton check:checked {background:#ffed81;color:#000;}
#badge {background:#d7e7ee;color:#000;}
progressbar#test-level trough {background:#fff;box-shadow:inset 0 0 0 2px #000;}
progressbar#test-level progress {background:#002956;}
#recordings row:selected, #quotations:selected, button#chat-row:checked {background:#ffed81;color:#000;}
scrollbar slider, scrollbar.vertical slider {background:#163765;}
#library scrollbar slider {background:#fff;}
textview text selection,entry selection {background:#001c61;color:#fff;}
button:focus, checkbutton:focus, notebook tab:focus, row:focus {outline:4px solid #0052a3;outline-offset:-5px;}
#voice button:focus,#voice checkbutton:focus,#library button:focus,button#risk:focus,
button#primary:focus,#tabs button:checked:focus,notebook tab:checked:focus, button#scope:checked:focus,
button#select-text:checked:focus {outline-color:#fff159;}
#voice button#record:focus,#voice button#listening:focus,#library #thread.selected:focus,
#library #servers button:checked:focus,#voice #speaker-count button:focus {outline-color:#002956;}
scrolledwindow.editor-panel,scrolledwindow#entry.editor-panel {border-color:#222;}
scrolledwindow.editor-focus,scrolledwindow#entry.editor-focus {border-color:#004fae;box-shadow:0 0 0 2px #004fae;}
"""


def system_contrast():
    theme = Gtk.Settings.get_default().get_property("gtk-theme-name") or ""
    return "highcontrast" in theme.replace("-", "").casefold()


class Appearance:
    def __init__(self, window, options=None):
        self.window = window
        self.provider = Gtk.CssProvider()
        self.screen = window.get_screen()
        self.scale = 1
        self.prefs = Gtk.Settings.get_default()
        self.listener = self.prefs.connect("notify::gtk-theme-name", lambda *_: self.draw())
        Gtk.StyleContext.add_provider_for_screen(
            self.screen, self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        window.connect("destroy", self.close)
        self.apply(options or {})

    def close(self, *_):
        self.prefs.disconnect(self.listener)
        Gtk.StyleContext.remove_provider_for_screen(self.screen, self.provider)

    def apply(self, options):
        self.value = options.get("reading", "100")
        self.contrast = options.get("contrast", False)
        self.motion_off = options.get("reduce_motion", False)
        self.draw()

    @property
    def reduced(self):
        return self.motion_off or not self.prefs.get_property("gtk-enable-animations")

    def draw(self):
        self.scale = int(self.value) / 100
        css = CONTRAST if self.contrast or system_contrast() else ""
        if self.reduced:
            css += "* { transition: none; }\n"
        if self.scale != 1:
            for prefix, base, shared in (("", 24, 30), (".compact ", 20, 24)):
                size = round(base * self.scale)
                selectors = ", ".join(
                    prefix + name
                    for name in (
                        "textview",
                        "textview text",
                        "#placeholder",
                        "#preview-text",
                        "#sample-words",
                    )
                )
                css += selectors + " {font-size:" + str(size) + "px;}\n"
                css += prefix + "#shared-words {font-size:" + str(round(shared * self.scale)) + "px;}\n"
            css += ".practice #voice #time {font-size:" + str(round(30 * self.scale)) + "px;}\n"
        self.provider.load_from_data(css.encode())
        pane = getattr(self.window, "chat", None)
        if pane:
            for live in pane.terminals.active:
                live.term.set_font_scale(min(self.scale, 1.5))

    def adjust(self, event):
        if event.state & Gtk.accelerator_get_default_mod_mask() not in (
            Gdk.ModifierType.CONTROL_MASK,
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK,
        ):
            return False
        if event.keyval in (Gdk.KEY_equal, Gdk.KEY_plus, Gdk.KEY_KP_Add):
            self.zoom(1)
        elif event.keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.zoom(-1)
        elif event.keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self.zoom(0)
        else:
            return False
        return True

    def zoom(self, step):
        sizes = list(settings.SIZES)
        index = sizes.index(self.value)
        self.value = (
            sizes[max(0, min(index + step, len(sizes) - 1))] if step else self.window.options["reading"]
        )
        self.draw()
        self.window.info("Reading size " + self.value + "%. Set the default in Settings → Reading.")
        return True
