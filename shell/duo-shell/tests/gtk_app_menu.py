"""The app menu with a real finger (touchscreen.py): held apps of the dock,
the app grid and list, the home screen, the taskbar and a desk's app menu.
Holding opens the menu while the finger is down, letting go starts nothing,
the next tap works. Run: tests/run-gtk.sh tests/gtk_app_menu.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fakeshell  # noqa: E402
from fakeshell import Gio, GLib, Gtk, Monitor, Shell, dress, spin  # noqa: E402
from touchscreen import Screen, middle  # noqa: E402

from duoshell import appmenu, deskmenu, dock, home, homemodel, launcher, main, taskbar  # noqa: E402

fakeshell.no_layer_shell(appmenu, deskmenu, dock, home, launcher, taskbar)
HOLD, TAP = 750, 60
SENT = []
EDITOR, TERM = "org.example.Editor.desktop", "foot.desktop"
FILES = {
    EDITOR: "Name=Editor\nExec=true\nDBusActivatable=false\nActions=new-window;private;\n"
    "[Desktop Action new-window]\nName=New Window\nExec=true -w\n"
    "[Desktop Action private]\nName=New Private Window\nExec=true -p\n",
    TERM: "Name=Terminal\nExec=true\n",
    "org.example.One.desktop": "Name=One\nExec=true\nSingleMainWindow=true\n",
}


def installed():
    os.makedirs("/tmp/apps", exist_ok=True)
    infos = {}
    for name, text in FILES.items():
        path = os.path.join("/tmp/apps", name)
        with open(path, "w") as f:
            f.write("[Desktop Entry]\nType=Application\nIcon=text-editor\n" + text)
        infos[name] = Gio.DesktopAppInfo.new_from_filename(path)
        assert infos[name] is not None, name
    return infos


def window(i, app, title, on="DSI-1"):
    return {"id": i, "app_id": app, "title": title, "placement": {"output": on}, "minimized": False}


class TestShell(Shell):
    """main.Shell's own app menu, over a state of this test's."""

    app = None
    close_app_menu = main.Shell.close_app_menu
    close_app_menus = main.Shell.close_app_menus

    def __init__(self, app, infos):
        super().__init__()
        self.app, self.infos, self.app_menus = app, infos, {}
        self.pins = [EDITOR, TERM]
        self.started = []
        self.home_layout = {"DSI-1": homemodel.normalize([[EDITOR, TERM]])}
        self.wc_state = {"lit": ["DSI-1", "DSI-2"], "pose": "dual", "windows": []}
        self.weather = self.agenda = None

    def open_app_menu(self, *args, **more):
        main.Shell.open_app_menu(self, *args, **more)
        for menu in self.app_menus.values():  # the panel's free room
            menu.set_default_size(538, 709)

    def app_index(self):
        return {d: (None, d.rsplit(".", 2)[-2].lower()) for d in self.infos}, self.infos

    def monitor_named(self, name):
        return Monitor(name)

    def pinned_on(self, _output):
        return self.pins

    def toggle_pin(self, desktop_id, _output):
        self.pins = dock.dockmodel.toggle_pin(self.pins, desktop_id)

    def launch_on(self, output, info, action=None, span=False):
        self.started.append((info.get_id(), output, action, span))

    def desk_launch(self, output, info, _display):
        self.launch_on(output, info)

    def expect_window(self, *_args):
        self.started.append("launch")

    def windows(self, *windows):
        self.wc_state["windows"] = list(windows)
        for menu in self.app_menus.values():
            menu.update()

    def menu(self):
        shown = [m for m in self.app_menus.values() if m.get_visible()]
        return shown[0] if shown else None


def rows(menu):
    return [
        row.label.get_label()
        for name in appmenu.model.GROUPS
        for row in menu.rows[name].values()
        if row.get_mapped()
    ]


def tapped():
    """A tap on a running app: to the front, or on a desk aside again."""
    return [args for name, args in SENT if name in ("activate_window", "minimize_window")]


def hold_and_tap(screen, shell, where, surface, widget, lift=(0, 0)):
    """Hold `widget`, let go, then tap it."""
    shell.started.clear()
    SENT.clear()
    x, y = middle(widget())
    screen.down(surface, x, y)
    spin(HOLD)
    menu = shell.menu()
    assert menu is not None, "%s: no menu while the finger is down" % where
    screen.move(*lift)
    screen.up()
    spin(150)
    assert shell.menu() is menu, "%s: the lift closed the menu" % where
    assert not shell.started and not SENT, "%s: %s %s" % (where, shell.started, SENT)
    names = rows(menu)
    shell.close_app_menus()
    spin(100)
    screen.down(surface, x, y)
    spin(TAP)
    screen.up()
    spin(200)
    assert shell.menu() is None
    assert shell.started or tapped(), "%s: the next tap does nothing" % where
    print("%s: %s" % (where, names), flush=True)
    return names


def on_the_dock(app, screen, shell):
    pill = dock.Dock(app, shell, Monitor())
    pill.set_default_size(506, 86)
    shell.windows(window(1, "editor", "Letter"), window(2, "editor", "Shopping list"))
    pill.show_dock("home")
    pill.set_size_request(506, 86)
    spin(400)
    first = pill.row.get_first_child
    names = hold_and_tap(screen, shell, "dock", pill, first, lift=(6, 3))
    assert names == [
        "Shopping list", "Letter", "New window", "Open on the other display",
        "Open across both displays", "Open as a small window", "Full screen",
        "Pair with another app", "New Private Window", "Unpin from the dock", "Close all windows",
    ], names  # fmt: skip

    # Rows follow the windows, in place.
    SENT.clear()
    screen.down(pill, *middle(first()))
    spin(HOLD)
    screen.up()
    menu = shell.menu()
    spin(300)
    letter = menu.rows["windows"][("window", 1)]
    shell.windows(window(2, "editor", "Shopping list"), window(1, "editor", "Letter to Ann"))
    assert menu.rows["windows"][("window", 1)] is letter, "the row was made anew"
    assert rows(menu)[:2] == ["Shopping list", "Letter to Ann"], rows(menu)
    for icon in appmenu.ICONS.values():
        theme = Gtk.IconTheme.get_for_display(menu.get_display())
        assert theme.has_icon(icon), icon
    assert all(r.button.get_height() >= 44 for g in menu.rows.values() for r in g.values())
    # Its close button closes that window only, and the menu stays.
    screen.down(menu, *middle(letter.close))
    spin(TAP)
    screen.up()
    spin(100)
    assert SENT == [("close_window", {"window": 1})], SENT
    shell.windows(window(2, "editor", "Shopping list"))
    spin(100)
    assert "Close all windows" not in rows(menu) and "Letter to Ann" not in rows(menu)
    # A tap beside it closes it and does nothing else.
    screen.down(menu, 5, 5)
    spin(TAP)
    screen.up()
    spin(100)
    assert shell.menu() is None and len(SENT) == 1 and not shell.started, SENT
    # A row does what it says, once.
    for row, want in (
        (("new-window", "new-window"), [(EDITOR, "DSI-1", "new-window", False)]),
        (("action", "private"), [(EDITOR, "DSI-1", "private", False)]),
        (("span", None), ("move_window", {"window": 2, "target": "span"})),
        (("other-display", "DSI-2"), ("move_window", {"window": 2, "target": "DSI-2"})),
        (("window", 2), ("activate_window", {"window": 2})),
    ):
        shell.started.clear()
        SENT.clear()
        screen.down(pill, *middle(first()))
        spin(HOLD)
        screen.up()
        spin(300)
        menu = shell.menu()
        found = next(g[row] for g in menu.rows.values() if row in g)
        screen.down(menu, *middle(found.button))
        spin(TAP)
        screen.up()
        spin(150)
        assert shell.menu() is None, row
        assert (shell.started == want) if isinstance(want, list) else (SENT == [want]), (row, SENT)
    # The last window gone and no desktop file: nothing left to show.
    shell.windows(window(9, "odd", "Odd"))
    shell.open_app_menu("DSI-1", None, "odd", (200, -90, 62, 74), from_bottom=True)
    spin(200)
    assert rows(shell.menu()) == [
        "Odd", "Open on the other display", "Open across both displays",
        "Open as a small window", "Full screen",
    ]  # fmt: skip
    shell.windows()
    assert shell.menu() is None
    # Many windows scroll, the card stays inside the panel.
    shell.windows(*(window(i, "editor", "Text %d" % i) for i in range(20, 32)))
    shell.open_app_menu("DSI-1", EDITOR, None, (430, -90, 62, 74), from_bottom=True)
    menu = shell.menu()
    spin(300)
    ok, card = menu.card.compute_bounds(menu)
    assert ok and menu.windows.get_height() < 12 * 44, menu.windows.get_height()
    edge = appmenu.model.MARGIN
    assert card.get_x() >= edge and card.get_x() + card.get_width() <= menu.get_width() - edge
    assert card.get_y() >= edge and card.get_y() + card.get_height() <= menu.get_height() - edge
    shell.close_app_menus()
    shell.windows()
    pill.destroy()


def on_the_grid(app, screen, shell):
    launcher.applist.installed_apps = lambda: [
        launcher.applist.App(d, i.get_name(), None, [i.get_name()], i)
        for d, i in shell.infos.items()
    ]
    grid = launcher.AppGrid(app, shell, Monitor())
    grid.set_default_size(538, 709)
    grid.close_grid = lambda: None
    grid.launch = lambda a: shell.started.append(a.app_id)
    grid.populate()
    for view in ("grid", "list"):
        grid.set_view(view)
        grid.present()
        grid.slide.place(1.0)
        spin(600)
        if view == "grid":
            tile = lambda: grid.flow.get_child_at_index(1).button  # noqa: E731
        else:
            row = next(
                r for r in children(grid.listbox) if r.app and r.app.app_id.endswith("One.desktop")
            )
            tile = lambda: row.button  # noqa: E731
        names = hold_and_tap(screen, shell, view, grid, tile, lift=(0, 40))
        assert names == [
            "Open on the other display", "Open across both displays",
            "Open as a small window", "Pair with another app", "Add to home screen", "Pin to the dock",
        ], names  # fmt: skip
    grid.destroy()


def children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


def on_the_home_screen(app, screen, shell):
    page = home.HomeScreen(app, shell, Monitor())
    page.set_default_size(538, 757)
    page.launch_info = lambda app, *_a: shell.started.append(app)
    page.present()
    spin(700)

    def icon():
        return page.pages[0][1][0][1]

    names = hold_and_tap(screen, shell, "home", page, icon, lift=(5, 5))
    assert names[-2:] == ["Edit home screen", "Unpin from the dock"], names
    assert not page.editing
    # Held, then moved: the icon is carried, and put down where it is let go.
    screen.down(page, *middle(icon()))
    spin(HOLD)
    assert shell.menu() is not None
    screen.move(150, 20, spin=spin)
    spin(100)
    assert shell.menu() is None and page.editing and page.carry["app"] == EDITOR
    screen.up()
    spin(200)
    assert page.carry is None
    page.set_editing(False)
    # Held on nothing: the edit mode, as ever.
    x, y = middle(page.pages[0][1][6][1])
    screen.down(page, x, y)
    spin(HOLD)
    screen.up()
    assert page.editing and shell.menu() is None
    page.destroy()


def on_a_desk(app, screen, shell):
    shell.wc_state.update(lit=["DP-1", "DSI-1"])
    desk = Monitor("DP-1", 900, 700)
    shell.windows(window(4, "foot", "shell", on="DP-1"))
    bar = taskbar.Taskbar(app, shell, desk)
    bar.set_default_size(900, taskbar.HEIGHT)
    bar.populate(force=True)
    bar.present()
    spin(400)
    names = hold_and_tap(screen, shell, "taskbar", bar, bar.row.get_last_child)
    assert names == [
        "shell", "New window", "Open on the other display", "Unpin from the taskbar",
    ], names  # fmt: skip
    bar.destroy()
    menu = deskmenu.DeskMenu(app, shell, desk)
    menu.set_default_size(900, 650)
    menu.close_menu = lambda: None
    menu.open_menu()
    spin(400)
    names = hold_and_tap(screen, shell, "desk menu", menu, lambda: menu.list.get_row_at_index(0))
    assert len(shell.started) == 1, shell.started
    assert "Pin to the taskbar" in names or "Unpin from the taskbar" in names, names
    menu.destroy()


def across_both(shell):
    """An app started across both panels: its first new window is spread."""
    index = shell.app_index()[0]
    shell.windows(window(1, "editor", "Old"))
    shell.spreads = appmenu.model.Spreads()
    shell.spreads.add(appmenu.model.Spread(EDITOR, shell.wc_state, index, 0, 1e9))
    shell.ask_wc = lambda *a, **k: main.Shell.ask_wc(shell, *a, **k)
    SENT.clear()
    main.Shell.spread_window(shell)
    shell.windows(window(1, "editor", "Old"), window(2, "foot", "Other"))
    main.Shell.spread_window(shell)
    assert not SENT, SENT
    shell.windows(window(1, "editor", "Old"), window(3, "editor", "New"))
    main.Shell.spread_window(shell)
    assert SENT == [("move_window", {"window": 3, "target": "span"})], SENT
    assert not shell.spreads.waiting


def a_carried_window_ticks(shell):
    ticks = []
    shell.haptics = type("Haptics", (), {"tick": lambda self: ticks.append(1)})()
    target = {"event": "drop_target", "window": 11, "kind": "half", "output": "DSI-2"}
    main.Shell.on_event(shell, target)
    assert len(ticks) == 1
    shell.haptics = None  # no feedbackd: nothing
    main.Shell.on_event(shell, target)
    assert len(ticks) == 1


def run():
    Gtk.init()
    screen = Screen()
    dress()
    app = Gtk.Application(application_id="org.duo2os.TestAppMenu")
    app.register(None)
    for module in (appmenu, dock, main, taskbar):
        module.wc.request = lambda name, **args: SENT.append((name, args))
    shell = TestShell(app, installed())
    for place in (on_the_dock, on_the_grid, on_the_home_screen, on_a_desk):
        place(app, screen, shell)
        shell.close_app_menus()
        GLib.MainContext.default().iteration(False)
    across_both(shell)
    a_carried_window_ticks(shell)
    print("ok")


run()
