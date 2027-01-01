"""App pairs (pairs.py, main.open_pair, the app grid's pick mode): the files
are ones Gio knows, the icon is drawn, a pair opens on both displays.
Run: tests/run-gtk.sh tests/gtk_pairs.py
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()

import fakeshell  # noqa: E402
from fakeshell import Gio, Gtk, Monitor, Shell, dress, picture, spin  # noqa: E402

from duoshell import appmenumodel, launcher, main, pairs, undo, widgets  # noqa: E402

fakeshell.no_layer_shell(launcher, undo)
OUT = os.environ.get("OUT", "/tmp")
SENT = []
main.wc.request = lambda name, **args: SENT.append((name, args))
A, B = "org.example.Files.desktop", "org.example.Editor.desktop"


def info_of(name, title, icon):
    path = os.path.join("/tmp", name)
    with open(path, "w") as f:
        f.write("[Desktop Entry]\nType=Application\nExec=true\nName=%s\nIcon=%s\n" % (title, icon))
    return Gio.DesktopAppInfo.new_from_filename(path)


class Fake(Shell):
    for name in (
        "open_pair launch_on ask_wc make_pair swap_pair delete_pair pick_pair spread_window"
    ).split():
        locals()[name] = getattr(main.Shell, name)

    def __init__(self, app):
        super().__init__()
        self.spreads = appmenumodel.Spreads()
        self.infos = {A: info_of(A, "Files", "folder"), B: info_of(B, "Editor", "text-editor")}
        self.undo = undo.Undo(app, lambda _n: Monitor())
        self.home_layout = {"DSI-1": [[A]], "DSI-2": [[]]}
        self.panel_layout = {"DSI-1": (0, 0, 538, 757), "DSI-2": (564, 0, 538, 757)}
        self.wc_state = {"lit": ["DSI-1", "DSI-2"], "pose": "dual", "windows": []}
        self.grid, self.hints = None, []

    def app_index(self):
        return {i: (None, i.split(".")[-2].lower()) for i in self.infos}, self.infos

    def expect_window(self, output, desktop_id):
        self.hints.append((desktop_id, output))

    def set_home_layout(self, layout):
        self.home_layout = layout

    def add_to_home(self, desktop_id, name):
        main.Shell.add_to_home(self, desktop_id, name)

    def monitor_named(self, name):
        return Monitor(name)

    def grid_for(self, _monitor):
        return self.grid

    def reload(self, pair):
        path = pairs.paths(pair)[0]
        gone = not os.path.exists(path)
        self.infos[pair] = None if gone else Gio.DesktopAppInfo.new_from_filename(path)


def window(i, app, on):
    return {"id": i, "app_id": app, "title": app, "placement": {"output": on}, "minimized": False}


def run(app):
    dress()
    shell = Fake(app)
    grid = shell.grid = launcher.AppGrid(app, shell, Monitor("DSI-2"))
    grid.set_default_size(538, 720)
    shell.pick_pair("DSI-2", A)
    spin(600)
    assert grid.pick_title.get_mapped() and grid.picking[0] == A
    picture(grid, os.path.join(OUT, "pair-pick.png"))
    grid.launch(type("App", (), {"app_id": B, "info": shell.infos[B]})())
    spin(1500)
    assert not shell.hints, "picking starts nothing"
    assert grid.picking is None and not grid.pick_title.get_visible()

    pair = shell.home_layout["DSI-2"][0][0]
    shell.reload(pair)
    info = shell.infos[pair]
    assert info.get_display_name() == "Editor + Files" and info.should_show(), info.get_name()
    assert pairs.members(info) == (B, A), "the held app stays on its display"
    shape = Gtk.Box(spacing=12)
    for kind in ("circle", "squircle", "none"):
        shape.append(widgets.plates().app(info.get_icon(), 62, shape=kind))
    show = Gtk.Window(application=app, child=shape)
    show.present()
    spin(900)
    picture(show, os.path.join(OUT, "pair-icons.png"))
    picture(shell.undo.pill, os.path.join(OUT, "pair-undo.png"))

    shell.launch_on("DSI-1", info)
    assert shell.hints == [(B, "DSI-1"), (A, "DSI-2")], shell.hints
    shell.wc_state["windows"] = [window(1, "files", "DSI-1"), window(2, "editor", "DSI-1")]
    shell.spread_window()
    assert ("move_window", {"window": 1, "target": "DSI-2"}) in SENT, SENT

    shell.hints.clear()
    SENT.clear()
    shell.launch_on("DSI-1", info)
    assert not shell.hints
    assert [n for n, _a in SENT] == ["activate_window", "move_window", "activate_window"], SENT

    shell.swap_pair(pair)
    shell.reload(pair)
    assert pairs.members(shell.infos[pair]) == (A, B)
    shell.delete_pair(pair, "DSI-1")
    assert not any(os.path.exists(p) for p in pairs.paths(pair))
    assert shell.home_layout["DSI-2"] == [[]]
    shell.undo.undo()
    assert all(os.path.exists(p) for p in pairs.paths(pair))
    assert shell.home_layout["DSI-2"] == [[pair]]
    print("ok")


app = Gtk.Application(application_id="org.duo2os.PairsTest")
failed = []


def activate(_app):
    app.hold()
    try:
        run(app)
    except BaseException:
        import traceback

        traceback.print_exc()
        failed.append(1)
    app.quit()


app.connect("activate", activate)
app.run([])
sys.exit(1 if failed else 0)
