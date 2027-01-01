"""Settings > Appearance: the palette, the shape of the app icons and the dock
(look.py: ~/.config/duo2/look.conf, which the shell watches), and dark or
light apps, or by the time of day (appearance.py has what follows that
choice; duo-appearance applies it)."""

import os

from gi.repository import Adw, Gio, Gtk

from . import appearance as ap
from . import look, plate
from .choices import Choices, bar_picture, dock_picture, swatch
from .main import Page, _, combo_row, run_async, select_quietly, set_quietly, switch_row

STYLES = ["dark", "light", "auto"]
LIGHT_FROM = [h * 60 for h in range(5, 12)]  # 05:00 .. 11:00
DARK_FROM = [h * 60 for h in range(16, 24)]  # 16:00 .. 23:00
TOOL = "duo-appearance"
PALETTE_NAMES = {
    "green": _("Green"),
    "blue": _("Blue"),
    "amber": _("Amber"),
    "burgundy": _("Burgundy"),
    "grey": _("Grey"),
}
SHAPE_NAMES = {
    "circle": _("Circle"),
    "square": _("Square"),
    "squircle": _("Squircle"),
    "rounded": _("Rounded"),
    "none": _("None"),
}
DOCK_NAMES = {
    "shared": _("One long"),
    "same": _("Same"),
    "separate": _("Separate"),
    "left": _("Left only"),
    "right": _("Right only"),
}
DOCK_WORDS = {
    "same": _("The same apps on both displays."),
    "separate": _("Each display has its own apps."),
    "shared": _(
        "One long dock across both displays. On one display, or with one above the other, it is a "
        "single dock there."
    ),
    "left": _("Only the left display has a dock. A display used alone always has it."),
    "right": _("Only the right display has a dock. A display used alone always has it."),
}
BAR_NAMES = {
    "split": _("One long"),
    "same": _("Same"),
    "left": _("Left only"),
    "right": _("Right only"),
}
BAR_WORDS = {
    "split": _(
        "One long bar across both displays: the clock and the notifications on the left one, "
        "the status icons on the right one. A display used alone shows everything."
    ),
    "same": _("Everything on both displays."),
    "left": _("Only the left display has a bar. Apps on the right one get its place."),
    "right": _("Only the right display has a bar. Apps on the left one get its place."),
}
OPEN_NAMES = {
    "auto": _("Automatic"),
    "tapped": _("The display you tap"),
    "free": _("The free display"),
    "last": _("Where it was last"),
}
OPEN_WORDS = {
    "auto": _("With a dock on both displays the one you tap, else the free one"),
    "tapped": _("An app that is already open comes over"),
    "free": _("If neither or both are free, where the app was last"),
    "last": _("An app not used yet opens where you tap"),
}
TEXT_NAMES = {"normal": _("Normal"), "large": _("Large"), "larger": _("Larger")}
# Shown on the previews: the first of these that is installed.
SAMPLES = ("org.gnome.clocks", "org.gnome.Calendar", "org.gnome.Nautilus", "folder")


def nearest(options, value):
    return min(range(len(options)), key=lambda i: abs(options[i] - value))


class AppearancePage(Page):
    icon = "preferences-desktop-appearance-symbolic"
    title = _("Appearance")

    def build(self):
        prefs = look.load()
        g = self.group(_("Palette"), _("The shell, the lock screen and Settings."))
        self.palette = Choices(
            [
                (
                    p,
                    PALETTE_NAMES[p],
                    swatch(
                        look.rgb(look.colours(p)["accent"]),
                        look.rgb(look.colours(p)["card_pressed"]),
                    ),
                )
                for p in look.PALETTES
            ],
            lambda value: self.pick("palette", value),
        )
        g.add(self._row(self.palette))

        g = self.group(_("App icons"))
        self.plates = plate.Plates(dict(prefs, light=look.is_light()))
        icon = self.sample()
        self.icons = Choices(
            [(s, SHAPE_NAMES[s], self.plates.app(icon, 56, shape=s)) for s in look.SHAPES],
            lambda value: self.pick("icons", value),
        )
        g.add(self._row(self.icons))

        self.dock_group = self.group(_("Dock"))
        self.docks = Choices(
            [(d, DOCK_NAMES[d], dock_picture(d, self.dock_colours)) for d in look.DOCKS],
            lambda value: self.pick("dock", value),
        )
        self.dock_group.add(self._row(self.docks))

        self.opens = combo_row(
            _("Apps open on"), list(OPEN_NAMES.values()), on_select=self.pick_open
        )
        self.dock_group.add(self.opens)

        self.bar_group = self.group(_("Top bar"))
        self.bars = Choices(
            [(b, BAR_NAMES[b], bar_picture(b, self.dock_colours)) for b in look.BARS],
            lambda value: self.pick("bar", value),
        )
        self.bar_group.add(self._row(self.bars))

        g = self.group(
            _("Style"),
            _(
                "The bars, the home screen, the menus, the lock screen and the apps follow it: "
                "GNOME apps and Flatpaks at once, KDE apps such as Angelfish at once or when they "
                "start again, Android apps while Android runs (or at its next start)."
            ),
        )
        self.style = combo_row(
            _("Style"),
            [_("Dark"), _("Light"), _("Automatic")],
            on_select=lambda i: self.changed(),
            subtitle=_("Automatic: light by day, dark in the evening"),
        )
        g.add(self.style)
        self.light = combo_row(
            _("Light from"), [ap.hhmm(m) for m in LIGHT_FROM], on_select=lambda i: self.changed()
        )
        self.dark = combo_row(
            _("Dark from"), [ap.hhmm(m) for m in DARK_FROM], on_select=lambda i: self.changed()
        )
        g.add(self.light)
        g.add(self.dark)

        g = self.group(_("Text and motion"), _("The shell, Settings, GNOME and Android apps."))
        self.text = combo_row(_("Text size"), list(TEXT_NAMES.values()), on_select=self.pick_text)
        self.motion = switch_row(
            _("Less motion"),
            _("Nothing slides or flies, windows are in their place at once"),
            on_toggle=self.pick_motion,
        )
        g.add(self.text)
        g.add(self.motion)

        g = self.group(_("Gestures"))
        self.tour = Adw.ActionRow(use_markup=False, activatable=True)
        self.tour.set_title(_("Show the gestures"))
        self.tour.set_subtitle(_("What a swipe from each edge does, as at the first start"))
        self.tour.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.tour.connect("activated", lambda _r: self.show_tour())
        g.add(self.tour)

    def _row(self, choices):
        return Adw.PreferencesRow(child=choices, activatable=False, focusable=False)

    def sample(self):
        theme = Gtk.IconTheme.get_for_display(self.window.get_display())
        name = next((n for n in SAMPLES if theme.has_icon(n)), plate.FALLBACK)
        return Gio.ThemedIcon.new(name)

    def dock_colours(self):
        roles = look.colours(look.load()["palette"], look.is_light())
        return tuple(look.rgb(roles[r]) for r in ("bg", "card_pressed", "accent"))

    def pick_open(self, index):
        self.pick("open", look.OPENS[index])

    def pick_text(self, index):
        self.pick("text", tuple(look.TEXT_SCALE)[index])
        self.window.get_application().resize_text()
        self.tell_apps()

    def pick_motion(self, less):
        self.pick("motion", "less" if less else "full")
        self.tell_apps()

    def show_tour(self):
        """duo-shell watches the directory (tourmodel.ask_path)."""
        path = os.path.join(os.path.dirname(look.config_path()), "show-tour")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w"):
                pass
        except OSError:
            self.toast(_("Could not show the gestures"))

    def tell_apps(self):
        def done(ok, _out):
            if not ok:
                self.toast(_("Could not tell the apps"))

        run_async([TOOL], done)

    def pick(self, key, value):
        """The shell follows the file by itself; this window at once."""
        try:
            look.save({key: value})
        except OSError:
            self.toast(_("Could not save the setting"))
        if key == "palette":
            self.window.get_application().recolour()
        self.show_look()

    def show_look(self):
        prefs = look.load()
        for choices, key in (
            (self.palette, "palette"),
            (self.icons, "icons"),
            (self.docks, "dock"),
            (self.bars, "bar"),
        ):
            choices.show(prefs[key])
        self.dock_group.set_description(DOCK_WORDS[prefs["dock"]])
        select_quietly(self.opens, look.OPENS.index(prefs["open"]))
        self.opens.set_subtitle(OPEN_WORDS[prefs["open"]])
        select_quietly(self.text, tuple(look.TEXT_SCALE).index(prefs["text"]))
        set_quietly(self.motion, prefs["motion"] == "less")
        self.bar_group.set_description(BAR_WORDS[prefs["bar"]])

    def look_changed(self):
        self.plates.set_look(look.now())
        for button in (*self.docks.buttons.values(), *self.bars.buttons.values()):
            button.get_child().get_first_child().queue_draw()

    def shown(self):
        self.show_look()
        prefs = ap.load()
        select_quietly(self.style, STYLES.index(prefs["mode"]))
        select_quietly(self.light, nearest(LIGHT_FROM, prefs["light_from"]))
        select_quietly(self.dark, nearest(DARK_FROM, prefs["dark_from"]))
        self.show_times(prefs["mode"])

    def show_times(self, mode):
        self.light.set_visible(mode == "auto")
        self.dark.set_visible(mode == "auto")

    def choice(self):
        return (
            STYLES[self.style.get_selected()],
            LIGHT_FROM[self.light.get_selected()],
            DARK_FROM[self.dark.get_selected()],
        )

    def changed(self):
        mode, light_from, dark_from = self.choice()
        self.show_times(mode)

        def done(ok, out):
            if not ok:
                self.toast(_("Could not change the style"))

        run_async(
            [
                TOOL,
                "set",
                mode,
                "--light-from",
                ap.hhmm(light_from),
                "--dark-from",
                ap.hhmm(dark_from),
            ],
            done,
        )
