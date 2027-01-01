"""A finger that goes across the home screen starts nothing (home.py `_no_tap`).

GTK's click gesture tells a release over the icon it began on even after a
swipe; the page's own drag has seen the finger move. Run: tests/run-gtk.sh
tests/gtk_home_tap.py
"""

import sys
import types

sys.path.insert(0, "/src")

from duoshell.home import HomeScreen  # noqa: E402


class Page:
    """The home screen's touch state, without a panel."""

    def __init__(self):
        self.editing, self.carry, self.press, self.swiped = False, None, None, False
        self.started = []
        self.shell = types.SimpleNamespace(
            open_alarms=lambda _c: self.started.append("clock"),
            app_index=lambda: (None, {}),
        )

    def _hit(self, _x, _y):
        return None

    def _long_press(self, _gesture):
        return False

    def connector(self):
        return "DSI-1"

    def launch_info(self, app, _info, _action=None):
        self.started.append(app)

    for name in ("_begin", "_update", "_end", "_no_tap", "_tapped", "_clock_tapped", "launch_card"):
        locals()[name] = getattr(HomeScreen, name)

    def touch(self, *moves):
        """Down, the moves, up: the drag's end comes before the click's."""
        self.started.clear()
        self._begin(None, 200, 300)
        for dx, dy in moves:
            self._update(None, dx, dy)
        self._end(None, 0, 0)
        self._tapped("a.desktop", object())
        self._clock_tapped()
        self.launch_card("weather")
        return len(self.started)


page = Page()
assert page.touch() == 3, "a tap starts what is under it"
assert page.touch((4, 3)) == 3, "a finger that trembles still taps"
assert page.touch((60, 0), (200, 4)) == 0, "a swipe sideways starts nothing"
assert page.touch((60, 0), (2, 0)) == 0, "there and back starts nothing"
assert page.touch() == 3, "the next tap works again"
page.editing = True
assert page.touch() == 0, "nothing starts while icons are moved"
print("ok")
