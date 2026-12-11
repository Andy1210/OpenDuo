// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * menu.c: the boot menu of OpenDuo's dual-boot image for the Surface Duo 2
 * (docs/hardware/dual-boot.md). build-menu, next to this file,
 * compiles it (with common.h and art.h, the pictures) into the bytes
 * scripts/duo2-dualboot-image appends to the boot image's kernel field after
 * the WOA Project's UEFI, with the settings in the config block (struct
 * config, mode 1) filled in.
 *
 * When it runs: the bootloader (ABL) has shown its unlocked-bootloader
 * warning, copied the boot image's kernel field to its kernel address and
 * entered it as an arm64 Linux Image: MMU and caches off, x0 = the device
 * tree. The kernel's first instruction jumps to the head at 0x40, which jumps
 * here (menu_start) with x4 = the image's start. Nothing else of the image
 * is touched; the way out is the head's two old ways: the image's +0x4
 * (Android's own first branch) or +0x58 (the WOA Project's UEFI copy and
 * start), with x0-x3 and sp as the bootloader left them.
 *
 * What it does:
 *  1. Reads /chosen/bootargs and /reserved-memory/splash_region from the
 *     device tree. No "androidboot.force_normal_boot=1" in the bootargs: ABL
 *     started Android's recovery itself (Volume Up held at the Microsoft
 *     logo, right after Power), so Android starts at once, with nothing
 *     drawn.
 *  2. Finds the keys through the SPMI PMIC arbiter's observer channels (the
 *     reads Linux makes): Volume Up = PM8350 GPIO 6, Volume Down = PMK8350
 *     PON RESIN, Power = PMK8350 PON KPDPWR.
 *  3. Draws the menu into the splash framebuffer (the frame ABL's display
 *     keeps showing) and counts down; Volume Up / Down move the highlight and
 *     stop the countdown, Power starts the highlighted entry at once. A key
 *     held when the menu appears counts only after it was released.
 *     Recovery: the token's 31 bytes in the bootargs become spaces, then
 *     Android starts (its init boots recovery without it).
 *
 * The look (make-art.py draws it; the frame is the left panel's 1344 x
 * 1892): a dark background with a soft blue glow from the top, the open Duo
 * of the boot splash, "OpenDuo" and "Choose a system"; three cards (OpenDuo,
 * Android, Android recovery) with an icon, a name and a muted line ("the
 * default" on the configured one); the highlighted card lighter, with an
 * accent border and disc; while the countdown runs a thin bar on the default
 * card runs down with it and the status line says "Starting OpenDuo in 3 s";
 * after a volume key "Press Power to start"; at the end "Starting
 * <entry>...", the started entry highlighted. The keys' hint at the bottom.
 * Another frame size gets the drawing centred across, at the top (at the
 * bottom when it is shorter), the background around it.
 *
 * Drawing with the caches off (every instruction fetched from memory, every
 * access a Device access, a full-frame fill 78 ms on the phone): the
 * pictures are run-length coded (make-art.py), the glow is worked out from a
 * small grid per 4 x 2 cell, rows are written with 16-byte stores, and only
 * what changes is drawn again: a move redraws the two cards, the countdown
 * only its bar (20 times a second) and its number. Anything else (3-byte
 * pixels, a turned frame, a frame narrower or shorter than the drawing, an
 * odd offset across) takes the plain way: a pixel or a row at a time through
 * common.h's fill and put.
 *
 * Rules it keeps (common.h's): any failure before drawing (the settings, the
 * device tree, the framebuffer's place, the arbiter, a pin, the timer)
 * starts the default entry with nothing drawn; every loop is bounded; the
 * only device write is an arbiter channel's command register (a one-byte
 * read); memory writes go only to the frame inside the splash region, the
 * stack (the blob's own zero-filled tail, see the entry) and, for recovery,
 * the token's bytes.
 */

#include "art.h"
#include "common.h"

typedef long s64;

_Static_assert(GLOW_ROWS <= CARD_TOP + CARD_BOX_TOP, "the glow ends above the cards");

/* ---- drawing: the design's pixels (x, y) into the frame */

struct draw {
    const struct fb *f;
    s32 ox, oy; /* the design's (0, 0) in the drawing */
    u32 fast;   /* upright, 4-byte pixels, the design inside, 8-byte aligned rows */
    u32 swap;   /* the frame's colour order is 0xBBGGRR */
    u64 base;   /* fast: the address of the design's (0, 0) */
    u64 stride;
};

/* 0xRRGGBB <-> the frame's order (the same swap both ways). */
static inline __attribute__((always_inline)) u32 swp(u32 swap, u32 c) {
    return swap ? (c & 0xFF00) | (c >> 16 & 0xFF) | (c & 0xFF) << 16 : c;
}

static u32 nat(const struct draw *d, u32 c) { return swp(d->swap, c); }

static inline __attribute__((always_inline)) void stp(u64 a, u64 v, u64 w) {
    __asm__ volatile("stp %0, %1, [%2]" : : "r"(v), "r"(w), "r"(a) : "memory");
}

/* n pixels of c (the frame's order) from the address a. */
static inline __attribute__((always_inline)) void row_fill(u64 a, u32 n, u32 c) {
    u64 e = a + 4 * (u64)n;
    if (a & 4 && a < e) {
        *(volatile u32 *)a = c;
        a += 4;
    }
    u64 cc = (u64)c << 32 | c;
    for (; a + 32 <= e; a += 32) {
        stp(a, cc, cc);
        stp(a + 16, cc, cc);
    }
    if (a + 16 <= e) {
        stp(a, cc, cc);
        a += 16;
    }
    if (a + 8 <= e) {
        *(volatile u64 *)a = cc;
        a += 8;
    }
    if (a < e) *(volatile u32 *)a = c;
}

static u64 at(const struct draw *d, s32 x, s32 y) {
    return d->base + (u64)y * d->stride + 4 * (u64)x;
}

static void span(const struct draw *d, s32 x, s32 y, u32 n, u32 rgb) {
    if (d->fast) {
        row_fill(at(d, x, y), n, nat(d, rgb));
        return;
    }
    s32 lx = x + d->ox, ly = y + d->oy, ex = lx + (s32)n;
    if (ly < 0 || ly >= (s32)d->f->lh) return;
    if (lx < 0) lx = 0;
    if (ex > (s32)d->f->lw) ex = (s32)d->f->lw;
    if (lx < ex) fill(d->f, (u32)lx, (u32)ly, (u32)(ex - lx), 1, rgb);
}

static void put_px(const struct draw *d, s32 x, s32 y, u32 rgb) {
    if (d->fast)
        *(volatile u32 *)at(d, x, y) = nat(d, rgb);
    else
        put(d->f, (u32)(x + d->ox), (u32)(y + d->oy), native(d->f, rgb));
}

/* What the frame shows at (x, y), 0xRRGGBB. */
static u32 get(const struct draw *d, s32 x, s32 y) {
    u64 a;
    if (d->fast) {
        a = at(d, x, y);
    } else {
        const struct fb *f = d->f;
        u32 lx = (u32)(x + d->ox), ly = (u32)(y + d->oy), px, py;
        if (lx >= f->lw || ly >= f->lh) return C_BG;
        to_phys(f, lx, ly, &px, &py);
        a = f->base + (u64)py * f->stride + (u64)px * f->bpp;
        if (f->bpp == 3) {
            u32 c = *(volatile u8 *)a;
            c |= (u32) * (volatile u8 *)(a + 1) << 8;
            c |= (u32) * (volatile u8 *)(a + 2) << 16;
            return nat(d, c);
        }
    }
    return nat(d, *(volatile u32 *)a & 0xFFFFFF);
}

/* fg over bg with alpha a (0..255), each byte rounded: (v + 128 + (v + 128 >> 8)) >> 8.
 * The same in either colour order. */
static inline __attribute__((always_inline)) u32 mix(u32 bg, u32 fg, u32 a) {
    u32 na = 255 - a;
    u32 rb = (fg & 0xFF00FF) * a + (bg & 0xFF00FF) * na + 0x800080;
    rb = (rb + (rb >> 8 & 0xFF00FF)) >> 8 & 0xFF00FF;
    u32 g = (fg & 0xFF00) * a + (bg & 0xFF00) * na + 0x8000;
    g = (g + (g >> 8 & 0xFF00)) >> 8 & 0xFF00;
    return rb | g;
}

#define OVER 0xFFFFFFFFu /* a background: what the frame shows */

/* The plain way's pixel: fg over bg (or OVER) with alpha a. */
static void blend(const struct draw *d, s32 x, s32 y, u32 fg, u32 a, u32 bg) {
    if (bg == OVER) bg = get(d, x, y);
    put_px(d, x, y, mix(bg, fg, a));
}

/* The fast way's: at a, in the frame's order. */
static inline __attribute__((always_inline)) void blend_at(u64 a, u32 fg, u32 al, u32 bg) {
    if (bg == OVER) bg = *(volatile u32 *)a & 0xFFFFFF;
    *(volatile u32 *)a = mix(bg, fg, al);
}

/* ---- the pictures (make-art.py describes the codes). Each decoder takes
 * the fast way's numbers into locals: the frame's stores could alias the
 * draw struct, so through it every pixel would load them again. */

struct sp {
    s32 x, y;
    u32 w, h;
    const u8 *p;
    u32 adv;
};

static void sprite(u32 i, struct sp *s) {
    const u32 *t = (const u32 *)(ART + ART_SPRITE(i));
    s->x = (s32)t[0];
    s->y = (s32)t[1];
    s->w = t[2];
    s->h = t[3];
    s->p = ART + t[4];
    s->adv = t[5];
}

/* Runs (a card's shape), moved down by y0. */
static void runs(const struct draw *d, u32 i, s32 y0) {
    struct sp s;
    sprite(i, &s);
    const u32 fast = d->fast, swap = d->swap;
    const u64 base = d->base, stride = d->stride;
    const u32 *p = (const u32 *)s.p, *prev = p;
    for (u32 r = 0; r < s.h; r++) {
        const u32 *q = p;
        if (*p == 0) {
            q = prev;
            p++;
        } else {
            prev = p;
        }
        s32 x = s.x, end = s.x + (s32)s.w, y = y0 + s.y + (s32)r;
        u64 row = base + (u64)y * stride + 4 * (u64)x;
        while (x < end) {
            u32 wd = *q++, n = wd >> 24;
            if (!n) break;
            if (fast)
                row_fill(row, n, swp(swap, wd & 0xFFFFFF));
            else
                span(d, x, y, n, wd & 0xFFFFFF);
            x += (s32)n;
            row += 4 * n;
        }
        if (q > p) p = q;
    }
}

/* A mask in colour ink over bg (or OVER), moved by (x0, y0). */
static void mask(const struct draw *d, u32 i, s32 x0, s32 y0, u32 ink, u32 bg) {
    struct sp s;
    sprite(i, &s);
    const u32 fast = d->fast, swap = d->swap;
    const u64 base = d->base, stride = d->stride;
    const u32 nink = swp(swap, ink), nbg = bg == OVER ? OVER : swp(swap, bg);
    const u8 *p = s.p, *prev = p;
    for (u32 r = 0; r < s.h; r++) {
        const u8 *q = p;
        if (*p == 0xC0) {
            q = prev;
            p++;
        } else {
            prev = p;
        }
        s32 x = x0 + s.x, end = x + (s32)s.w, y = y0 + s.y + (s32)r;
        u64 row = base + (u64)y * stride + 4 * (u64)x;
        while (x < end) {
            u32 op = *q++, n = (op & 63) + 1;
            if (op >= 0x80) {
                if (fast)
                    for (u32 k = 0; k < n; k++) blend_at(row + 4 * k, nink, q[k], nbg);
                else
                    for (u32 k = 0; k < n; k++) blend(d, x + (s32)k, y, ink, q[k], bg);
                q += n;
            } else if (op >= 0x40) {
                if (fast)
                    row_fill(row, n, nink);
                else
                    span(d, x, y, n, ink);
            }
            x += (s32)n;
            row += 4 * n;
        }
        if (q > p) p = q;
    }
}

/* Greys (the open Duo) over what the frame shows, moved down by y0. */
static void grey(const struct draw *d, u32 i, s32 y0) {
    struct sp s;
    sprite(i, &s);
    const u32 fast = d->fast, swap = d->swap;
    const u64 base = d->base, stride = d->stride;
    const u32 *pal = (const u32 *)(ART + ART_PALETTE);
    const u8 *p = s.p, *prev = p;
    for (u32 r = 0; r < s.h; r++) {
        const u8 *q = p;
        if (*p == 0xF3) {
            q = prev;
            p++;
        } else {
            prev = p;
        }
        s32 x = s.x, end = s.x + (s32)s.w, y = y0 + s.y + (s32)r;
        u64 row = base + (u64)y * stride + 4 * (u64)x;
        u32 cur = 0;
        while (x < end) {
            u32 op = *q, n;
            if (op < 0xF0 || op == 0xF0) {
                if (op < 0xF0) {
                    cur = (cur + (op >> 4) - 7) & 0xFF;
                    n = (op & 15) + 1;
                    q += 1;
                } else {
                    cur = q[1];
                    n = q[2] + 1u;
                    q += 3;
                }
                if (fast)
                    row_fill(row, n, swp(swap, pal[cur]));
                else
                    span(d, x, y, n, pal[cur]);
            } else if (op == 0xF1) {
                n = q[1] + 1u;
                for (u32 k = 0; k < n; k++) {
                    u32 c = pal[q[2 + 2 * k]], al = q[3 + 2 * k];
                    if (fast)
                        blend_at(row + 4 * k, swp(swap, c), al, OVER);
                    else
                        blend(d, x + (s32)k, y, c, al, OVER);
                }
                q += 2 + 2 * n;
            } else {
                n = q[1] + 1u;
                q += 2;
            }
            x += (s32)n;
            row += 4 * n;
        }
        if (q > p) p = q;
    }
}

/* ---- the glow: rows [0, GLOW_ROWS) in cells of 4 x 2 pixels, the strength
 * interpolated from the knots (every KNOT_X across, KNOT_Y down) and
 * dithered (4 x 4 Bayer). The three channels are worked out side by side in
 * one 64-bit sum, LANE bits each, 12 of them below the point; a segment of
 * KNOT_X pixels is 16 cells. */

static const u8 BAYER[16] TEXT = { 0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5 };

static u64 cell(u64 t) {
    u64 c =
        (t >> 12 & 0xFF) | (t >> (12 + LANE - 8) & 0xFF00) | (t >> (12 + 2 * LANE - 16) & 0xFF0000);
    return c | c << 32;
}

static void glow(const struct draw *d) {
    const u32 fast = d->fast;
    const u64 base = d->base, stride = d->stride;
    const u16 *kn = (const u16 *)(ART + ART_KNOTS);
    const u8 *holes = ART + ART_HOLES;
    u32 lo = nat(d, C_BG), hi = nat(d, C_GLOW);
    s64 b0 = (s64)(lo & 0xFF) << 12, d0 = (s64)(hi & 0xFF) - (s64)(lo & 0xFF);
    s64 b1 = (s64)(lo >> 8 & 0xFF) << 12, d1 = (s64)(hi >> 8 & 0xFF) - (s64)(lo >> 8 & 0xFF);
    s64 b2 = (s64)(lo >> 16 & 0xFF) << 12, d2 = (s64)(hi >> 16 & 0xFF) - (s64)(lo >> 16 & 0xFF);
    const u64 ones = 1 | 1UL << LANE | 1UL << 2 * LANE;
    for (u32 cr = 0; cr < GLOW_ROWS / 2; cr++) {
        u32 yc = 2 * cr + 1, r = yc / KNOT_Y, fy = yc % KNOT_Y;
        const u8 *m = BAYER + 4 * (cr & 3);
        u64 t0 = (m[0] * 256u + 128) * ones, t1 = (m[1] * 256u + 128) * ones;
        u64 t2 = (m[2] * 256u + 128) * ones, t3 = (m[3] * 256u + 128) * ones;
        u32 s0 = holes[2 * cr], s1 = holes[2 * cr + 1];
        const u16 *k0 = kn + r * KNOTS, *k1 = k0 + KNOTS;
        u32 a0 = ((u32)k0[0] * (16 - fy) + (u32)k1[0] * fy) >> 4;
        s32 y = (s32)(2 * cr);
        u64 a = base + (u64)y * stride;
        for (u32 k = 0; k < SEGMENTS; k++, a += 4 * KNOT_X) {
            u32 a1 = ((u32)k0[k + 1] * (16 - fy) + (u32)k1[k + 1] * fy) >> 4;
            if (k >= s0 && k < s1) {
                a0 = a1;
                continue;
            }
            s64 v0 = b0 + ((s64)a0 * d0 >> 4), v1 = b0 + ((s64)a1 * d0 >> 4), dn = (v1 - v0) >> 4;
            u64 acc = (u64)(v0 + (dn >> 1)), step = (u64)dn;
            v0 = b1 + ((s64)a0 * d1 >> 4), v1 = b1 + ((s64)a1 * d1 >> 4), dn = (v1 - v0) >> 4;
            acc += (u64)(v0 + (dn >> 1)) << LANE, step += (u64)dn << LANE;
            v0 = b2 + ((s64)a0 * d2 >> 4), v1 = b2 + ((s64)a1 * d2 >> 4), dn = (v1 - v0) >> 4;
            acc += (u64)(v0 + (dn >> 1)) << 2 * LANE, step += (u64)dn << 2 * LANE;
            a0 = a1;
            if (fast) {
                u64 p = a;
                for (u32 i = 0; i < 4; i++, p += 64) {
                    u64 c0 = cell(acc + t0), c1 = cell(acc + step + t1);
                    u64 c2 = cell(acc + 2 * step + t2), c3 = cell(acc + 3 * step + t3);
                    acc += 4 * step;
                    stp(p, c0, c0);
                    stp(p + stride, c0, c0);
                    stp(p + 16, c1, c1);
                    stp(p + 16 + stride, c1, c1);
                    stp(p + 32, c2, c2);
                    stp(p + 32 + stride, c2, c2);
                    stp(p + 48, c3, c3);
                    stp(p + 48 + stride, c3, c3);
                }
            } else {
                s32 x = (s32)(KNOT_X * k);
                for (u32 i = 0; i < 16; i++) {
                    u64 t = (i & 3) == 0 ? t0 : (i & 3) == 1 ? t1 : (i & 3) == 2 ? t2 : t3;
                    u32 c = nat(d, (u32)cell(acc + t));
                    span(d, x + 4 * (s32)i, y, 4, c);
                    span(d, x + 4 * (s32)i, y + 1, 4, c);
                    acc += step;
                }
            }
        }
    }
}

/* ---- the menu's parts */

/* Rows [GLOW_ROWS, DESIGN_H): the background, but where the cards go. */
static void background(const struct draw *d) {
    s32 y = GLOW_ROWS;
    for (s32 e = 0; e < ENTRIES; e++) {
        s32 top = CARD_TOP + e * CARD_STEP + CARD_BOX_TOP;
        s32 end = CARD_TOP + e * CARD_STEP + CARD_BOX_END;
        for (; y < top; y++) span(d, 0, y, DESIGN_W, C_BG);
        for (; y < end; y++) {
            span(d, 0, y, CARD_X0, C_BG);
            span(d, CARD_X1, y, DESIGN_W - CARD_X1, C_BG);
        }
    }
    for (; y < DESIGN_H; y++) span(d, 0, y, DESIGN_W, C_BG);
}

/* The frame around the design, when it is larger. */
static void borders(const struct draw *d) {
    const struct fb *f = d->f;
    if (d->ox > 0) {
        fill(f, 0, 0, (u32)d->ox, f->lh, C_BG);
        fill(f, (u32)d->ox + DESIGN_W, 0, f->lw - (u32)d->ox - DESIGN_W, f->lh, C_BG);
    }
    if (f->lh > DESIGN_H) fill(f, 0, DESIGN_H, f->lw, f->lh - DESIGN_H, C_BG);
}

static void card(const struct draw *d, u32 e, u32 sel, u32 def) {
    s32 y = CARD_TOP + (s32)e * CARD_STEP;
    u32 face = sel ? C_CARD_SEL : C_CARD, disc = sel ? C_ACCENT : C_DISC;
    runs(d, sel ? SP_CARD_SEL : SP_CARD, y);
    mask(d, SP_DISC, 0, y, disc, face);
    if (e == E_OPENDUO)
        grey(d, SP_ICON_DUO, y);
    else
        mask(d, e == E_ANDROID ? SP_ICON_APPS : SP_ICON_REC, 0, y, C_INK, disc);
    mask(d, SP_NAME0 + e, 0, y, C_INK, face);
    u32 sub = e == E_OPENDUO   ? (def == E_OPENDUO ? SP_SUB0_DEF : SP_SUB0)
              : e == E_ANDROID ? (def == E_ANDROID ? SP_SUB1_DEF : SP_SUB1)
                               : SP_SUB2;
    mask(d, sub, 0, y, C_MUTED, face);
}

/* The countdown bar: the alpha of its track at column c, row r, the middle
 * shortened by shift columns (0: the whole track; the accent is the track
 * shortened by BAR_LEN - its width). */
static u32 bar_alpha(u32 c, u32 r, u32 shift) {
    const u8 *b = ART + ART_BAR;
    if (c + shift >= BAR_COLS) return 0;
    u32 a = b[BAR_LEFT * BAR_ROWS + r];
    if (c < BAR_LEFT) a = b[c * BAR_ROWS + r];
    if (c + shift + BAR_RIGHT >= BAR_COLS) {
        u32 e = b[(BAR_LEFT + 1 + c + shift + BAR_RIGHT - BAR_COLS) * BAR_ROWS + r];
        if (e < a) a = e;
    }
    return a;
}

static u32 bar_pixel(u32 c, u32 r, u32 shift) {
    u32 t = mix(C_CARD_SEL, C_TRACK, bar_alpha(c, r, 0));
    u32 a = bar_alpha(c, r, shift);
    return a ? mix(t, C_ACCENT, a) : t;
}

/* Columns [c0, c1) of the bar on card e, the accent width wide; the middles
 * a row at a time. */
static void bar(const struct draw *d, u32 e, u32 c0, u32 c1, u32 width) {
    u32 shift = BAR_LEN - width;
    u32 m1 = BAR_COLS - BAR_RIGHT, a1 = m1 > shift ? m1 - shift : 0, a2 = BAR_COLS - shift;
    s32 y0 = CARD_TOP + (s32)e * CARD_STEP + BAR_Y0;
    for (u32 r = 0; r < BAR_ROWS; r++) {
        for (u32 c = c0; c < c1;) {
            u32 end = c + 1;
            if (c >= BAR_LEFT && c < a1)
                end = a1; /* the accent's middle */
            else if (c >= BAR_LEFT && c >= a2 && c < m1)
                end = m1; /* the track's middle */
            if (end > c1) end = c1;
            span(d, BAR_X0 + (s32)c, y0 + (s32)r, end - c, bar_pixel(c, r, shift));
            c = end;
        }
    }
}

static void bar_clear(const struct draw *d, u32 e) {
    s32 y0 = CARD_TOP + (s32)e * CARD_STEP + BAR_Y0;
    for (s32 r = 0; r < BAR_ROWS; r++) span(d, BAR_X0, y0 + r, BAR_COLS, C_CARD_SEL);
}

/* The accent's width for rem of total counter ticks left. */
static u32 bar_width(u64 rem, u64 total) { return (u32)((BAR_LEN * rem + total / 2) / total); }

/* The status line: n pieces centred, each at its pen rounded to a pixel. */
static void status(const struct draw *d, const u32 *names, u32 n) {
    for (s32 y = STATUS_Y0; y < STATUS_Y1; y++) span(d, STATUS_X0, y, STATUS_X1 - STATUS_X0, C_BG);
    struct sp s;
    s32 total = 0;
    for (u32 i = 0; i < n; i++) {
        sprite(names[i], &s);
        total += (s32)s.adv;
    }
    s32 pen = DESIGN_W * 32 - total / 2; /* 1/64 px */
    for (u32 i = 0; i < n; i++) {
        sprite(names[i], &s);
        mask(d, names[i], (pen + 32) >> 6, STATUS_BASE, C_INK, C_BG);
        pen += (s32)s.adv;
    }
}

struct ctx {
    const struct config *cfg;
    u32 def;
    u64 hz;
    struct dt dt;
    struct spmi spmi;
    u32 spmi_err;
    struct fb fb;
    struct draw d;
};

static void draw_count(const struct ctx *c, u32 secs) {
    u32 names[4], n = 0;
    names[n++] = SP_ST_IN0 + c->def;
    if (secs >= 10) names[n++] = SP_ST_D0 + secs / 10;
    names[n++] = SP_ST_D0 + secs % 10;
    names[n++] = SP_ST_S;
    status(&c->d, names, n);
}

static void draw_one(const struct ctx *c, u32 name) { status(&c->d, &name, 1); }

static void draw_menu(const struct ctx *c) {
    const struct draw *d = &c->d;
    glow(d);
    background(d);
    grey(d, SP_LOGO, 0);
    mask(d, SP_TITLE, 0, 0, C_INK, OVER);
    mask(d, SP_SUBTITLE, 0, 0, C_MUTED, OVER);
    for (u32 e = 0; e < ENTRIES; e++) card(d, e, e == c->def, c->def);
    bar(d, c->def, 0, BAR_COLS, BAR_LEN);
    draw_count(c, c->cfg->timeout);
    mask(d, SP_HINT, 0, 0, C_DIM, C_BG);
    borders(d);
}

/* Leave by entry e (sel highlighted, the countdown's bar shown if running):
 * what it starts. */
static u32 start(struct ctx *c, u32 e, u32 sel, u32 running) {
    if (e != sel) {
        card(&c->d, sel, 0, c->def);
        card(&c->d, e, 1, c->def);
    } else if (running) {
        bar_clear(&c->d, e);
    }
    draw_one(c, SP_ST_GO0 + e);
    if (e == E_RECOVERY) token_pass(&c->dt, 1);
    return e == E_OPENDUO ? UEFI : ANDROID;
}

#define TICKS_PER_S 100
#define BAR_EVERY 5                               /* the bar moves 20 times a second */
#define MAX_SECONDS 600                           /* the menu stays ten minutes at most */
#define MAX_TICKS (2 * TICKS_PER_S * MAX_SECONDS) /* and this many samples */

static u32 run_menu(struct ctx *c, u32 first_keys) {
    const struct config *cfg = c->cfg;
    u32 sel = c->def, running = 1, shown = cfg->timeout, width = BAR_LEN;
    draw_menu(c);
    struct key k[3];
    for (u32 i = 0; i < 3; i++) {
        k[i].stable = first_keys >> i & 1;
        k[i].count = 0;
        k[i].armed = !k[i].stable;
    }
    u64 tick = c->hz / TICKS_PER_S, t = now();
    u64 deadline = t + cfg->timeout * c->hz, next = t + tick, last = t + MAX_SECONDS * c->hz;
    for (u32 i = 0; i < MAX_TICKS; i++) {
        if (wait_until(next)) return c->def;
        u32 keys;
        if (keys_now(&c->spmi, &keys)) return c->def; /* the menu stays drawn */
        int up = key_step(&k[0], keys & 1);
        int down = key_step(&k[1], keys >> 1 & 1);
        int power = key_step(&k[2], keys >> 2 & 1);
        if (power) return start(c, sel, sel, running);
        if (up || down) {
            u32 was = sel;
            if (up) sel = (sel + ENTRIES - 1) % ENTRIES;
            if (down) sel = (sel + 1) % ENTRIES;
            if (sel != was) {
                card(&c->d, was, 0, c->def);
                card(&c->d, sel, 1, c->def);
            }
            if (running) {
                running = 0;
                if (sel == was) bar_clear(&c->d, sel);
                draw_one(c, SP_ST_PRESS);
            }
        }
        t = now();
        if (up || down) deadline = t + cfg->fallback * c->hz;
        if ((long)(t - deadline) >= 0) return start(c, running ? sel : c->def, sel, running);
        if ((long)(t - last) >= 0) break;
        if (running) {
            u32 secs = (u32)((deadline - t + c->hz - 1) / c->hz);
            if (secs != shown) {
                shown = secs;
                draw_count(c, secs);
            }
            if (i % BAR_EVERY == 0) {
                u32 w = bar_width(deadline - t, cfg->timeout * c->hz);
                if (w != width) {
                    u32 lo = w < width ? w : width, hi = w < width ? width : w;
                    s32 c0 = BAR_COLS - BAR_LEN + (s32)lo - BAR_RIGHT;
                    u32 c1 = BAR_COLS - BAR_LEN + hi;
                    bar(&c->d, sel, c0 > 0 ? (u32)c0 : 0, c1 < BAR_COLS ? c1 : BAR_COLS, w);
                    width = w;
                }
            }
        }
        next += tick;
        if ((long)(t - next) > 0) next = t + tick; /* fell behind (drawing) */
    }
    return start(c, c->def, sel, running);
}

static __attribute__((used)) u32 menu_main(const u8 *dtb, u64 image, const struct config *cfg,
                                           u64 stack_top) {
    struct ctx c;
    c.cfg = cfg;
    c.def = cfg->def == 1 ? ANDROID : UEFI;
    u32 w = cfg->fb_width, h = cfg->fb_height, stride = cfg->fb_stride, fmt = cfg->fb_format;
    u32 bpp = fmt < 2 ? 4 : 3;
    if (cfg->mode != 1 || cfg->def > 1 || cfg->timeout < 1 || cfg->timeout > 60 ||
        cfg->fallback < 5 || cfg->fallback > 600 || cfg->hold < 1 || cfg->hold > 120 || fmt > 3 ||
        cfg->fb_rotate > 3 || w < 640 || w > 4096 || h < 640 || h > 4096 || stride < w * bpp ||
        stride > 0x10000 || stride % 4 || cfg->fb_offset % 8)
        return c.def;
    if (dt_parse(dtb, &c.dt)) return c.def;
    u32 token = c.dt.bootargs ? token_pass(&c.dt, 0) : 0;
    if (!c.dt.bootargs) return c.def;
    if (!token) return ANDROID; /* ABL started recovery itself */
    /* The frame: inside the splash region, which must not overlap this image
     * (and its stack) or the device tree. */
    u64 base = c.dt.splash, size = c.dt.splash_size;
    if (!base || !size || base & 7 || size > 0x40000000 || base > 0x1000000000UL ||
        cfg->fb_offset >= size || (base < stack_top && image < base + size) ||
        (base < (u64)dtb + c.dt.total && (u64)dtb < base + size))
        return c.def;
    u64 rows = (size - cfg->fb_offset) / stride;
    if (rows < h) return c.def;
    c.fb.base = base + cfg->fb_offset;
    c.fb.w = w;
    c.fb.h = h;
    c.fb.rows = h;
    c.fb.stride = stride;
    c.fb.bpp = bpp;
    c.fb.fmt = fmt;
    c.fb.rot = cfg->fb_rotate;
    c.fb.lw = c.fb.rot & 1 ? h : w;
    c.fb.lh = c.fb.rot & 1 ? w : h;
    c.d.f = &c.fb;
    c.d.ox = ((s32)c.fb.lw - DESIGN_W) / 2;
    c.d.oy = c.fb.lh >= DESIGN_H ? 0 : (s32)c.fb.lh - DESIGN_H;
    c.d.swap = fmt == 1 || fmt == 3;
    c.d.fast =
        c.fb.rot == 0 && bpp == 4 && c.d.ox >= 0 && c.d.oy >= 0 && !(c.d.ox & 1) && stride % 8 == 0;
    c.d.stride = stride;
    c.d.base = c.fb.base + 4 * (u64)(c.d.ox > 0 ? c.d.ox : 0);
    /* The timer must run. */
    c.hz = sane_hz(counter_hz());
    if (wait_until(now() + 1)) return c.def;
    c.spmi_err = spmi_open(&c.spmi);
    u32 keys = 0;
    if (!c.spmi_err) c.spmi_err = (u32)keys_now(&c.spmi, &keys);
    if (c.spmi_err) return c.def;
    return run_menu(&c, keys);
}
