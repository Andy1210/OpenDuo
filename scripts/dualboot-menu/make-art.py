#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""make-art.py: the pictures of the dual-boot menu (menu.c), drawn once at
build time into art.h (ART[], the bytes, and what menu.c needs to know of
them).

    scripts/dualboot-menu/make-art.py [--fonts DIR] [--check] [--shots DIR]

The look (OpenDuo's own: GNOME's dark cards and accent blue): a dark
background with a soft blue glow from the top, the open Duo of the boot
splash with "OpenDuo" and "Choose a system" under it, three rounded cards
(an icon in a disc, a bold name, a muted line), the highlighted card lighter
with an accent border and disc and a thin bar that runs down with the
countdown, one status line and the keys' hint. Everything is drawn here at
twice the size with Pillow and halved with a Lanczos filter, for the left
panel's frame (1344 x 1892).

What menu.c gets, so it draws with little work while the caches are off:

  - runs (the cards): 32-bit words, a count n (bits 31-24) of one colour
    0xRRGGBB (bits 23-0); a word with count 0 opens a row that repeats the
    row before.
  - masks (the text, the discs, two icons): bytes, one colour menu.c
    names, mixed with a background (a colour or the frame's own pixels):
    0x00-0x3F skip n + 1 pixels, 0x40-0x7F n + 1 pixels of the colour,
    0x80-0xBF n + 1 pixels each with its alpha byte after it, 0xC0 (a row's
    first byte) the row before again.
  - greys (the open Duo, twice): bytes of indexes into a palette of 256
    colours along a grey line: below 0xF0 the index moves by (b >> 4) - 7
    and n = (b & 15) + 1 pixels have it; 0xF0 i n: index i, n + 1 pixels;
    0xF1 n: n + 1 pixels each an index and an alpha byte; 0xF2 n: skip
    n + 1; 0xF3 (a row's first byte) the row before again. A row starts at
    index 0.
  - the glow: its strength x 65536 on a grid (every 64 px across, every
    16 px down), which menu.c interpolates and dithers (4 x 4 Bayer, cells
    of 4 x 2 pixels) into 8-bit colour, and for each pair of rows the 64-px
    segments the logo covers (not drawn).
  - the countdown bar's track: its left and right ends and the middle's
    column as alphas.

Every row of every sprite ends at the sprite's width. ART starts with a
table (ART_* in art.h): a word "ODA1", the sprites' count, the palette's,
the knots', the holes' and the bar's offsets, then six words a sprite (x and
y, signed, then width, height, data offset, advance in 1/64 px).

The open Duo is OpenDuo's own splash drawing (rootfs/plymouth/make-theme.py,
the boot splash's logo, drawn at three times its size). The text is Cantarell
(GNOME's font), SIL Open Font License 1.1: OFL-Cantarell.txt beside this
file. The fonts are Debian's fonts-cantarell 0.303.1 (--fonts names their
folder); art.h records their sha256 and the Pillow, FreeType and raqm
versions; others may round pixels differently: art.h is the committed
result (text), and tests/test_dualboot_menu.py makes it again
(--check) only when they match.

This file is also the model of menu.c's drawing (Art, Frame, frame()): the
tests compare the emulated frames with it pixel for pixel. That part needs
no Pillow.
"""

import argparse
import array
import hashlib
import math
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
THEME = os.path.join(REPO, "rootfs", "plymouth", "make-theme.py")
ART_H = os.path.join(HERE, "art.h")
FONTS = os.environ.get("OPENDUO_CANTARELL", "/usr/share/fonts/opentype/cantarell")
FONT_FILES = {
    "light": ("Cantarell-Light.otf", "0a6f31b1536085af0d14f2bf5020f682a2fd5486cfb4c928e8186974eb948c31"),
    "regular": ("Cantarell-Regular.otf", "c4d47d7fbd61863265a39e4944331178337fb0d5d93b45a70233180b6b7df260"),
    "bold": ("Cantarell-Bold.otf", "027924588c05e5fb38717dee6e50562bcc2a89c21e713bb2434a7f454d0c4fa4"),
}  # fmt: skip
VERSIONS = "Pillow 10.2.0, FreeType 2.13.2, raqm 0.10.1"

# The frame and the drawing's scale.
W, H = 1344, 1892
S = 2

# Colours (GNOME's accent blue, dark cards).
BG = (10, 12, 17)
INK = (230, 233, 238)
MUTED = (140, 147, 158)
DIM = (96, 102, 112)
ACCENT = (53, 132, 228)
CARD = (30, 33, 39)
CARD_SEL = (36, 46, 62)
CARD_EDGE = (48, 52, 60)
DISC = (50, 55, 64)
TRACK = (52, 60, 76)
GLOW = (40, 92, 170)

# The glow: an ellipse about a point above the top edge, of strength
# 0.55 (1 - 0.70994 rho)^2 (rho the ellipse's radius: the design's Pillow
# radial gradient), faded out from FADE_FROM so it ends at GLOW_ROWS, above
# the first card.
GLOW_CX, GLOW_CY, GLOW_RX, GLOW_RY = 672.0, -76.5, 1100.0, 900.0
GLOW_STRENGTH, GLOW_SLOPE = 0.55, 181.02 / 255.0
FADE_FROM = 800.0
GLOW_ROWS = 920
KNOT_X, KNOT_Y = 64, 16
KNOTS = W // KNOT_X + 1  # 22 across: x = 0, 64, .. 1344
KNOT_ROWS = GLOW_ROWS // KNOT_Y + 2
SEGMENTS = W // KNOT_X  # 21, of 16 cells 4 px wide and 2 high
BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
LANE = 21  # bits a colour channel takes in the glow's sums

# The layout (the design's numbers).
LOGO_X, LOGO_Y, LOGO_W = (W - 760) / 2, 70, 760
TITLE_Y, SUBTITLE_Y = 700, 800
CARD_X0, CARD_X1, CARD_TOP, CARD_H, CARD_STEP, CARD_R = 96, W - 96, 930, 200, 236, 46
DISC_CX, DISC_CY, DISC_R = 96 + 116, 100, 66
NAME_X, NAME_Y, SUB_Y = 96 + 230, 78, 138
BAR_X0, BAR_X1, BAR_Y, BAR_R = 96 + 230, W - 150, 172, 5
BAR_LEN = BAR_X1 - BAR_X0  # 868: the accent's widths 0..BAR_LEN
STATUS_Y, HINT_Y = 1680, 1790
MARGIN = 4  # the Lanczos filter reaches 3 px beyond an edge
CLEAR, SOLID = 4, 251  # alphas at most CLEAR are 0, at least SOLID 255 (the filter's ringing)

ENTRIES = ("OpenDuo", "Android", "Android recovery")
SUBTITLES = ("Linux", "Normal start", "Factory reset, sideload")
DEFAULT_NOTE = ", the default"
STATUS_IN = tuple("Starting %s in " % e for e in ENTRIES[:2])
STATUS_S = " s"
STATUS_PRESS = "Press Power to start"
STATUS_START = tuple("Starting %s…" % e for e in ENTRIES)
HINT = "Volume keys: choose     Power: start"

# The sprites, in ART's order: (name, kind); a card's are placed from its
# top, the status line's from the pen on the baseline, the rest in the frame.
RUNS, MASK, GREY = "runs", "mask", "grey"
SPRITES = (
    [("logo", GREY), ("title", MASK), ("subtitle", MASK), ("hint", MASK)]
    + [("card", RUNS), ("card_sel", RUNS), ("disc", MASK)]
    + [("icon_duo", GREY), ("icon_apps", MASK), ("icon_rec", MASK)]
    + [("name%d" % e, MASK) for e in range(3)]
    + [("sub0", MASK), ("sub0_def", MASK), ("sub1", MASK), ("sub1_def", MASK), ("sub2", MASK)]
    + [("st_in0", MASK), ("st_in1", MASK), ("st_s", MASK), ("st_press", MASK)]
    + [("st_go%d" % e, MASK) for e in range(3)]
    + [("st_d%d" % d, MASK) for d in range(10)]
)
INDEX = {name: i for i, (name, _kind) in enumerate(SPRITES)}
STATUS_TEXT = dict(
    [("st_in%d" % e, STATUS_IN[e]) for e in range(2)]
    + [("st_s", STATUS_S), ("st_press", STATUS_PRESS)]
    + [("st_go%d" % e, STATUS_START[e]) for e in range(3)]
    + [("st_d%d" % d, str(d)) for d in range(10)]
)

HEAD_WORDS = 8
SPRITE_WORDS = 6


# --- drawing (Pillow) -----------------------------------------------------------


def pil():
    from PIL import Image, ImageDraw, ImageFont

    return Image, ImageDraw, ImageFont


def versions():
    from PIL import Image, features

    return "Pillow %s, FreeType %s, raqm %s" % (
        Image.__version__,
        features.version("freetype2"),
        features.version("raqm"),
    )


def font_shas(folder):
    out = {}
    for key, (name, _sha) in FONT_FILES.items():
        with open(os.path.join(folder, name), "rb") as f:
            out[key] = hashlib.sha256(f.read()).hexdigest()
    return out


def can_make(folder=FONTS):
    """Why this machine would draw other pixels than art.h's (None: it would not)."""
    try:
        v = versions()
    except ImportError:
        return "no Pillow"
    if v != VERSIONS:
        return "%s, art.h was drawn with %s" % (v, VERSIONS)
    try:
        shas = font_shas(folder)
    except OSError:
        return "no Cantarell in %s" % folder
    for key, (name, sha) in FONT_FILES.items():
        if shas[key] != sha:
            return "%s is not fonts-cantarell 0.303.1's" % name
    if not os.path.exists(THEME):
        return "no %s" % THEME
    return None


class Fonts:
    def __init__(self, folder):
        _, _, ImageFont = pil()
        self.folder = folder
        self.ImageFont = ImageFont
        self.cache = {}

    def get(self, key, px):
        if (key, px) not in self.cache:
            path = os.path.join(self.folder, FONT_FILES[key][0])
            self.cache[key, px] = self.ImageFont.truetype(path, int(px * S))
        return self.cache[key, px]


def logo_picture():
    """The splash's open Duo at three times its size (RGBA), drawn by
    rootfs/plymouth/make-theme.py."""
    Image, _, _ = pil()
    with open(THEME) as f:
        src = f.read()
    ns = {"__name__": "theme"}
    exec(compile(src, THEME, "exec"), ns)
    ns["WIDTH"], ns["HEIGHT"], ns["PHONE_PX"] = 340 * 3, 250 * 3, 210.0 * 3
    with tempfile.TemporaryDirectory() as t:
        path = os.path.join(t, "logo.png")
        ns["logo"](path)
        im = Image.open(path)
        im.load()
        return im.convert("RGBA")


class Canvas:
    """A box of the frame (x0, y0, x1, y1), drawn at S times the size:
    mode "L" (an alpha mask), "RGB" (over a colour) or "RGBA" (transparent)."""

    def __init__(self, box, mode, bg=None):
        Image, ImageDraw, _ = pil()
        self.box, self.mode = box, mode
        x0, y0, x1, y1 = box
        size = ((x1 - x0) * S, (y1 - y0) * S)
        fill = {"L": 0, "RGB": bg, "RGBA": (0, 0, 0, 0)}[mode]
        self.im = Image.new(mode, size, fill)
        self.draw = ImageDraw.Draw(self.im)

    def xy(self, x, y):
        return (x - self.box[0]) * S, (y - self.box[1]) * S

    def rect(self, box):
        a, b = self.xy(box[0], box[1]), self.xy(box[2], box[3])
        return [a[0], a[1], b[0], b[1]]

    def rrect(self, box, r, fill=None, outline=None, width=0):
        self.draw.rounded_rectangle(
            self.rect(box), radius=r * S, fill=fill, outline=outline, width=int(width * S)
        )

    def ellipse(self, box, fill):
        self.draw.ellipse(self.rect(box), fill=fill)

    def polygon(self, pts, fill):
        self.draw.polygon([self.xy(x, y) for x, y in pts], fill=fill)

    def arc(self, box, start, end, fill, width):
        self.draw.arc(self.rect(box), start, end, fill=fill, width=int(width * S))

    def text(self, xy, s, font, fill, anchor):
        self.draw.text(self.xy(*xy), s, font=font, fill=fill, anchor=anchor)

    def paste(self, pic, x, y, w):
        """pic w frame pixels wide at (x, y), as the design's paste()."""
        Image, _, _ = pil()
        h = pic.height * w / pic.width
        p = pic.resize((int(w * S), int(h * S)), Image.LANCZOS)
        self.im.alpha_composite(p, (int(x * S) - self.box[0] * S, int(y * S) - self.box[1] * S))

    def pixels(self):
        """The box at frame size: alphas ("L"), (r, g, b) or (r, g, b, a)."""
        Image, _, _ = pil()
        x0, y0, x1, y1 = self.box
        size = (x1 - x0, y1 - y0)
        if self.mode != "RGBA":
            return list(self.im.resize(size, Image.LANCZOS).getdata())
        out = []
        for r, g, b, a in self.im.convert("RGBa").resize(size, Image.LANCZOS).getdata():
            if a:
                r, g, b = ((min(c, a) * 255 + a // 2) // a for c in (r, g, b))
            out.append((r, g, b, a))
        return out


def text_box(font, xy, s, anchor):
    """The frame-pixel box (MARGIN around the ink) of s drawn at xy."""
    x, y = xy
    b = font.getbbox(s, anchor=anchor)
    return (
        math.floor(x + b[0] / S) - MARGIN,
        math.floor(y + b[1] / S) - MARGIN,
        math.ceil(x + b[2] / S) + MARGIN,
        math.ceil(y + b[3] / S) + MARGIN,
    )


def text_mask(font, xy, s, anchor):
    box = text_box(font, xy, s, anchor)
    c = Canvas(box, "L")
    c.text(xy, s, font, 255, anchor)
    return box, c.pixels()


def icon_apps(c, cx, cy, s, col):
    """A phone with a grid of apps (the design's)."""
    c.rrect(
        (cx - s * 0.32, cy - s * 0.5, cx + s * 0.32, cy + s * 0.5),
        s * 0.09,
        outline=col,
        width=s * 0.055,
    )
    for i in range(3):
        for j in range(3):
            x, y, r = cx + (i - 1) * s * 0.17, cy - s * 0.1 + (j - 1) * s * 0.2, s * 0.045
            c.ellipse((x - r, y - r, x + r, y + r), col)


def icon_recovery(c, cx, cy, size, col):
    """A circular arrow around a dot (the design's)."""
    r, w = size * 0.36, size * 0.07
    c.arc((cx - r, cy - r, cx + r, cy + r), 40, 340, col, w)
    a = math.radians(40)
    ex, ey, t = cx + r * math.cos(a), cy + r * math.sin(a), size * 0.16
    c.polygon(
        [(ex + t * 0.9, ey - t * 0.2), (ex - t * 0.6, ey - t * 0.9), (ex - t * 0.1, ey + t * 0.8)],
        col,
    )
    c.ellipse((cx - w, cy - w, cx + w, cy + w), col)


# --- the encoders ----------------------------------------------------------------


def trim(alive, w, h):
    """The smallest (x0, y0, x1, y1) holding every pixel alive(i) is true of."""
    xs, ys = [], []
    for i in range(w * h):
        if alive(i):
            xs.append(i % w)
            ys.append(i // w)
    if not xs:
        return 0, 0, 1, 1
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


def crop(px, w, b):
    return [px[y * w + x] for y in range(b[1], b[3]) for x in range(b[0], b[2])]


def enc_runs(px, w, h):
    """Opaque (r, g, b) pixels as runs."""
    out, prev = [], None
    for y in range(h):
        row = px[y * w : (y + 1) * w]
        if row == prev:
            out.append(0)
            continue
        prev = row
        x = 0
        while x < w:
            n = 1
            while x + n < w and n < 255 and row[x + n] == row[x]:
                n += 1
            r, g, b = row[x]
            out.append(n << 24 | r << 16 | g << 8 | b)
            x += n
    return struct.pack("<%dI" % len(out), *out)


def enc_mask(al, w, h):
    """Alphas as a mask."""
    out, prev = bytearray(), None
    for y in range(h):
        row = al[y * w : (y + 1) * w]
        if row == prev:
            out.append(0xC0)
            continue
        prev = row
        x = 0
        while x < w:
            a = row[x]
            n = 1
            if a == 0 or a == 255:
                while x + n < w and n < 64 and row[x + n] == a:
                    n += 1
                out.append((0x40 if a else 0x00) | n - 1)
            else:
                while x + n < w and n < 64 and 0 < row[x + n] < 255:
                    n += 1
                out.append(0x80 | n - 1)
                out += bytes(row[x : x + n])
            x += n
    return bytes(out)


class Palette:
    """256 colours on a grey line: offset + i (each channel clamped)."""

    def __init__(self, pixels):
        n, sums = 0, [0, 0, 0]
        for r, g, b, a in pixels:
            if a:
                m = (r + g + b) / 3
                for k, c in enumerate((r, g, b)):
                    sums[k] += c - m
                n += 1
        self.off = [round(s / max(n, 1)) for s in sums]
        self.colours = [tuple(max(0, min(255, i + o)) for o in self.off) for i in range(256)]
        self.worst = 0

    def index(self, r, g, b, a=255):
        o = self.off
        i = max(0, min(255, round(((r - o[0]) + (g - o[1]) + (b - o[2])) / 3)))
        c = self.colours[i]
        self.worst = max(self.worst, max(abs(c[0] - r), abs(c[1] - g), abs(c[2] - b)) * a / 255)
        return i


def enc_grey(px, w, h, pal):
    """(r, g, b, a) pixels as greys."""
    out, prev = bytearray(), None
    for y in range(h):
        row = [
            (pal.index(r, g, b, a), a) if a else (0, 0) for r, g, b, a in px[y * w : (y + 1) * w]
        ]
        if row == prev:
            out.append(0xF3)
            continue
        prev = row
        x, cur = 0, 0
        while x < w:
            i, a = row[x]
            n = 1
            if a == 0:
                while x + n < w and n < 256 and row[x + n][1] == 0:
                    n += 1
                out += bytes((0xF2, n - 1))
            elif a < 255:
                while x + n < w and n < 256 and 0 < row[x + n][1] < 255:
                    n += 1
                out += bytes((0xF1, n - 1))
                for k in range(x, x + n):
                    out += bytes(row[k])
            else:
                while x + n < w and n < 256 and row[x + n] == row[x]:
                    n += 1
                d = i - cur
                if -7 <= d <= 7 and n <= 16:
                    out.append((d + 7) << 4 | n - 1)
                elif -7 <= d <= 7 and n <= 32:
                    out += bytes(((d + 7) << 4 | 15, 7 << 4 | n - 17))
                else:
                    out += bytes((0xF0, i, n - 1))
                cur = i
            x += n
    return bytes(out)


# --- the glow --------------------------------------------------------------------


def glow_strength(x, y):
    u = (x - GLOW_CX) / GLOW_RX
    v = (y - GLOW_CY) / GLOW_RY
    a = GLOW_STRENGTH * max(0.0, 1.0 - GLOW_SLOPE * math.sqrt(u * u + v * v)) ** 2
    if y > FADE_FROM:
        t = min(1.0, (y - FADE_FROM) / (GLOW_ROWS - FADE_FROM))
        a *= 1.0 - t * t * (3.0 - 2.0 * t)
    return a


def glow_knots():
    return [
        [round(glow_strength(KNOT_X * j, KNOT_Y * r) * 65536) for j in range(KNOTS)]
        for r in range(KNOT_ROWS)
    ]


def glow_holes(px, box):
    """For each pair of rows: the longest run (first, end) of 64-px segments
    the opaque pixels of px (over box) cover, (0, 0) for none."""
    x0, y0, x1, y1 = box
    w = x1 - x0

    def opaque(x, y):
        return x0 <= x < x1 and y0 <= y < y1 and px[(y - y0) * w + x - x0][3] == 255

    out = []
    for cr in range(GLOW_ROWS // 2):
        best, run = (0, 0), None
        for k in range(SEGMENTS):
            full = all(
                opaque(x, y)
                for y in (2 * cr, 2 * cr + 1)
                for x in range(KNOT_X * k, KNOT_X * (k + 1))
            )
            if full:
                run = (run[0], k + 1) if run else (k, k + 1)
                if run[1] - run[0] > best[1] - best[0]:
                    best = run
            else:
                run = None
        out.append(best)
    return out


# --- making the art --------------------------------------------------------------


def rgb(c):
    return c[0] << 16 | c[1] << 8 | c[2]


def solid(a):
    return 0 if a <= CLEAR else 255 if a >= SOLID else a


class Made:
    """The sprites (name -> [x, y, w, h, kind, pixels, adv]) and the tables."""

    def __init__(self):
        self.sprites = {}


def card_y(e):
    return CARD_TOP + e * CARD_STEP


def make(fonts_dir=FONTS):
    fonts = Fonts(fonts_dir)
    m = Made()
    logo = logo_picture()

    def add(name, box, data_px, kind, origin=(0, 0), adv=0):
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        if kind == MASK:
            data_px = [solid(a) for a in data_px]
        elif kind == GREY:
            data_px = [(r, g, b, solid(a)) for r, g, b, a in data_px]
        if kind == RUNS:
            b = (0, 0, w, h)
        elif kind == MASK:
            b = trim(lambda i: data_px[i] != 0, w, h)
        else:
            b = trim(lambda i: data_px[i][3] != 0, w, h)
        px = crop(data_px, w, b)
        m.sprites[name] = [
            x0 + b[0] - origin[0],
            y0 + b[1] - origin[1],
            b[2] - b[0],
            b[3] - b[1],
            kind,
            px,
            adv,
        ]

    # The top: the open Duo, "OpenDuo", "Choose a system"; the hint.
    lh = logo.height * LOGO_W / logo.width
    box = (
        int(LOGO_X) - MARGIN,
        LOGO_Y - MARGIN,
        math.ceil(LOGO_X + LOGO_W) + MARGIN,
        math.ceil(LOGO_Y + lh) + MARGIN,
    )
    c = Canvas(box, "RGBA")
    c.paste(logo, LOGO_X, LOGO_Y, LOGO_W)
    px = c.pixels()
    m.holes = glow_holes(px, box)
    add("logo", box, px, GREY)
    for name, s, font, y in (
        ("title", "OpenDuo", fonts.get("light", 124), TITLE_Y),
        ("subtitle", "Choose a system", fonts.get("regular", 44), SUBTITLE_Y),
        ("hint", HINT, fonts.get("regular", 38), HINT_Y),
    ):
        box, px = text_mask(font, (W / 2, y), s, "mm")
        add(name, box, px, MASK)

    # The cards (at the first's place): the shape over the background.
    y = card_y(0)
    box = (CARD_X0 - MARGIN, y - MARGIN, CARD_X1 + 1 + MARGIN, y + CARD_H + 1 + MARGIN)
    for name, fill, edge, width in (
        ("card", CARD, CARD_EDGE, 2),
        ("card_sel", CARD_SEL, ACCENT, 5),
    ):
        c = Canvas(box, "RGB", BG)
        c.rrect((CARD_X0, y, CARD_X1, y + CARD_H), CARD_R, fill=fill, outline=edge, width=width)
        add(name, box, c.pixels(), RUNS, (0, y))
    cx, cy = DISC_CX, y + DISC_CY
    box = (
        cx - DISC_R - MARGIN,
        cy - DISC_R - MARGIN,
        cx + DISC_R + 1 + MARGIN,
        cy + DISC_R + 1 + MARGIN,
    )
    c = Canvas(box, "L")
    c.ellipse((cx - DISC_R, cy - DISC_R, cx + DISC_R, cy + DISC_R), 255)
    add("disc", box, c.pixels(), MASK, (0, y))
    c = Canvas(box, "RGBA")
    c.paste(logo, cx - 58, cy - 43, 116)
    add("icon_duo", box, c.pixels(), GREY, (0, y))
    c = Canvas(box, "L")
    icon_apps(c, cx, cy, 80, 255)
    add("icon_apps", box, c.pixels(), MASK, (0, y))
    c = Canvas(box, "L")
    icon_recovery(c, cx, cy, 84, 255)
    add("icon_rec", box, c.pixels(), MASK, (0, y))
    for e in range(3):
        box, px = text_mask(fonts.get("bold", 62), (NAME_X, y + NAME_Y), ENTRIES[e], "lm")
        add("name%d" % e, box, px, MASK, (0, y))
        for suffix, s in (("", SUBTITLES[e]), ("_def", SUBTITLES[e] + DEFAULT_NOTE)):
            if e == 2 and suffix:
                continue
            box, px = text_mask(fonts.get("regular", 40), (NAME_X, y + SUB_Y), s, "lm")
            add("sub%d%s" % (e, suffix), box, px, MASK, (0, y))

    # The bar's track: a pill (the design's rounded rectangle) as alphas.
    box = (
        BAR_X0 - MARGIN,
        y + BAR_Y - MARGIN,
        BAR_X1 + 1 + MARGIN,
        y + BAR_Y + 2 * BAR_R + 1 + MARGIN,
    )
    c = Canvas(box, "L")
    c.rrect((BAR_X0, y + BAR_Y, BAR_X1, y + BAR_Y + 2 * BAR_R), BAR_R, fill=255)
    al = c.pixels()
    cols, rows = box[2] - box[0], box[3] - box[1]
    col = [[al[r * cols + k] for r in range(rows)] for k in range(cols)]
    mid = col[cols // 2]
    left = 0
    while col[left] != mid:
        left += 1
    right = 0
    while col[cols - 1 - right] != mid:
        right += 1
    m.bar = dict(
        x0=box[0],
        y0=box[1] - y,
        cols=cols,
        rows=rows,
        left=col[:left],
        mid=mid,
        right=col[cols - right :],
    )

    # The status line's pieces, from the pen on the baseline.
    font = fonts.get("regular", 46)
    mm, ls = font.getbbox("Starting", anchor="mm"), font.getbbox("Starting", anchor="ls")
    m.status_base = round(STATUS_Y + (mm[1] - ls[1]) / S)
    for name, s in STATUS_TEXT.items():
        box, px = text_mask(font, (0, 0), s, "ls")
        add(name, box, px, MASK, adv=round(font.getlength(s) * 64 / S))

    # The greys: one palette for both.
    m.palette = Palette(m.sprites["logo"][5] + m.sprites["icon_duo"][5])
    m.knots = glow_knots()
    return m


def status_pieces(kind, arg=0):
    """The status line's sprite names: ("in", (entry, secs)), ("press",) or ("go", entry)."""
    if kind == "in":
        e, secs = arg
        return ["st_in%d" % e] + ["st_d%s" % d for d in str(secs)] + ["st_s"]
    if kind == "press":
        return ["st_press"]
    return ["st_go%d" % arg]


def status_strings():
    out = [status_pieces("in", (e, s)) for e in range(2) for s in range(1, 61)]
    return out + [status_pieces("press")] + [status_pieces("go", e) for e in range(3)]


def pack(m):
    """ART's bytes."""
    data = bytearray()
    table = []
    pal = m.palette
    for name, kind in SPRITES:
        x, y, w, h, k, px, adv = m.sprites[name]
        assert k == kind
        if kind == RUNS:
            blob = enc_runs(px, w, h)
        elif kind == MASK:
            blob = enc_mask(px, w, h)
        else:
            blob = enc_grey(px, w, h, pal)
        table.append((x, y, w, h, len(data), adv))
        data += blob
        data += bytes(-len(data) % 4)
    head = HEAD_WORDS * 4 + SPRITE_WORDS * 4 * len(SPRITES)
    off_pal = head + len(data)
    data += struct.pack("<256I", *(rgb(c) for c in pal.colours))
    off_knots = head + len(data)
    for row in m.knots:
        data += struct.pack("<%dH" % KNOTS, *row)
    data += bytes(-len(data) % 4)
    off_holes = head + len(data)
    for a, b in m.holes:
        data += bytes((a, b))
    off_bar = head + len(data)
    b = m.bar
    for column in b["left"] + [b["mid"]] + b["right"]:
        data += bytes(column)
    data += bytes(-len(data) % 4)
    out = struct.pack("<4s7I", b"ODA1", len(SPRITES), off_pal, off_knots, off_holes, off_bar, 0, 0)
    for x, y, w, h, off, adv in table:
        out += struct.pack("<iiIIII", x, y, w, h, head + off, adv)
    return out + data


def header(m, blob, shas, version):
    """art.h's text."""
    b = m.bar
    a = Art(blob)
    box = status_box(a, m.status_base)
    lines = [
        "/* SPDX-License-Identifier: GPL-3.0-or-later AND OFL-1.1 */",
        "/*",
        " * art.h: the dual-boot menu's pictures (menu.c): ART, and what menu.c",
        " * needs to know of it. Written by make-art.py; do not edit. ART: %d" % len(blob),
        " * bytes, sha256 %s." % hashlib.sha256(blob).hexdigest(),
        " * Drawn with %s, Cantarell (SIL OFL 1.1," % version,
        " * OFL-Cantarell.txt):",
    ]
    for key in ("light", "regular", "bold"):
        lines.append(" *   %s %s" % (FONT_FILES[key][0], shas[key]))
    lines += [
        " * The open Duo: rootfs/plymouth/make-theme.py (the boot splash's logo).",
        " */",
        "",
        "#define ART_BYTES %d" % len(blob),
        "#define ART_PALETTE %d" % a.off_pal,
        "#define ART_KNOTS %d" % a.off_knots,
        "#define ART_HOLES %d" % a.off_holes,
        "#define ART_BAR %d" % a.off_bar,
        "#define ART_SPRITE(i) (%d + %d * (i))" % (HEAD_WORDS * 4, SPRITE_WORDS * 4),
        "",
    ]
    for i, (name, kind) in enumerate(SPRITES):
        lines.append("#define SP_%s %d /* %s */" % (name.upper(), i, kind))
    lines += [
        "",
        "#define DESIGN_W %d" % W,
        "#define DESIGN_H %d" % H,
        "#define GLOW_ROWS %d" % GLOW_ROWS,
        "#define KNOTS %d" % KNOTS,
        "#define KNOT_X %d" % KNOT_X,
        "#define KNOT_Y %d" % KNOT_Y,
        "#define SEGMENTS %d" % SEGMENTS,
        "#define LANE %d" % LANE,
        "#define CARD_X0 %d" % (CARD_X0 - MARGIN),
        "#define CARD_X1 %d" % (CARD_X1 + 1 + MARGIN),
        "#define CARD_TOP %d" % CARD_TOP,
        "#define CARD_STEP %d" % CARD_STEP,
        "#define CARD_BOX_TOP %d /* from a card's top */" % -MARGIN,
        "#define CARD_BOX_END %d" % (CARD_H + 1 + MARGIN),
        "#define BAR_X0 %d" % b["x0"],
        "#define BAR_Y0 %d /* from a card's top */" % b["y0"],
        "#define BAR_COLS %d" % b["cols"],
        "#define BAR_ROWS %d" % b["rows"],
        "#define BAR_LEFT %d /* the left end's columns; the middle's; the right end's */"
        % len(b["left"]),
        "#define BAR_RIGHT %d" % len(b["right"]),
        "#define BAR_LEN %d /* the accent's widths: 0 .. BAR_LEN */" % BAR_LEN,
        "#define STATUS_BASE %d" % m.status_base,
        "#define STATUS_X0 %d" % box[0],
        "#define STATUS_Y0 %d" % box[1],
        "#define STATUS_X1 %d" % box[2],
        "#define STATUS_Y1 %d" % box[3],
        "",
    ]
    for name, c in (
        ("BG", BG),
        ("INK", INK),
        ("MUTED", MUTED),
        ("DIM", DIM),
        ("ACCENT", ACCENT),
        ("CARD", CARD),
        ("CARD_SEL", CARD_SEL),
        ("DISC", DISC),
        ("TRACK", TRACK),
        ("GLOW", GLOW),
    ):
        lines.append("#define C_%s 0x%06X" % (name, rgb(c)))
    lines += [
        "",
        "/* make-art.py's codes; menu.c reads the table and the palette as words. */",
        "// clang-format off",
        "static const unsigned char ART[ART_BYTES]",
        '    __attribute__((section(".text"), aligned(4))) = {',
    ]
    row = ""
    for v in blob:
        if len(row) + len(str(v)) + 1 > 99:
            lines.append(row)
            row = ""
        row += "%d," % v
    lines += [row, "};", "// clang-format on"]
    return "\n".join(lines) + "\n"


def art_bytes(text):
    """ART's bytes from art.h's text."""
    body = text[text.index("ART[ART_BYTES]") :]
    body = body[body.index("{") + 1 : body.index("}")]
    return bytes(int(v) for v in body.replace("\n", "").split(",") if v)


def status_box(a, base):
    """The box (x0, y0, x1, y1) every status line fits in."""
    x0 = y0 = 1 << 30
    x1 = y1 = -(1 << 30)
    for names in status_strings():
        for name, pen in status_layout(a, names):
            s = a.sprite(name)
            x0, x1 = min(x0, pen + s.x), max(x1, pen + s.x + s.w)
            y0, y1 = min(y0, base + s.y), max(y1, base + s.y + s.h)
    return x0 - 1, y0 - 1, x1 + 1, y1 + 1


def status_layout(a, names):
    """[(name, pen x)] of a status line centred on the frame."""
    total = sum(a.sprite(n).adv for n in names)
    pen = W * 32 - total // 2  # 1/64 px
    out = []
    for n in names:
        out.append((n, (pen + 32) >> 6))
        pen += a.sprite(n).adv
    return out


# --- the model of menu.c (no Pillow) --------------------------------------------------


class Sprite:
    def __init__(self, x, y, w, h, off, adv):
        self.x, self.y, self.w, self.h, self.off, self.adv = x, y, w, h, off, adv


class Art:
    def __init__(self, blob):
        self.blob = blob
        magic, n, self.off_pal, self.off_knots, self.off_holes, self.off_bar, _, _ = (
            struct.unpack_from("<4s7I", blob, 0)
        )
        assert magic == b"ODA1" and n == len(SPRITES)
        self.sprites = [
            Sprite(*struct.unpack_from("<iiIIII", blob, HEAD_WORDS * 4 + SPRITE_WORDS * 4 * i))
            for i in range(n)
        ]
        self.pal = struct.unpack_from("<256I", blob, self.off_pal)
        self.knots = [
            struct.unpack_from("<%dH" % KNOTS, blob, self.off_knots + 2 * KNOTS * r)
            for r in range(KNOT_ROWS)
        ]
        self.holes = [
            tuple(blob[self.off_holes + 2 * i : self.off_holes + 2 * i + 2])
            for i in range(GLOW_ROWS // 2)
        ]

    def sprite(self, name):
        return self.sprites[INDEX[name]]


def load():
    with open(ART_H) as f:
        return Art(art_bytes(f.read()))


def defines(path=ART_H):
    out = {}
    with open(path) as f:
        for line in f:
            p = line.split()
            if len(p) >= 3 and p[0] == "#define" and "(" not in p[1]:
                out[p[1]] = int(p[2], 0)
    return out


def div255(v):
    v += 128
    return (v + (v >> 8)) >> 8


def mix(bg, fg, a):
    """fg over bg with alpha a (0..255), per byte of 0x00RRGGBB."""
    out = 0
    for sh in (0, 8, 16):
        out |= div255((fg >> sh & 0xFF) * a + (bg >> sh & 0xFF) * (255 - a)) << sh
    return out


class Frame:
    """The frame as menu.c draws it on the phone (XRGB8888, the design's
    size): 0x00RRGGBB a pixel."""

    def __init__(self, art, d=None):
        self.a = art
        self.d = d or defines()
        self.px = array.array("I", bytes(4 * W * H))

    def span(self, x, y, n, c):
        if 0 <= y < H:
            x0, x1 = max(0, x), min(W, x + n)
            if x0 < x1:
                self.px[y * W + x0 : y * W + x1] = array.array("I", [c]) * (x1 - x0)

    def blend(self, x, y, fg, a, bg):
        if 0 <= y < H and 0 <= x < W:
            i = y * W + x
            self.px[i] = mix(self.px[i] if bg is None else bg, fg, a)

    def fill(self, x0, y0, x1, y1, c):
        for y in range(y0, y1):
            self.span(x0, y, x1 - x0, c)

    def runs(self, name, oy):
        s, b = self.a.sprite(name), self.a.blob
        p = prev = s.off
        for r in range(s.h):
            if struct.unpack_from("<I", b, p)[0] == 0:
                q, p = prev, p + 4
            else:
                q = prev = p
            x = 0
            while x < s.w:
                wd = struct.unpack_from("<I", b, q)[0]
                q += 4
                self.span(s.x + x, s.y + oy + r, wd >> 24, wd & 0xFFFFFF)
                x += wd >> 24
            p = max(p, q)

    def mask(self, name, ox, oy, ink, bg):
        s, b = self.a.sprite(name), self.a.blob
        p = prev = s.off
        for r in range(s.h):
            y = s.y + oy + r
            if b[p] == 0xC0:
                q, p = prev, p + 1
            else:
                q = prev = p
            x = s.x + ox
            end = x + s.w
            while x < end:
                op = b[q]
                n = (op & 63) + 1
                q += 1
                if op < 0x40:
                    pass
                elif op < 0x80:
                    self.span(x, y, n, ink)
                else:
                    for i in range(n):
                        self.blend(x + i, y, ink, b[q + i], bg)
                    q += n
                x += n
            p = max(p, q)

    def grey(self, name, oy, bg):
        s, b, pal = self.a.sprite(name), self.a.blob, self.a.pal
        p = prev = s.off
        for r in range(s.h):
            y = s.y + oy + r
            if b[p] == 0xF3:
                q, p = prev, p + 1
            else:
                q = prev = p
            x, end, cur = s.x, s.x + s.w, 0
            while x < end:
                op = b[q]
                if op < 0xF0:
                    cur = (cur + (op >> 4) - 7) & 0xFF
                    n = (op & 15) + 1
                    self.span(x, y, n, pal[cur])
                    q += 1
                elif op == 0xF0:
                    cur, n = b[q + 1], b[q + 2] + 1
                    self.span(x, y, n, pal[cur])
                    q += 3
                elif op == 0xF1:
                    n = b[q + 1] + 1
                    for i in range(n):
                        self.blend(x + i, y, pal[b[q + 2 + 2 * i]], b[q + 3 + 2 * i], bg)
                    q += 2 + 2 * n
                else:
                    n = b[q + 1] + 1
                    q += 2
                x += n
            p = max(p, q)

    def glow(self):
        a, d = self.a, self.d
        base = [d["C_BG"] >> 8 * n & 0xFF for n in range(3)]
        delta = [(d["C_GLOW"] >> 8 * n & 0xFF) - base[n] for n in range(3)]
        ones = 1 | 1 << LANE | 1 << 2 * LANE
        for cr in range(GLOW_ROWS // 2):
            yc = 2 * cr + 1
            r, fy = yc >> 4, yc & 15
            k0, k1 = a.knots[r], a.knots[r + 1]
            kn = [(k0[j] * (16 - fy) + k1[j] * fy) >> 4 for j in range(KNOTS)]
            tp = [(BAYER[cr & 3][q] * 256 + 128) * ones for q in range(4)]
            s0, s1 = a.holes[cr]
            row = self.px[2 * cr * W : (2 * cr + 1) * W]
            for k in range(SEGMENTS):
                if s0 <= k < s1:
                    continue
                a0, a1 = kn[k], kn[k + 1]
                acc = step = 0
                for n in range(3):
                    v0 = (base[n] << 12) + ((a0 * delta[n]) >> 4)
                    v1 = (base[n] << 12) + ((a1 * delta[n]) >> 4)
                    dn = (v1 - v0) >> 4
                    acc += (v0 + (dn >> 1)) << LANE * n
                    step += dn << LANE * n
                for i in range(16):
                    t = acc + tp[i & 3]
                    c = (
                        (t >> 12 & 0xFF)
                        | (t >> 12 + LANE - 8 & 0xFF00)
                        | (t >> 12 + 2 * LANE - 16 & 0xFF0000)
                    )
                    row[KNOT_X * k + 4 * i : KNOT_X * k + 4 * i + 4] = array.array(
                        "I", [c, c, c, c]
                    )
                    acc += step
            self.px[2 * cr * W : (2 * cr + 1) * W] = row
            self.px[(2 * cr + 1) * W : (2 * cr + 2) * W] = row

    def card(self, e, sel, default):
        d = self.d
        y = d["CARD_TOP"] + e * d["CARD_STEP"]
        fill = d["C_CARD_SEL"] if sel else d["C_CARD"]
        disc = d["C_ACCENT"] if sel else d["C_DISC"]
        self.runs("card_sel" if sel else "card", y)
        self.mask("disc", 0, y, disc, fill)
        if e == 0:
            self.grey("icon_duo", y, None)
        else:
            self.mask("icon_apps" if e == 1 else "icon_rec", 0, y, d["C_INK"], disc)
        self.mask("name%d" % e, 0, y, d["C_INK"], fill)
        self.mask("sub%d%s" % (e, "_def" if e == default else ""), 0, y, d["C_MUTED"], fill)

    def bar(self, e, c0, c1, width):
        """Columns [c0, c1) of the bar on card e, the accent width wide."""
        d = self.d
        y0 = d["CARD_TOP"] + e * d["CARD_STEP"] + d["BAR_Y0"]
        for r in range(d["BAR_ROWS"]):
            for c in range(c0, c1):
                self.px[(y0 + r) * W + d["BAR_X0"] + c] = bar_pixel(
                    self.a, d, c, r, d["BAR_LEN"] - width
                )

    def status(self, names):
        d = self.d
        self.fill(d["STATUS_X0"], d["STATUS_Y0"], d["STATUS_X1"], d["STATUS_Y1"], d["C_BG"])
        for name, pen in status_layout(self.a, names):
            self.mask(name, pen, d["STATUS_BASE"], d["C_INK"], d["C_BG"])


def bar_alpha(art, d, c, r, shift):
    """The track's alpha at column c, row r, its middle shortened by shift
    columns (shift 0: the whole track)."""
    cols, rows, nl, nr = d["BAR_COLS"], d["BAR_ROWS"], d["BAR_LEFT"], d["BAR_RIGHT"]
    b, o = art.blob, art.off_bar
    if c + shift >= cols:
        return 0
    a = b[o + nl * rows + r]
    if c < nl:
        a = b[o + c * rows + r]
    cc = c + shift - (cols - nr)
    if cc >= 0:
        a = min(a, b[o + (nl + 1 + cc) * rows + r])
    return a


def bar_pixel(art, d, c, r, shift):
    t = mix(d["C_CARD_SEL"], d["C_TRACK"], bar_alpha(art, d, c, r, 0))
    aa = bar_alpha(art, d, c, r, shift)
    return mix(t, d["C_ACCENT"], aa) if aa else t


def frame(art, default, sel=None, status=None, bar=None, d=None):
    """The frame menu.c shows: default the default entry, sel the highlighted
    one, status the status line's pieces (status_pieces()), bar the accent's
    width (None: no bar)."""
    f = Frame(art, d)
    d = f.d
    sel = default if sel is None else sel
    f.glow()
    f.fill(0, GLOW_ROWS, W, H, d["C_BG"])
    f.grey("logo", 0, None)
    f.mask("title", 0, 0, d["C_INK"], None)
    f.mask("subtitle", 0, 0, d["C_MUTED"], None)
    for e in range(3):
        f.card(e, e == sel, default)
    if bar is not None:
        f.bar(sel, 0, d["BAR_COLS"], bar)
    f.status(status or status_pieces("in", (default, 3)))
    f.mask("hint", 0, 0, d["C_DIM"], d["C_BG"])
    return f


def png(px, path, w=W, h=H):
    Image, _, _ = pil()
    raw = bytearray(3 * w * h)
    raw[0::3] = bytes(c >> 16 & 0xFF for c in px)
    raw[1::3] = bytes(c >> 8 & 0xFF for c in px)
    raw[2::3] = bytes(c & 0xFF for c in px)
    Image.frombytes("RGB", (w, h), bytes(raw)).save(path)


# --- the command ------------------------------------------------------------------


def build(fonts_dir):
    """(ART's bytes, art.h, a report)."""
    m = make(fonts_dir)
    blob = pack(m)
    text = header(m, blob, font_shas(fonts_dir), versions())
    rep = ["%-10s %-5s %4s x %-4s %7s" % ("sprite", "kind", "w", "h", "bytes")]
    a = Art(blob)
    for i, (name, kind) in enumerate(SPRITES):
        s = a.sprites[i]
        end = a.sprites[i + 1].off if i + 1 < len(SPRITES) else a.off_pal
        rep.append("%-10s %-5s %4d x %-4d %7d" % (name, kind, s.w, s.h, end - s.off))
    rep.append(
        "ART %d bytes; the greys within %.1f of the picture (x alpha)"
        % (len(blob), m.palette.worst)
    )
    return blob, text, "\n".join(rep)


def main(argv=None):
    p = argparse.ArgumentParser(description="Draw the dual-boot menu's pictures into art.h.")
    p.add_argument("--fonts", default=FONTS, help="the folder of Cantarell's .otf files")
    p.add_argument("--check", action="store_true", help="compare a fresh drawing with art.h")
    p.add_argument("--shots", help="write the model's frames (PNG) into this folder")
    a = p.parse_args(argv)
    if a.shots:
        os.makedirs(a.shots, exist_ok=True)
        art = load()
        for name, kw in (
            ("start", dict(default=0, bar=BAR_LEN)),
            ("press", dict(default=0, sel=1, status=status_pieces("press"))),
        ):
            png(frame(art, **kw).px, os.path.join(a.shots, "model-%s.png" % name))
        return 0
    if a.check:
        # A difference is a finding only with the toolchain art.h was drawn
        # with: say what this machine has instead, if it differs.
        why = can_make(a.fonts)
        try:
            blob, text, _ = build(a.fonts)
        except (ImportError, OSError) as e:
            sys.stderr.write("make-art.py: no drawing on this machine: %s\n" % (why or e))
            return 1
        with open(ART_H) as f:
            old = f.read()
        if old != text:
            sys.stderr.write("make-art.py: art.h differs from a fresh drawing\n")
            if why:
                sys.stderr.write("make-art.py: this machine does not draw as art.h was: %s\n" % why)
            return 1
        print("art.h is the drawing's (ART: %d bytes)" % len(blob))
        return 0
    blob, text, rep = build(a.fonts)
    with open(ART_H, "w") as f:
        f.write(text)
    print(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
