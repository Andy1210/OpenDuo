"""The look the user picks in Settings > Appearance: the palette, the shape of
the app icons and the dock's mode. duo-shell, duo-lock and Duo Settings read
the same file, ~/.config/duo2/look.conf (`key = value`, beside
appearance.conf), and take their colours from the same table here: this
module is in both programs, byte for byte the same (a test compares them).
Pure (tests/test_look.py). Nothing here depends on the wallpaper.
"""

import math
import os
import re

SHAPES = ("circle", "square", "squircle", "rounded", "none")
PALETTES = ("green", "blue", "amber", "burgundy", "grey")
DOCKS = ("shared", "same", "separate", "left", "right")
BARS = ("split", "same", "left", "right")
# Where an app started from the dock opens (dockmodel.target).
OPENS = ("auto", "tapped", "free", "last")
# The size of the text (the apps': duo-appearance; the shell's: scaled()).
TEXT_SCALE = {"normal": 1.0, "large": 1.15, "larger": 1.3}
MOTIONS = ("full", "less")  # less: nothing flies or slides, things are there at once
CHOICES = {
    "palette": PALETTES,
    "icons": SHAPES,
    "dock": DOCKS,
    "bar": BARS,
    "open": OPENS,
    "text": tuple(TEXT_SCALE),
    "motion": MOTIONS,
}
DEFAULT = {
    "palette": "green",
    "icons": "circle",
    "dock": "same",
    "bar": "split",
    "open": "auto",
    "text": "normal",
    "motion": "full",
}

# What each colour is for, in the order of the tables below:
# bg            behind everything (the bars, a window)
# sheet         the quick menu, the app grid, a page
# card          a row, a notification
# card_raised   a tile that is off, a field, a button; dialogs
# card_pressed  the same under a finger; a button on a card
# dock          the dock's pill
# text, dim, faint   text on any of these, the second line, the least of it
# outline       a hairline between two dark surfaces (never text)
# accent        what is on, a slider's fill, the button to press
# on_accent, on_accent_dim   text and icons on it
# plate         under an app's icon
# danger, on_danger   a button that destroys something, its text
# danger_text   a warning's text on a dark surface
ROLES = (
    "bg", "sheet", "card", "card_raised", "card_pressed", "dock", "text", "dim", "faint",
    "outline", "accent", "on_accent", "on_accent_dim", "plate", "danger", "on_danger",
    "danger_text",
)  # fmt: skip


def _roles(text):
    return dict(zip(ROLES, text.split(), strict=True))


# The other palettes are the green one turned to another hue at the same
# lightness, so every palette reads equally well (tests/test_look.py).
DARK = {
    "green": _roles(
        "#0d1b18 #0d1b18 #152722 #1a302a #294a41 #12251f "
        "#e6f1ec #a3bab1 #8fa69d #35544a #a9dcc6 #0c2720 "
        "#2b5247 #e4f1ea #b3261e #ffffff #ffb0a6"
    ),
    "blue": _roles(
        "#101823 #101823 #182432 #1e2c3e #2f445e #152131 "
        "#e7eff9 #a5b5cb #91a1b7 #3a4e68 #aed2ff #122236 "
        "#324b6a #e4eefb #b3261e #ffffff #ffb0a6"
    ),
    "amber": _roles(
        "#1d170c #1d170c #2a2113 #342917 #504025 #281f0f "
        "#f3ede3 #beb29e #aa9e8a #594a30 #e6ca9d #2b1f09 "
        "#594626 #f4ece0 #b3261e #ffffff #ffb0a6"
    ),
    "burgundy": _roles(
        "#231216 #231216 #311c21 #3c2228 #5c353e #30191e "
        "#fae9ec #caaab0 #b6969c #664048 #feb9c7 #34171e "
        "#673a44 #fce7eb #b3261e #ffffff #ffb0a6"
    ),
    "grey": _roles(
        "#171818 #171818 #222323 #2a2b2b #414342 #202120 "
        "#edeeee #b3b4b3 #9fa0a0 #4b4d4c #cccfce #202221 "
        "#484a49 #ededed #b3261e #ffffff #ffb0a6"
    ),
}
# The same roles in the light style.
LIGHT = {
    "green": _roles(
        "#eef4f1 #eef4f1 #ffffff #e0eae5 #c9dad2 #dce8e2 "
        "#14231e #435a51 #4f665d #b9cbc3 #1f6b55 #ffffff "
        "#d5ebe2 #ffffff #b3261e #ffffff #a3211a"
    ),
    "blue": _roles(
        "#eef3f9 #eef3f9 #ffffff #e0e8f2 #cad7e7 #dce6f1 "
        "#16202d #45556a #516176 #bac7d9 #315d95 #ffffff "
        "#d7e7fb #ffffff #b3261e #ffffff #a3211a"
    ),
    "amber": _roles(
        "#f5f2ec #f5f2ec #ffffff #ece6dd #ded4c5 #ebe4d9 "
        "#261e12 #5e523e #6a5e4a #cfc5b5 #775614 #ffffff "
        "#efe3d0 #ffffff #b3261e #ffffff #a3211a"
    ),
    "burgundy": _roles(
        "#f9f0f1 #f9f0f1 #ffffff #f2e3e6 #e7ced3 #f2dfe3 "
        "#2c191d #694a51 #75565d #d8bec3 #8e3e54 #ffffff "
        "#fbdce2 #ffffff #b3261e #ffffff #a3211a"
    ),
    "grey": _roles(
        "#f2f2f2 #f2f2f2 #ffffff #e7e7e7 #d4d5d5 #e4e5e4 "
        "#1f201f #535454 #5f6060 #c5c6c6 #5a5d5c #ffffff "
        "#e4e5e5 #ffffff #b3261e #ffffff #a3211a"
    ),
}


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "duo2", "look.conf")


def scheme_path():
    return os.path.join(os.path.dirname(config_path()), "scheme")


def is_light(path=None):
    """Whether the light style is in force: the one word duo-appearance
    leaves beside look.conf each time it applies Settings > Appearance >
    Style (Automatic too). No file: dark."""
    try:
        with open(path or scheme_path(), encoding="utf-8", errors="replace") as f:
            return f.read(64).strip() == "light"
    except OSError:
        return False


def now():
    """The look in force: the file's choices, and `light`."""
    return dict(load(), light=is_light())


def parse(text):
    """The choices of a look.conf; anything missing or unknown is the default."""
    prefs = dict(DEFAULT)
    for line in (text or "").splitlines():
        key, _sep, value = line.split("#", 1)[0].partition("=")
        key, value = key.strip(), value.strip().lower()
        if value in CHOICES.get(key, ()):
            prefs[key] = value
    return prefs


def load(path=None):
    try:
        with open(path or config_path(), encoding="utf-8", errors="replace") as f:
            return parse(f.read())
    except OSError:
        return dict(DEFAULT)


def text_of(prefs):
    return "# OpenDuo: Settings > Appearance (Settings and the shell read this file)\n" + "".join(
        "%s = %s\n" % (key, prefs[key]) for key in DEFAULT
    )


def save(changes, path=None):
    """Change some of the choices; the file is replaced whole (never half
    written). Returns what holds now."""
    path = path or config_path()
    prefs = load(path)
    for key, value in changes.items():
        if value not in CHOICES[key]:
            raise ValueError("%s = %r" % (key, value))
        prefs[key] = value
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text_of(prefs))
    os.replace(tmp, path)
    return prefs


def colours(palette, light=False):
    """Role -> "#rrggbb"."""
    table = LIGHT if light else DARK
    return table.get(palette) or table[DEFAULT["palette"]]


def rgb(colour):
    """The colour as three floats, for cairo."""
    return tuple(int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))


def css(palette, prefix="sd_", light=False):
    """The roles as GTK named colours: @sd_accent and so on."""
    return "".join(
        "@define-color %s%s %s;\n" % (prefix, role, value)
        for role, value in colours(palette, light).items()
    )


def wall_css(palette, light=False, prefix="sd_"):
    """What stands on the wallpaper itself (the home screen's words, the bar
    over it): `light` is the palette's own light ground; on a picture or on
    black it is light words with a dark edge in either style."""
    text = colours(palette, light)["text"]
    return "@define-color %swall_text %s;\n@define-color %swall_edge rgba(0, 0, 0, %s);\n" % (
        prefix,
        text,
        prefix,
        "0" if light else "0.7",
    )


def scaled(rules, text):
    """A stylesheet at the text size picked. Small text grows by all of it,
    what is large already by less: the clock at 60 px needs no help, and has
    no room."""
    scale = TEXT_SCALE.get(text, 1.0)
    if scale == 1.0:
        return rules

    def grow(match):
        px = float(match.group(1))
        share = min(1.0, 18.0 / px) if px else 1.0
        return "font-size: %gpx" % round(px * (1 + (scale - 1) * share), 1)

    return re.sub(r"font-size: ([0-9.]+)px", grow, rules)


def luminance(colour):
    """WCAG relative luminance."""
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb(colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two colours (1 to 21)."""
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


# -- the icons' shapes ------------------------------------------------------------

# How much of the plate's side the app's own icon takes. The icon must stay
# inside the plate: a circle has the least room in its corners. Without a
# plate the icon is alone, and larger.
ICON_SHARE = {"circle": 0.68, "square": 0.76, "squircle": 0.72, "rounded": 0.74, "none": 0.94}
ROUNDED = 0.24  # the rounded square's corner, of its side
SQUIRCLE_N = 4.0  # |x|^n + |y|^n = 1: 2 is a circle, a large n a square


def icon_size(shape, size):
    """The app's own icon on a plate of `size` px (whole, and centred on the
    pixel grid: the same parity as the plate)."""
    inner = int(round(size * ICON_SHARE.get(shape, ICON_SHARE["circle"])))
    return inner - 1 if (size - inner) % 2 else inner


def superellipse(size, n=SQUIRCLE_N, points=96):
    """The outline of a superellipse in a size x size square, as points: its
    curvature changes evenly, where a rounded square's jumps."""
    half = size / 2.0
    out = []
    for i in range(points):
        a = 2 * math.pi * i / points
        c, s = math.cos(a), math.sin(a)
        x = math.copysign(abs(c) ** (2 / n), c)
        y = math.copysign(abs(s) ** (2 / n), s)
        out.append((half + half * x, half + half * y))
    return out


def corner(shape, size):
    """The corner radius of the shapes that have one (None: a squircle, or
    no plate)."""
    return {"circle": size / 2.0, "square": 0.0, "rounded": size * ROUNDED}.get(shape)
