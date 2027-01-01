"""What plays, for the quick menu's card and the lock screen's: the players on
the session bus (MPRIS, org.mpris.MediaPlayer2.*) read into plain facts, the
one of them that is shown, the line sent to the lock and where the lock draws
it. media.py talks to the bus.

A player's words are any app's (a browser hands on a web page's): they are cut
to a length and lose their control characters, and a cover is taken only when
it is a file on the phone (an address would be fetched by the shell, and tell
somebody what is being listened to).

Pure; tests/test_mediamodel.py.
"""

import json
import os
from urllib.parse import unquote, urlsplit

from . import lockpad

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"

MAX_TEXT = 120
ACTIONS = ("previous", "toggle", "next")
METHODS = {"previous": "Previous", "toggle": "PlayPause", "next": "Next"}
ICONS = {
    "previous": "media-skip-backward-symbolic",
    "play": "media-playback-start-symbolic",
    "pause": "media-playback-pause-symbolic",
    "next": "media-skip-forward-symbolic",
}


def text(value):
    """One line of a player's words."""
    if isinstance(value, (list, tuple)):
        value = ", ".join(v for v in value if isinstance(v, str) and v.strip())
    if not isinstance(value, str):
        return ""
    line = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return line if len(line) <= MAX_TEXT else line[: MAX_TEXT - 1].rstrip() + "…"


def cover(url):
    """The path of a cover that is a file here, or None."""
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        return None
    path = unquote(parts.path)
    return path if os.path.isabs(path) and "\0" not in path else None


def player(name, root, props):
    """The facts of one player from its two interfaces' properties."""
    meta = props.get("Metadata")
    meta = meta if isinstance(meta, dict) else {}
    controls = props.get("CanControl") is not False
    return {
        "name": name,
        "app": text(root.get("Identity")),
        "desktop": text(root.get("DesktopEntry")),
        "can_raise": root.get("CanRaise") is True,
        "status": props.get("PlaybackStatus"),
        "title": text(meta.get("xesam:title")),
        "artist": text(meta.get("xesam:artist")) or text(meta.get("xesam:album")),
        "cover": cover(meta.get("mpris:artUrl")),
        "previous": controls and props.get("CanGoPrevious") is True,
        "next": controls and props.get("CanGoNext") is True,
        "toggle": controls
        and (props.get("CanPause") is True or props.get("CanPlay") is True),
    }  # fmt: skip


def wanted(p):
    """Whether a player has something to show: a stopped one has not. One that
    does not say what it plays (a file without tags) goes by the app's name."""
    return p["status"] in ("Playing", "Paused") and bool(p["title"] or p["artist"] or p["app"])


def front(players, order):
    """The player shown: the one that plays, of several the one that began
    last; else the one that was paused last. `order`: names, the newest change
    of state last."""
    able = [p for p in players.values() if wanted(p)]
    rank = {name: i for i, name in enumerate(order)}
    return max(
        able, key=lambda p: (p["status"] == "Playing", rank.get(p["name"], -1)), default=None
    )


def playing(p):
    return p is not None and p["status"] == "Playing"


# -- the lock screen -------------------------------------------------------------------


def lock_message(p):
    """What the lock is told (beside the call card), or None."""
    if p is None:
        return None
    return {
        "title": p["title"] or p["app"],
        "artist": p["artist"],
        "playing": playing(p),
        "can": [a for a in ACTIONS if p[a]],
    }


def parse_message(line):
    """The lock's side: (True, the card or None), or (False, None) when the
    line says nothing about it."""
    try:
        msg = json.loads(line)
    except (ValueError, TypeError):
        return False, None
    if not isinstance(msg, dict) or "media" not in msg:
        return False, None
    m = msg["media"]
    if not isinstance(m, dict) or not text(m.get("title")):
        return True, None
    can = m.get("can")
    return True, {
        "title": text(m["title"]),
        "artist": text(m.get("artist")),
        "playing": m.get("playing") is True,
        "can": [a for a in ACTIONS if isinstance(can, list) and a in can],
    }


def parse_action(line):
    """The shell's side: the button pressed on the lock, or None."""
    try:
        msg = json.loads(line)
    except (ValueError, TypeError):
        return None
    action = msg.get("media") if isinstance(msg, dict) else None
    return action if action in ACTIONS else None


KEYPAD_TOP = 0.36  # of the height: where a PIN lock's keypad begins
CARD_H = 64.0
BUTTON_R = 22.0


def lock_layout(width, height, pin_lock):
    """Where the lock draws the card: {"box": (x, y, w, h), "text": (x, w),
    "title_y", "artist_y", "buttons": [(action, cx, cy, r)], "down": how far
    what stands under it moves}.

    Under the date; a PIN lock's prompt and keypad move down for it. On its
    side a PIN lock has the room beside the keypad instead."""
    if pin_lock and width > height:
        w, h = min(width * 0.3, 236.0), 128.0
        x, y = width - w - 16, height * 0.62 - h / 2
        step = w / 3.6
        cx, cy = x + w / 2, y + h - 36
        words, top, down = (x + 16, w - 32), y + 30, 0.0
    else:
        w, h = min(width - 40, 460.0), CARD_H
        x, y = (width - w) / 2, height * 0.225 + 20
        step = 2 * BUTTON_R + 8
        cx, cy = x + w - 12 - BUTTON_R - step, y + h / 2
        words = (x + 20, cx - step - BUTTON_R - 8 - (x + 20))
        top, down = y + 27, h + 14
    return {
        "box": (x, y, w, h),
        "text": words,
        "title_y": top,
        "artist_y": top + 21,
        "buttons": [(a, cx + (i - 1) * step, cy, BUTTON_R) for i, a in enumerate(ACTIONS)],
        "down": down,
    }


def keypad(width, height, down):
    """A PIN lock's keypad, `down` lower for the card: it ends above the
    "Emergency call" button all the same."""
    return lockpad.keypad(width, height - (22 if down else 0), top=height * KEYPAD_TOP + down)


def button_at(layout, card, x, y):
    """The button under a finger, of those that do something."""
    for action, cx, cy, r in layout["buttons"]:
        if action in card["can"] and (x - cx) ** 2 + (y - cy) ** 2 <= (r + 4) ** 2:
            return action
    return None
