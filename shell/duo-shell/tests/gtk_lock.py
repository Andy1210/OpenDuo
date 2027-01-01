"""The lock screen's drawing in the GTK container (tests/run-gtk.sh): the
keypad, a wrong PIN, a call and the emergency keypad painted without a
compositor (the Wayland modules are stand-ins), on the gradient, on black and
over a wallpaper. Pictures to $OUT, in the palette of $PALETTE."""

import os
import sys
import types

import cairo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

OUT = os.environ.get("OUT", "/tmp")
PALETTE = os.environ.get("PALETTE", "green")
LIGHT = os.environ.get("STYLE") == "light"


class Anything(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {})


for name in (
    "pywayland", "pywayland.client", "protocols", "protocols.wayland",
    "protocols.viewporter", "protocols.ext_session_lock_v1",
):  # fmt: skip
    sys.modules.setdefault(name, Anything(name))

from duoshell import emergencymodel, fingermodel, lockclient, lockpad, look  # noqa: E402

W, H = 538, 757


def client(**given):
    """A lock client without a display."""
    c = object.__new__(next(k for k in vars(lockclient).values() if hasattr(k, "paint_card")))
    c.swipe = False
    c.entry = lockpad.Entry(None, verify=lambda _pin: False)
    c.call = c.emergency = c.emergency_calling = None
    c.call_sock = object()
    c.card_hidden = c.speaker = False
    c.media = c.media_told = None
    c.pressed = {}
    c.panels = []
    c.offer = dict(emergencymodel.DEFAULT_OFFER)
    c.view = fingermodel.FingerView()
    c.light = LIGHT
    c.roles, c.dark_roles = (
        {n: look.rgb(v) for n, v in look.colours(PALETTE, light).items()}
        for light in (LIGHT, False)
    )
    c.want = {"path": None, "mode": "span", "dim": 20, "black": False}
    vars(c).update(given)
    return c


def paint(name, c, wall=None, wide=False):
    panel = types.SimpleNamespace(wall_now=wall, call_buttons=[])
    w, h = panel.size = (H, W) if wide else (W, H)
    c.place_keys(panel)
    image = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c.paint(cairo.Context(image), w, h, panel, None)
    image.write_to_png(os.path.join(OUT, "lock-%s-%s.png" % (name, PALETTE)))
    image.flush()
    b, g, r = bytes(image.get_data()[:3])
    return r, g, b


def main():
    failures = []
    pin = client()
    pin.entry.digits = "123"
    top = paint("pin", pin)
    want = tuple(round(255 * v) for v in pin.roles["card"])
    if any(abs(a - b) > 2 for a, b in zip(top, want)):
        failures.append("the ground is %s, not the palette's %s" % (top, want))
    black = client(swipe=True)
    black.want["black"] = True
    if paint("black", black) != (0, 0, 0):
        failures.append("the black ground is not black")
    call = {"kind": "incoming", "caller": "Anna Example", "state": "incoming", "path": "/1"}
    paint("call", client(call=call))
    paint("in-call", client(call=dict(call, kind="active", state="active", since=1), speaker=True))
    paint("emergency", client(emergency=emergencymodel.Entry()))
    song = {"title": "The long way home from the river", "artist": "Ann Example", "playing": True}
    song["can"] = ["toggle", "next"]
    for swipe in (False, True):
        for wide in (False, True):
            name = "media-%s%s" % ("swipe" if swipe else "pin", "-wide" if wide else "")
            paint(name, client(media=song, swipe=swipe), wide=wide)
    # The keypad keeps its place while a PIN is typed; then the card comes.
    typing = client()
    panel = types.SimpleNamespace(size=(W, H))
    typing.panels = [panel]
    typing.draw = lambda _panel: None
    typing.place_keys(panel)
    before = panel.keys
    typing.entry.digits = "12"
    typing.set_media(song)
    typing.redraw()
    if panel.keys != before or typing.media_shown():
        failures.append("the keypad moved under the finger")
    typing.entry.digits = ""
    typing.redraw()
    if panel.keys == before or not typing.media_shown():
        failures.append("the card did not come after the typing")
    white = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    ctx = cairo.Context(white)
    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    wrong = client()
    wrong.entry.message = "wrong"
    paint("white", wrong, wall=(white, W, H, None))
    print("lock: ok" if not failures else "lock: FAILED: " + "; ".join(failures))
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
