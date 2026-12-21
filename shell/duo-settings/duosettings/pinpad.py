"""Every PIN Settings asks for: a full-screen numeric pad over the whole
window (both panels when Settings spans them), as on Android and as
duo-shell's lock screen draws its own (glass keys, big digits, delete, OK),
never a text field: no on-screen keyboard comes up. One question at a time
("Enter your PIN", then "Enter a new PIN", "Confirm the new PIN"); the
typed digits are shown as dots only. What a wrong PIN means and the
back-off after wrong ones stay the helper's (duo-lock-helper, root's).

PinSteps is the pure part (tests/test_pinpad.py): the questions, the digits
and what a key does. PinPad draws it in the window's top layer
(main.Window.pin_layer, a Gtk.Overlay over everything). When the pad closes,
by OK on the last question or by Cancel, the digits are dropped from the
model and the labels; they are never logged."""

import gettext

from gi.repository import Gdk, GLib, Gtk

_ = gettext.gettext

KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "back", "0", "ok"]
DOTS_MAX = 12  # more digits than this (a recovery key) are counted, not dotted


class Step:
    """One question: the prompt, a hint (how many digits), whether a text
    is an answer (valid), and the most digits it takes."""

    def __init__(self, prompt, hint, valid, max_len):
        self.prompt, self.hint, self.valid, self.max_len = prompt, hint, valid, max_len


class PinSteps:
    """The questions in order and what has been typed. press(key) returns
    None, "next" (an answer taken, the next question asked) or "done" (the
    last one taken: texts() are the answers)."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.index = 0
        self.digits = ""
        self.answers = []

    @property
    def step(self):
        return self.steps[min(self.index, len(self.steps) - 1)]

    def can_ok(self):
        return bool(self.digits) and bool(self.step.valid(self.digits))

    def press(self, key):
        if self.index >= len(self.steps):
            return None
        if key == "back":
            self.digits = self.digits[:-1]
        elif key == "ok":
            if not self.can_ok():
                return None
            self.answers.append(self.digits)
            self.digits = ""
            self.index += 1
            return "done" if self.index >= len(self.steps) else "next"
        elif isinstance(key, str) and len(key) == 1 and key.isascii() and key.isdigit():
            if len(self.digits) < self.step.max_len:
                self.digits += key
        return None

    def texts(self):
        return list(self.answers)

    def dots(self):
        """What the pad shows of the digits: dots, or a count when longer."""
        n = len(self.digits)
        if n > DOTS_MAX:
            return _("%d of %d digits") % (n, self.step.max_len)
        return "●" * n

    def clear(self):
        self.digits = ""
        self.answers = []


class PinPad(Gtk.Box):
    """The pad over the whole window: on a tall window the words over the
    keys, on a wide one (on its side, spanned) beside them."""

    def __init__(self, heading, steps, on_done, on_cancel, note=None):
        super().__init__(halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
        self.add_css_class("pin-pad")
        self.set_focusable(True)
        self.model = PinSteps(steps)
        self.on_done, self.on_cancel = on_done, on_cancel
        self.layer = None
        self.closed = False
        self.inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
        )
        # Scrolled when a window is too short for it (a small one on its
        # side): it always covers the window, never more than it.
        scroller = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(self.inner)
        self.append(scroller)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        words.set_size_request(260, -1)
        self.heading = self._label(heading or "", "pin-heading")
        self.prompt = self._label("", "pin-prompt")
        self.hint = self._label("", "pin-hint")
        self.note = self._label(note or "", "pin-hint")
        self.note.set_visible(bool(note))
        self.dots = self._label("", "pin-dots")
        self.message = self._label("", "pin-message")
        for w in (self.heading, self.prompt, self.hint, self.note, self.dots, self.message):
            words.append(w)
        self.inner.append(words)
        keys = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER)
        grid = Gtk.Grid(column_spacing=18, row_spacing=10, column_homogeneous=True)
        grid.set_halign(Gtk.Align.CENTER)
        self.buttons = {}
        for i, key in enumerate(KEYS):
            if key == "back":
                b = Gtk.Button(icon_name="edit-clear-symbolic")
                b.update_property([Gtk.AccessibleProperty.LABEL], [_("Delete")])
            elif key == "ok":
                b = Gtk.Button(label=_("OK"))
                b.add_css_class("ok")
            else:
                b = Gtk.Button(label=key)
            b.add_css_class("pin-key")
            b.set_can_focus(False)
            b.connect("clicked", lambda _b, k=key: self.press(k))
            grid.attach(b, i % 3, i // 3, 1, 1)
            self.buttons[key] = b
        keys.append(grid)
        cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        cancel.add_css_class("pin-cancel")
        cancel.set_can_focus(False)
        cancel.connect("clicked", lambda _b: self.cancel())
        keys.append(cancel)
        self.inner.append(keys)
        ctrl = Gtk.EventControllerKey()
        ctrl.connect("key-pressed", self._key)
        self.add_controller(ctrl)
        # A tap on the pad takes the focus back (a hardware keyboard keeps working).
        click = Gtk.GestureClick()
        click.connect("pressed", lambda *_a: self.grab_focus())
        self.add_controller(click)
        # A tap anywhere on the pad stays on it (nothing under it is reached).
        self.set_can_target(True)
        self.wide = False
        self.position_id = 0
        self.update()

    @staticmethod
    def _label(text, css):
        lab = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER)
        lab.set_max_width_chars(28)
        lab.add_css_class(css)
        return lab

    def _position(self, overlay, widget, alloc):
        """All of the window's top layer, whatever the pad's own size (it
        scrolls when the window is too short). Side by side on a wide window
        (on its side, spanned), stacked on a tall one: decided here, at
        every allocation (a rotation, a span, a fold)."""
        if widget is not self:
            return False
        w, h = overlay.get_width(), overlay.get_height()
        alloc.x, alloc.y, alloc.width, alloc.height = 0, 0, w, h
        wide = bool(w and h and w > h * 1.15)
        if wide != self.wide and not self.closed:
            self.wide = wide
            GLib.idle_add(self._orient)
        return True

    def _orient(self):
        if not self.closed:
            self.inner.set_orientation(
                Gtk.Orientation.HORIZONTAL if self.wide else Gtk.Orientation.VERTICAL
            )
            self.inner.set_spacing(48 if self.wide else 14)
        return False

    def update(self):
        m = self.model
        self.prompt.set_label(m.step.prompt)
        self.hint.set_label(m.step.hint)
        self.dots.set_label(m.dots())
        self.buttons["ok"].set_sensitive(m.can_ok())

    def say(self, text):
        """A line under the dots (e.g. why an answer was not taken)."""
        self.message.set_label(text or "")

    def press(self, key):
        if self.closed:
            return
        self.say("")
        result = self.model.press(key)
        if result == "done":
            texts = self.model.texts()
            self.close()
            self.on_done(texts)
            return
        self.update()

    def cancel(self):
        if not self.closed:
            self.close()
            if self.on_cancel:
                self.on_cancel()

    def _key(self, _ctrl, keyval, _code, _state):
        name = Gdk.keyval_name(keyval) or ""
        if name.startswith("KP_"):
            name = name[3:]
        if len(name) == 1 and name.isdigit():
            self.press(name)
        elif name in ("BackSpace", "Delete"):
            self.press("back")
        elif name in ("Return", "Enter"):
            self.press("ok")
        elif name == "Escape":
            self.cancel()
        else:
            return False
        return True

    def close(self):
        """Away, the digits with it (from the model and every label)."""
        if self.closed:
            return
        self.closed = True
        self.model.clear()
        self.dots.set_label("")
        self.message.set_label("")
        layer, self.layer = self.layer, None
        if layer is not None:
            if self.position_id:
                layer.disconnect(self.position_id)
                self.position_id = 0
            layer.remove_overlay(self)
            win = layer.get_root()
            if getattr(win, "pin_pad", None) is self:
                win.pin_pad = None


def show(window, heading, steps, on_done, cancelled=None, note=None):
    """The pad over `window` (main.Window: its pin_layer); on_done(answers)
    after the last question, cancelled() on Cancel. Returns the pad."""
    old = getattr(window, "pin_pad", None)
    if old is not None:
        old.cancel()
    pad = PinPad(heading, steps, on_done, cancelled, note)
    pad.position_id = window.pin_layer.connect("get-child-position", pad._position)
    window.pin_layer.add_overlay(pad)
    pad.layer = window.pin_layer
    window.pin_pad = pad
    pad.grab_focus()  # any text field under it lets go: no keyboard
    return pad


CSS = """
.pin-pad { background-color: rgba(0, 0, 0, 0.94); padding: 16px; }
.pin-pad .pin-heading { font-size: 15px; font-weight: 700; color: alpha(currentColor, 0.62); }
.pin-pad .pin-prompt { font-size: 24px; font-weight: 800; }
.pin-pad .pin-hint { font-size: 14px; color: alpha(currentColor, 0.62); }
.pin-pad .pin-dots { font-size: 22px; letter-spacing: 6px; min-height: 34px; }
.pin-pad .pin-message { font-size: 14px; color: #ff7b63; min-height: 20px; }
.pin-pad button.pin-key {
  min-width: 68px; min-height: 68px; padding: 0; border-radius: 9999px;
  font-size: 28px; font-weight: 400; border: none; box-shadow: none;
  background-color: rgba(255, 255, 255, 0.12); color: #ffffff;
}
.pin-pad button.pin-key:active { background-color: rgba(255, 255, 255, 0.30); }
.pin-pad button.pin-key.ok { background-color: @accent_bg_color; font-size: 20px; font-weight: 700; }
.pin-pad button.pin-key.ok:disabled { background-color: alpha(@accent_bg_color, 0.35); }
.pin-pad button.pin-key image { -gtk-icon-size: 26px; }
.pin-pad button.pin-cancel {
  min-height: 44px; padding: 0 24px; border-radius: 22px; background: none;
  border: none; box-shadow: none; color: alpha(currentColor, 0.7); font-weight: 700;
}
"""
