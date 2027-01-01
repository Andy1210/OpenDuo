"""App pairs: one icon that opens two apps, one on each display. Pure
(tests/test_pairmodel.py); pairs.py draws the icon and keeps the files.

A pair is a desktop file of its own in ~/.local/share/applications, so the
home screen, the dock, the app grid and the search have it like any app. The
shell opens it itself (main.open_pair); its Exec does nothing.
"""

PREFIX = "openduo-pair-"
APPS = "X-OpenDuo-Pair"  # the two desktop file ids, the left or upper display's first


def is_pair(desktop_id):
    return (desktop_id or "").startswith(PREFIX)


def _value(text):
    """As a desktop file's string: one line, nothing of it an escape."""
    return " ".join(str(text).split()).replace("\\", "\\\\")


def name_of(names):
    return " + ".join(names)


def desktop_file(ids, names, icon, comment=""):
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=" + _value(name_of(names)),
        "Comment=" + _value(comment),
        "Icon=" + _value(icon),
        "Exec=true",
        "%s=%s;" % (APPS, ";".join(ids)),
    ]
    return "\n".join(lines) + "\n"


def members(value):
    """The two apps from the key's value; None when it is not a pair's."""
    ids = [i.strip() for i in (value or "").split(";") if i.strip()]
    return tuple(ids) if len(ids) == 2 and ids[0] != ids[1] else None


def can_pair(desktop_id):
    return bool(desktop_id) and not is_pair(desktop_id) and ";" not in desktop_id


def arranged(held, picked, here, first):
    """The pair's order: the app held stays on the display it was held on."""
    return (held, picked) if here == first else (picked, held)
