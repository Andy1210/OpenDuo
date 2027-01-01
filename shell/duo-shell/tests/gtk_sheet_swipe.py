"""The quick menu pushed up from anywhere on it, and the app grid down, with a
real finger (touchscreen.py): it follows 1:1, what was under the finger is not
pressed, sliders and cards keep their sideways drag, a list scrolls first.
Run: tests/run-gtk.sh tests/gtk_sheet_swipe.py
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fakeshell  # noqa: E402
from fakeshell import Gtk, Monitor, Shell, dress, spin  # noqa: E402
from touchscreen import Screen, middle  # noqa: E402

from duoshell import appmenu, launcher, main, notifications, quickmenu, system  # noqa: E402

fakeshell.no_layer_shell(appmenu, launcher, notifications, quickmenu)
PRESSED = []


def swipe(screen, window, at, dx, dy, ms=160):
    screen.down(window, *at)
    screen.move(dx, dy, steps=8, ms=ms, spin=spin)
    screen.up()


def quick(app, screen):
    system.has_backlight = lambda: True
    system.read_brightness = lambda: 60
    system.rfkill_blocked = lambda _kind: False
    shell = Shell()
    menu = quickmenu.QuickMenu(app, shell, Monitor())
    menu.set_default_size(538, 757)
    for key, tile in menu.tiles.items():
        tile.connect("clicked", lambda _b, key=key: PRESSED.append(key))
        tile._clicked = lambda _callback: None  # the press counts, not what it does
    menu.brightness.on_change = lambda v: PRESSED.append(("brightness", v))
    menu.brightness_writes.set = lambda _v: None

    def opened():
        PRESSED.clear()
        menu.open_menu()
        for _ in range(40):
            spin(50)
            if menu.slide.shown == 1.0 and not menu.slide.moving():
                break
        assert menu.get_visible() and menu.slide.shown == 1.0
        spin(100)

    opened()
    screen.down(menu, *middle(menu.wifi))
    spin(60)
    screen.up()
    spin(80)
    assert PRESSED == ["wifi"], "a tap on a tile: %s" % PRESSED

    header = (80, 90)
    empty = (269, 700)
    for name, at in (
        ("a tile", middle(menu.wifi)),
        ("a small tile", middle(menu.torch)),
        ("the header", header),
        ("the slider", middle(menu.brightness)),
        ("below the notifications", empty),
        ("the handle", (269, 748)),
    ):
        opened()
        swipe(screen, menu, at, 4, -90)
        spin(700)
        assert not menu.get_visible(), "a flick up on %s does not close it" % name
        assert not PRESSED, "%s: %s" % (name, PRESSED)
        print("up from %s: closed" % name, flush=True)

    # It follows the finger, and goes back when hardly moved and let go at rest.
    opened()
    x, y = middle(menu.wifi)
    screen.down(menu, x, y)
    screen.move(0, -20, steps=2, ms=40, spin=spin)
    spin(80)
    before = menu.slide.shown
    screen.move(0, -75.7, steps=6, ms=120, spin=spin)
    spin(150)
    assert abs((before - menu.slide.shown) - 0.1) < 0.004, (before, menu.slide.shown)
    assert menu.slide.shown > 0.86
    screen.up()
    spin(700)
    assert menu.get_visible() and menu.slide.shown == 1.0 and not PRESSED, PRESSED
    # Pushed far and let go at rest: closed; caught on its way: held.
    screen.down(menu, x, 500)
    screen.move(0, -400, steps=8, ms=160, spin=spin)
    spin(150)
    assert 0.4 < menu.slide.shown < 0.55, menu.slide.shown
    screen.up()
    spin(700)
    assert not menu.get_visible()
    opened()
    menu.close_menu()
    spin(45)
    screen.down(menu, x, 300)  # on its way out
    spin(150)
    held = menu.slide.shown
    assert 0.0 < held < 1.0 and not menu.slide.moving() and menu.get_visible(), held
    screen.move(0, 300, steps=6, ms=120, spin=spin)
    screen.up()
    spin(700)
    assert menu.get_visible() and menu.slide.shown == 1.0, "caught and pulled back in"

    # Held until its Settings page opens, then moved: that finger is no push.
    menu.open_settings = lambda page=None: PRESSED.append(page)
    screen.down(menu, *middle(menu.wifi))
    spin(700)
    screen.move(0, -120, spin=spin)
    screen.up()
    spin(200)
    assert PRESSED == ["wifi"] and menu.slide.shown == 1.0, (PRESSED, menu.slide.shown)
    PRESSED.clear()

    # A slider sideways, and a tap on it.
    x, y = middle(menu.brightness)
    swipe(screen, menu, (x, y), 60, 3)
    assert PRESSED and menu.slide.shown == 1.0, "the slider's drag"
    value = menu.brightness.get_value()
    screen.down(menu, x - 60, y)
    spin(50)
    screen.up()
    spin(50)
    assert menu.brightness.get_value() < value, "the slider's tap"

    # Notifications: sideways dismisses; a long list scrolls first.
    gone = []
    nid = shell.notifications.add("Parcel", "On its way", "Mail")
    menu.refresh_notifications()
    spin(300)
    shell.notifications.dismiss = lambda n, *_a: gone.append(n)
    card = menu.cards[nid][1]
    swipe(screen, menu, middle(card), 330, 2, ms=200)
    spin(200)
    assert gone == [nid], gone
    assert menu.get_visible() and menu.slide.shown == 1.0
    for i in range(14):
        shell.notifications.add("Message %d" % i, "Text", "Chats")
    menu.refresh_notifications()
    spin(400)
    adj = menu.scroll.get_vadjustment()
    room = quickmenu.room_below(adj)
    assert room > 100, room
    swipe(screen, menu, (269, 600), 0, -80)
    spin(900)
    assert menu.get_visible() and adj.get_value() > 40, adj.get_value()
    adj.set_value(adj.get_upper())
    spin(300)
    assert quickmenu.room_below(adj) < 0.5
    swipe(screen, menu, (269, 600), 0, -120)
    spin(700)
    assert not menu.get_visible(), "at the list's end the swipe closes"
    print("quick menu: ok", flush=True)
    menu.destroy()


def grid(app, screen):
    launcher.applist.installed_apps = lambda: [
        types.SimpleNamespace(
            name="App %02d" % i, short="App %02d" % i, icon=None, app_id="%d" % i, fields=["app"]
        )
        for i in range(60)
    ]
    sheet = launcher.AppGrid(app, Shell(), Monitor())
    sheet.set_default_size(538, 709)
    sheet.launch = lambda a: PRESSED.append(a.app_id)
    launcher.launchermodel.read_view = lambda: "grid"
    PRESSED.clear()

    def opened():
        sheet.open_grid()
        for _ in range(40):
            spin(50)
            if sheet.slide.shown == 1.0 and not sheet.slide.moving():
                break
        spin(150)

    # Drawn once ahead: never open for the shell, gone by itself, once only.
    sheet.warm()
    assert sheet.get_visible() and not sheet.is_open()
    sheet.close_grid()
    spin(600)
    assert sheet.warmed and not sheet.get_visible() and sheet.slide.shown == 0.0
    assert not sheet.slide.faint
    sheet.warm()
    assert not sheet.get_visible()
    # Opened in the middle of it.
    sheet.warmed = False
    sheet.warm()
    sheet.toggle()
    assert sheet.is_open()
    spin(1800)
    assert sheet.is_open() and sheet.slide.shown == 1.0 and not sheet.slide.faint
    sheet.close_grid()
    spin(700)
    assert not sheet.get_visible()

    opened()
    swipe(screen, sheet, (269, 300), 0, -120)  # up: the list scrolls
    spin(900)
    adj = sheet.scroll.get_vadjustment()
    assert sheet.get_visible() and adj.get_value() > 60
    adj.set_value(0)
    spin(200)
    swipe(screen, sheet, (269, 300), 3, 110)
    spin(700)
    assert not sheet.get_visible() and not PRESSED, "down from the top closes it"
    opened()
    assert sheet.slide.shown == 1.0
    sheet.set_view("list")
    spin(400)
    _ok, strip = sheet.index.compute_bounds(sheet)
    swipe(screen, sheet, (strip.get_x() + 12, strip.get_y() + 60), 0, 200)
    spin(500)
    assert sheet.get_visible() and sheet.slide.shown == 1.0, "a scrub on the index is no push"
    print("app grid: ok", flush=True)
    sheet.destroy()


def bottom_edge(app):
    """duo-wc's swipes up from the bottom edge, through main.Shell's own code."""

    class Dock:
        mode, shown = None, 0

        def show_dock(self, _mode):
            self.shown += 1

    class DeskMenu:
        visible = True

        def get_visible(self):
            return self.visible

        def close_menu(self):
            self.visible = False

    shell, dock, toggled = Shell(), Dock(), []
    grid = launcher.AppGrid(app, shell, Monitor())
    grid.set_default_size(538, 709)
    shell.app_menus, shell.quicks, shell.desk_menus = {}, {}, {}
    shell.grids = {"DSI-1": grid}
    shell.bars = {"DSI-1": types.SimpleNamespace(monitor=grid.monitor)}
    shell.wc_state = {"lit": ["DSI-1"], "windows": []}
    shell.grid_for = lambda _monitor: grid
    shell.dock_for = lambda _output: dock
    shell.toggle_desk_menu = toggled.append
    shell.tour = types.SimpleNamespace(swiped=lambda *_a: None)
    shell.open_grid_on = lambda name: main.Shell.open_grid_on(shell, name)

    def up(kind, wait=800):
        main.Shell.edge_swipe(shell, {"edge": "bottom", "kind": kind, "output": "DSI-1"})
        spin(wait)
        return grid.is_open()

    def still():
        return grid.slide.shown == (1.0 if grid.is_open() else 0.0) and not grid.slide.moving()

    assert not up("hold") and not up("home") and dock.shown == 0
    assert not up("short") and dock.shown == 1, "closed: the short one shows the dock"
    for want in (True, False, True):
        assert up("long") is want and still(), want
    assert not up("short") and still() and dock.shown == 1, "closes, no dock"
    assert up("long") and not up("home") and still()
    assert up("long") and up("hold") and still(), "the overview's: not the shell's"
    # Caught on its way: it turns back, or goes on; never half open.
    up("long", 60)
    assert grid.closing and up("long") and still(), "closing: back in"
    up("long", 60)
    assert not up("short") and still() and dock.shown == 1, "closing: goes on"
    up("long", 60)
    assert not up("long") and still(), "opening: turns back"
    # Being drawn ahead is not open.
    grid.warmed = False
    grid.warm()
    assert up("long") and still()
    assert not up("long")
    shell.desk_menus["DSI-1"] = menu = DeskMenu()
    assert not up("short") and not menu.visible and dock.shown == 1 and not toggled
    print("bottom edge: ok", flush=True)
    grid.destroy()


Gtk.init()
screen = Screen()
dress()
app = Gtk.Application(application_id="org.duo2os.TestSwipe")
app.register(None)
quick(app, screen)
grid(app, screen)
bottom_edge(app)
print("ok")
