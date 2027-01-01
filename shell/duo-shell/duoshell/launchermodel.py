"""The app drawer's list view, pure (tests/test_launchermodel.py).

The drawer shows the apps as a grid (the default) or, like Microsoft
Launcher, as an alphabetical list with a letter header over each section
and an A-Z index down the right edge (tap or scrub it: the list jumps to
that letter, a big letter shows by the finger). The choice is
~/.config/duo-shell/launcher.conf (`view = grid | list`), written by the
toggle in the drawer's header and by Duo Settings; read when the drawer
opens.
"""

import math
import os

from .apps import fold

VIEWS = ("grid", "list")
# The index: "#" for names that do not start with a letter, then A-Z.
INDEX = ["#"] + [chr(c) for c in range(ord("A"), ord("Z") + 1)]


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "duo-shell", "launcher.conf")


def read_view(path=None):
    """`grid` or `list` (anything else, or no file: grid)."""
    try:
        with open(path or config_path()) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    key, value = (p.strip() for p in line.split("=", 1))
                    if key == "view" and value in VIEWS:
                        return value
    except OSError:
        pass
    return "grid"


def write_view(view, path=None):
    if view not in VIEWS:
        raise ValueError(view)
    path = path or config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "w") as f:
        f.write("# The app drawer: grid or list (duo-shell; Duo Settings writes it too)\n")
        f.write("view = %s\n" % view)
    os.replace(tmp, path)


def letter_of(name):
    """The section a name goes in: its first letter (accents dropped,
    upper case), or "#" when it does not start with A-Z."""
    folded = fold(name or "").lstrip()
    first = folded[:1].upper()
    return first if "A" <= first <= "Z" else "#"


def sections(names):
    """[(letter, [names...])] in index order, the names sorted within each
    section (folded); only letters that have names."""
    by = {}
    for name in names:
        by.setdefault(letter_of(name), []).append(name)
    return [(letter, sorted(by[letter], key=fold)) for letter in INDEX if letter in by]


def letter_at(y, middles):
    """The index letter drawn nearest to a finger at `y`. `middles`: the
    letters shown, each with the middle of where it stands."""
    if not middles:
        return None
    return min(middles, key=lambda m: abs(m[1] - y))[0]


def room_below(page, height, last):
    """Empty pixels under a list `height` tall, for its last section (which
    starts at `last`) to reach the top of a view `page` tall."""
    return max(0, math.ceil(page - (height - last)))


def front_outputs(message):
    """The panels a `window_front` event from duo-wc names (a window came
    to the front there by itself: a new window, an app's activation): the
    app grid and the quick menu there make way, or the window would sit
    under them (they are layer surfaces above the windows). Anything that
    is not a list of panel names: none."""
    outputs = message.get("outputs") if isinstance(message, dict) else None
    if not isinstance(outputs, list):
        return []
    return [o for o in outputs if isinstance(o, str) and o]
