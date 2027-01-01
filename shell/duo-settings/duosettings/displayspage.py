"""Settings > External display: a TV or a monitor on the USB-C port, used as
a desktop (windows on it, a taskbar, the phone's keyboard and touchpad or a
Bluetooth one) or as a mirror of the phone. duo-wc decides
(compositor/duo-wc/src/mirror.rs) and keeps the settings itself; this page
sets them through the helper (`duo-settings-helper display ...`) and reads
duo-wc's state for what is connected now. The shell asks on the phone when a
display is plugged in (unless a choice was remembered); its quick menu has a
Display tile to switch one that is connected."""

from gi.repository import Adw, Gtk

from . import system
from .main import Page, _, combo_row, run_async, select_quietly, set_quietly, switch_row

ON_CONNECT = (("ask", _("Ask")), ("desk", _("Desktop")), ("mirror", _("Mirror")))
SCALES = ("auto", "1", "1.25", "1.5", "1.75", "2", "2.5", "3")
MARGINS = (0, 2, 3, 5, 7, 10)
SIDES = (
    ("left", _("Left")),
    ("above", _("Above")),
    ("below", _("Below")),
    ("right", _("Right")),
)
MIRROR = (("active", _("The screen in use")), ("both", _("Both screens")))


def mode_text(mode):
    """ "1920x1080@60" as it is shown: "1920 × 1080, 60 Hz"."""
    size, _at, hz = mode.partition("@")
    text = size.replace("x", " × ")
    return "%s, %s Hz" % (text, hz) if hz else text


class ExternalDisplayPage(Page):
    icon = "video-display-symbolic"
    title = _("External display")

    def build(self):
        self._quiet = False
        g = self.group(
            _("When a display is connected"),
            _(
                "Desktop: apps open in windows on the display, with a taskbar; the phone stays a phone. "
                "Mirror: the display shows the phone's screen."
            ),
        )
        self.on_connect = self._choices(g, ON_CONNECT, "on_connect")
        g = self.group(_("A mirror shows"), _("The screen in use follows your finger."))
        self.mirror = self._choices(g, MIRROR, "mirror")
        g = self.group(_("Picture"))
        self.now = Adw.ActionRow(title=_("Now"))
        g.add(self.now)
        self.scale = combo_row(
            _("Size"),
            [_("Automatic")] + ["%d %%" % (float(s) * 100) for s in SCALES[1:]],
            on_select=lambda i: self.helper(["scale", SCALES[i]]),
            subtitle=_("How large the text and the apps are on the display"),
        )
        g.add(self.scale)
        self.modes = ["auto"]
        self.mode = combo_row(
            _("Resolution"),
            [_("Automatic")],
            on_select=lambda i: self.helper(["mode", self.modes[i]]),
        )
        g.add(self.mode)
        self.margin = combo_row(
            _("Free edge"),
            [_("None")] + ["%d %%" % m for m in MARGINS[1:]],
            on_select=lambda i: self.helper(["margin", str(MARGINS[i])]),
            subtitle=_("For a TV that cuts off the edges"),
        )
        g.add(self.margin)
        g = self.group(
            _("Where it stands"), _("Seen from the phone: the pointer goes over that edge.")
        )
        self.side = self._choices(g, SIDES, "side")
        g = self.group(None)
        self.phone = switch_row(
            _("The phone as keyboard and touchpad"),
            _("On a desktop without a mouse"),
            on_toggle=lambda on: self.helper(["input", "on" if on else "off"]),
        )
        g.add(self.phone)
        self.new_rows = (self.scale, self.mode, self.margin, self.phone)

    def _choices(self, group, choices, key):
        row = Adw.PreferencesRow()
        row.set_activatable(False)
        box = Gtk.Box(
            spacing=6, homogeneous=True, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8
        )
        buttons = {}
        first = None
        for value, label in choices:
            b = Gtk.ToggleButton(label=label)
            b.set_size_request(-1, 48)
            if first:
                b.set_group(first)
            first = first or b
            b.connect(
                "toggled",
                lambda btn, v=value: btn.get_active() and not self._quiet and self.helper([key, v]),
            )
            box.append(b)
            buttons[value] = b
        row.set_child(box)
        group.add(row)
        return buttons

    def shown(self):
        self.every(2, self.refresh)

    def refresh(self):
        d = system.wc_state().get("displays")
        if not isinstance(d, dict):
            self.now.set_subtitle(_("This display server cannot mirror"))
            return
        self._quiet = True
        self.on_connect.get(d.get("on_connect"), self.on_connect["ask"]).set_active(True)
        self.mirror.get(d.get("mirror"), self.mirror["active"]).set_active(True)
        self.side.get(d.get("side"), self.side["right"]).set_active(True)
        self._quiet = False
        connected = [c for c in d.get("connected") or [] if isinstance(c, dict)]
        self._picture(d, connected)
        if not connected:
            self.now.set_subtitle(_("No display is connected"))
            return
        lines = []
        for c in connected:
            name = c.get("name") or c.get("output") or ""
            # Translators: a connected display and what it is used as.
            lines.append(
                _("%(name)s: desktop") % {"name": name}
                if c.get("use") == "desk"
                else _("%(name)s: mirror") % {"name": name}
            )
        self.now.set_subtitle(", ".join(lines))

    def _picture(self, d, connected):
        """The rows from duo-wc's state (an older one has none of them)."""
        for row in self.new_rows:
            row.set_sensitive("margin" in d)
        scale = d.get("scale")
        near = min(SCALES[1:], key=lambda s: abs(float(s) - scale)) if scale else "auto"
        select_quietly(self.scale, SCALES.index(near))
        modes = ["auto"] + list((connected[0].get("modes") or []) if connected else [])
        wanted = d.get("mode") or "auto"
        if wanted not in modes:
            modes.append(wanted)
        if modes != self.modes:
            self.modes = modes
            self.mode._quiet = True
            names = [_("Automatic")] + [mode_text(m) for m in modes[1:]]
            self.mode.set_model(Gtk.StringList.new(names))
            self.mode._quiet = False
        select_quietly(self.mode, modes.index(wanted))
        margin = d.get("margin") or 0
        near = min(MARGINS, key=lambda m: abs(m - margin))
        select_quietly(self.margin, MARGINS.index(near))
        set_quietly(self.phone, bool(d.get("input")))

    def helper(self, args):
        def done(ok, _o):
            if not ok:
                self.toast(_("Could not save the setting"))
            self.refresh()

        run_async(["sudo", "-n", system.HELPER, "display"] + args, done)
