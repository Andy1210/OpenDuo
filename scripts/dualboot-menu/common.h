/* SPDX-License-Identifier: GPL-3.0-or-later */
/*
 * common.h: the boot menu's (menu.c) groundwork in OpenDuo's dual-boot
 * image: the entry, the settings, the timer, the keys through the SPMI PMIC
 * arbiter, the device tree, the recovery token and the framebuffer's plain
 * primitives. menu.c includes it first; build-menu compiles the two into
 * the menu's bytes.
 *
 * Freestanding: no library, no floating point or SIMD (-mgeneral-regs-only:
 * the FP unit may be trapped this early), no unaligned access (memory is
 * Device memory with the MMU off), no writable globals, every constant in
 * .text (build-menu refuses an object with a relocation or another section).
 */

typedef unsigned char u8;
typedef signed char s8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef int s32;
typedef unsigned long u64;

#define TEXT __attribute__((section(".text")))

/*
 * The entry. Blob layout (offsets from menu_start):
 *   0x00 b 1f
 *   0x04 the code's length in bytes (build-menu writes it)
 *   0x08 "ODMENU01"
 *   0x10 struct config, 64 bytes (duo2-dualboot-image writes it)
 *   0x50 code and constants
 * then, appended by duo2-dualboot-image: zeros up to a 16-byte boundary and
 * STACK_SIZE zero bytes, the stack. They are part of the kernel field ABL
 * copied, beyond Android's image_size and after the UEFI (which the WOA code
 * copies away from below them), so nothing else uses them before the exit.
 * A device tree inside the image or the stack is refused before the stack is
 * used: the configured default starts.
 */
#define STACK_SIZE 0x4000
__asm__(".text\n"
        "menu_start:\n"
        "    b 1f\n"
        "    .word 0\n"
        "    .ascii \"ODMENU01\"\n"
        "    .zero 64\n"
        "1:  mov x19, x0\n"
        "    mov x20, x1\n"
        "    mov x21, x2\n"
        "    mov x22, x3\n"
        "    mov x23, x4\n" /* the image's start */
        "    mov x24, sp\n"
        "    adr x25, menu_start\n"
        "    ldr w9, [x25, #4]\n"
        "    add x9, x9, #15\n"
        "    and x9, x9, #0xfffffffffffffff0\n"
        "    add x9, x9, #0x4000\n" /* STACK_SIZE */
        "    add x9, x25, x9\n"     /* the stack's top */
        "    cmp x19, x23\n"
        "    b.lo 2f\n"
        "    cmp x19, x9\n"
        "    b.hs 2f\n"
        "    ldr w9, [x25, #0x14]\n" /* the DTB is inside: config.def, unchecked */
        "    cmp w9, #1\n"
        "    cset w9, eq\n"
        "    b 3f\n"
        "2:  mov sp, x9\n"
        "    mov x0, x19\n"
        "    mov x1, x23\n"
        "    add x2, x25, #0x10\n"
        "    mov x3, x9\n"
        "    bl menu_main\n"
        "    mov w9, w0\n"
        "    mov sp, x24\n"
        "3:  mov x0, x19\n"
        "    mov x1, x20\n"
        "    mov x2, x21\n"
        "    mov x3, x22\n"
        "    cbnz w9, 4f\n"
        "    add x9, x23, #0x58\n" /* the UEFI: the WOA Project's copy and start */
        "    br x9\n"
        "4:  add x9, x23, #0x4\n" /* Android's own first branch */
        "    br x9\n");

/* Written by duo2-dualboot-image (struct.pack there must match). */
struct config {
    u32 mode;      /* 1: the menu (the only mode the tool writes) */
    u32 def;       /* the default entry: 0 OpenDuo, 1 Android */
    u32 timeout;   /* seconds of the countdown */
    u32 fallback;  /* seconds of waiting for Power once a volume key stopped it */
    u32 fb_offset; /* the frame's offset in the splash region, bytes */
    u32 fb_width, fb_height, fb_stride; /* pixels, pixels, bytes */
    u32 fb_format; /* 0 XRGB8888, 1 XBGR8888, 2 RGB888, 3 BGR888 (DRM's names) */
    u32 fb_rotate; /* quarter turns clockwise of the drawing */
    u32 hold;      /* unused by the menu; kept for the block's layout */
    u32 reserved[5];
};

enum { UEFI = 0, ANDROID = 1 };
enum { E_OPENDUO = 0, E_ANDROID = 1, E_RECOVERY = 2, ENTRIES = 3 };

/* ---- the timer: the generic timer's virtual counter (CNTVCT_EL0, readable
 * at EL1, the counter Linux uses); CNTFRQ_EL0 as the firmware set it, or the
 * SM8350's 19.2 MHz when it reads as something no SoC uses. */

static u64 now(void) {
    u64 v;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(v)::"memory");
    return v;
}

static u64 counter_hz(void) {
    u64 v;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v));
    return v;
}

static u64 sane_hz(u64 hz) { return hz < 1000000 || hz > 100000000 ? 19200000 : hz; }

/* Wait until the counter reaches t; 0 when it did, -1 when it did not move
 * in 200000 reads in a row (a counter that stopped: at 19.2 MHz it moves
 * every 52 ns, and each read takes longer than that). */
static int wait_until(u64 t) {
    u64 last = now();
    u32 still = 0;
    for (u32 i = 0; i < 0x40000000; i++) {
        u64 v = now();
        if ((long)(v - t) >= 0) return 0;
        if (v == last) {
            if (++still > 200000) return -1;
        } else {
            still = 0;
            last = v;
        }
    }
    return -1;
}

/* ---- the SPMI PMIC arbiter, version 5 (as Linux reads it,
 * drivers/spmi/spmi-pmic-arb.c): sm8350.dtsi spmi_bus "core"
 * 0x0c440000, "cnfg" 0x0c40a000, "obsrvr" 0x0e600000, qcom,ee = <0>. */

#define CORE 0x0C440000UL
#define CNFG 0x0C40A000UL
#define OBSRVR 0x0E600000UL
#define PPID_VOLUP 0x18D /* pm8350.dtsi pmic@1 (SID 1), gpio@8800, GPIO 6 at 0x8d00 */
#define PPID_PON 0x013   /* pmk8350.dtsi pmic@0 (SID 0), pon@1300 "hlos" */

struct spmi {
    u32 version, count;
    s32 apid[2]; /* Volume Up's pin, the PON */
    u32 pin[6];  /* GPIO 6: TYPE 04, SUBTYPE 05, MODE 40, PULL 42, EN 46, STATUS 10 */
    u32 pon[3];  /* PON: TYPE 04, SUBTYPE 05, RT_STS 10 */
};

enum {
    S_OK = 0,
    S_VERSION,
    S_COUNT,
    S_NO_APID,
    S_TIMEOUT,
    S_ERROR,
    S_NOT_GPIO,
    S_SUBTYPE,
    S_DIRECTION,
    S_PULL,
    S_DISABLED,
    S_NOT_PON,
};

static u32 mmio_read(u64 a) { return *(volatile u32 *)a; }
static void mmio_write(u64 a, u32 v) { *(volatile u32 *)a = v; }

/* One byte of the peripheral behind APID apid: pmic_arb_read_cmd through
 * the observer channel (EE 0), PMIC_ARB_OP_EXT_READL, byte count 0. */
static int spmi_read(u32 apid, u32 reg, u32 *val) {
    u64 ch = OBSRVR + 0x80UL * apid;
    mmio_write(ch, 1u << 27 | (reg & 0xFF) << 4);
    for (u32 n = 0x40000; n; n--) {
        u32 st = mmio_read(ch + 0x8); /* PMIC_ARB_STATUS */
        if (st & 0x1) {
            if (st & 0xE) return S_ERROR; /* FAILED, DENIED, DROPPED */
            *val = mmio_read(ch + 0x18) & 0xFF; /* PMIC_ARB_RDATA0 */
            return S_OK;
        }
    }
    return S_TIMEOUT;
}

static u32 spmi_open(struct spmi *s) {
    s->apid[0] = s->apid[1] = -1;
    s->count = 0;
    for (u32 i = 0; i < 6; i++) s->pin[i] = 0;
    for (u32 i = 0; i < 3; i++) s->pon[i] = 0;
    s->version = mmio_read(CORE); /* PMIC_ARB_VERSION */
    if (s->version < 0x50000000 || s->version >= 0x70000000) return S_VERSION;
    s->count = mmio_read(CORE + 0x4) & 0x7FF; /* PMIC_ARB_FEATURES */
    if (s->count > 512) return S_COUNT;
    /* _pmic_arb_read_apid_map: the last APID EE 0 owns, else the first. */
    for (u32 i = 0; i < s->count; i++) {
        u32 m = mmio_read(CORE + 0x900 + 4 * i);
        u32 ppid = m >> 8 & 0xFFF;
        u32 k = ppid == PPID_VOLUP ? 0 : ppid == PPID_PON ? 1 : 2;
        if (!m || k == 2) continue;
        u32 ee = mmio_read(CNFG + 0x700 + 4 * i) & 0x7;
        if (s->apid[k] < 0 || ee == 0) s->apid[k] = (s32)i;
    }
    if (s->apid[0] < 0 || s->apid[1] < 0) return S_NO_APID;
    /* pmic_gpio_populate's registers that decide whether the pin reads as a
     * key: a GPIO, an input, a pull-up, enabled. */
    static const u8 PIN_REGS[6] TEXT = { 0x04, 0x05, 0x40, 0x42, 0x46, 0x10 };
    for (u32 i = 0; i < 6; i++) {
        u32 r = spmi_read((u32)s->apid[0], PIN_REGS[i], &s->pin[i]);
        if (r) return r;
    }
    if (s->pin[0] != 0x10) return S_NOT_GPIO;
    u32 sub = s->pin[1], dir;
    if (sub == 0x1 || sub == 0x5 || sub == 0x9 || sub == 0xD)
        dir = s->pin[2] >> 4 & 0x7;
    else if (sub >= 0x10 && sub <= 0x15)
        dir = s->pin[2] & 0x3;
    else
        return S_SUBTYPE;
    if (dir != 0 && dir != 2) return S_DIRECTION;
    if ((s->pin[3] & 0x7) > 3) return S_PULL;
    if (!(s->pin[4] & 0x80)) return S_DISABLED;
    /* pm8941-pwrkey.c: PON_SUBTYPE 0x05 reads PON_SUBTYPE_GEN3_HLOS (0x09)
     * on a PMK8350, whose PON_RT_STS (0x10) has KPDPWR_N in bit 7 and
     * RESIN_N in bit 6 (PON_GEN3_*_N_SET). Another subtype: other bits. */
    static const u8 PON_REGS[3] TEXT = { 0x04, 0x05, 0x10 };
    for (u32 i = 0; i < 3; i++) {
        u32 r = spmi_read((u32)s->apid[1], PON_REGS[i], &s->pon[i]);
        if (r) return r;
    }
    if (s->pon[1] != 0x09) return S_NOT_PON;
    return S_OK;
}

/* The keys now: bit 0 Volume Up, bit 1 Volume Down, bit 2 Power (1 = held). */
static int keys_now(const struct spmi *s, u32 *keys) {
    u32 g, p;
    int r = spmi_read((u32)s->apid[0], 0x10, &g);
    if (!r) r = spmi_read((u32)s->apid[1], 0x10, &p);
    if (r) return r;
    *keys = (~g & 1) | (p >> 6 & 1) << 1 | (p >> 7 & 1) << 2;
    return 0;
}

/* A key's press: its new state seen in two samples in a row (10 ms apart),
 * and a press counts only after the key was seen released. */
struct key { u32 stable, count, armed; };

static int key_step(struct key *k, u32 raw) {
    if (raw == k->stable) {
        k->count = 0;
        return 0;
    }
    if (++k->count < 2) return 0;
    k->stable = raw;
    k->count = 0;
    if (!raw) {
        k->armed = 1;
        return 0;
    }
    return (int)k->armed;
}

/* ---- the device tree (the FDT ABL passes in x0, version 17) */

struct dt {
    const u8 *base;
    u32 total;
    u8 *bootargs; /* the property's value, NUL-terminated inside */
    u32 args_len;
    u64 splash, splash_size;
};

static u32 be32(const u8 *p) { return __builtin_bswap32(*(const volatile u32 *)p); }

/* name (len bytes, not terminated) equals s, or s followed by "@unit". */
static int name_is(const u8 *name, u32 len, const char *s, int unit) {
    u32 i = 0;
    for (; s[i]; i++)
        if (i >= len || name[i] != (u8)s[i]) return 0;
    return i == len || (unit && name[i] == '@');
}

/* A NUL-terminated string at p, within [p, end): its length, or -1. */
static s32 str_len(const u8 *p, const u8 *end) {
    for (u32 i = 0; p + i < end && i < 0x10000; i++)
        if (!p[i]) return (s32)i;
    return -1;
}

static int dt_parse(const u8 *fdt, struct dt *d) {
    static const char CHOSEN[] TEXT = "chosen";
    static const char RESMEM[] TEXT = "reserved-memory";
    static const char SPLASH[] TEXT = "splash_region";
    static const char BOOTARGS[] TEXT = "bootargs";
    static const char ACELLS[] TEXT = "#address-cells";
    static const char SCELLS[] TEXT = "#size-cells";
    static const char REG[] TEXT = "reg";
    d->bootargs = 0;
    d->splash = d->splash_size = 0;
    if ((u64)fdt & 7 || be32(fdt) != 0xD00DFEED) return -1;
    u32 total = be32(fdt + 4), off_st = be32(fdt + 8), off_str = be32(fdt + 12);
    u32 version = be32(fdt + 20), size_str = be32(fdt + 32), size_st = be32(fdt + 36);
    if (total < 40 || total > 0x800000 || version < 17 || off_st & 3 || off_st < 40 ||
        off_st > total || size_st > total - off_st || off_str > total || size_str > total - off_str)
        return -1;
    d->base = fdt;
    d->total = total;
    const u8 *st = fdt + off_st, *end = st + size_st;
    const u8 *strs = fdt + off_str, *strs_end = strs + size_str;
    u32 depth = 0, in1 = 0, in2 = 0, acells = 0, scells = 0, splash_nodes = 0;
    const u8 *reg = 0;
    u32 reg_len = 0, regs = 0;
    const u8 *p = st;
    for (u32 guard = size_st / 4 + 1; guard; guard--) {
        if (end - p < 4) return -1;
        u32 tok = be32(p);
        p += 4;
        if (tok == 1) { /* FDT_BEGIN_NODE */
            s32 n = str_len(p, end);
            if (n < 0 || ++depth > 64) return -1;
            if (depth == 2) {
                in1 = name_is(p, (u32)n, CHOSEN, 0) ? 1 : name_is(p, (u32)n, RESMEM, 0) ? 2 : 0;
            } else if (depth == 3) {
                in2 = in1 == 2 && name_is(p, (u32)n, SPLASH, 1);
                splash_nodes += in2;
            }
            p += ((u32)n + 4) & ~3u;
        } else if (tok == 2) { /* FDT_END_NODE */
            if (!depth) return -1;
            if (depth == 2) in1 = 0;
            if (depth == 3) in2 = 0;
            depth--;
        } else if (tok == 3) { /* FDT_PROP */
            if (end - p < 8) return -1;
            u32 len = be32(p), nameoff = be32(p + 4);
            p += 8;
            if (len > (u32)(end - p) || nameoff >= size_str) return -1;
            const u8 *name = strs + nameoff;
            s32 n = str_len(name, strs_end);
            if (n < 0) return -1;
            if (depth == 2 && in1 == 1 && name_is(name, (u32)n, BOOTARGS, 0)) {
                if (d->bootargs || !len || str_len(p, p + len) < 0) return -1;
                d->bootargs = (u8 *)p;
                d->args_len = len;
            } else if (depth == 2 && in1 == 2 && len == 4 && name_is(name, (u32)n, ACELLS, 0)) {
                acells = be32(p);
            } else if (depth == 2 && in1 == 2 && len == 4 && name_is(name, (u32)n, SCELLS, 0)) {
                scells = be32(p);
            } else if (depth == 3 && in2 && name_is(name, (u32)n, REG, 0)) {
                reg = p;
                reg_len = len;
                regs++;
            }
            p += (len + 3) & ~3u;
        } else if (tok == 4) { /* FDT_NOP */
        } else if (tok == 9) { /* FDT_END */
            if (depth) return -1;
            /* ABL's UpdateSplashMemInfo wants this layout: 16 bytes, the
             * frame's address in cells 0-1, its size in cells 2-3. */
            if (splash_nodes == 1 && regs == 1 && reg_len == 16 && acells == 2 && scells == 2) {
                d->splash = (u64)be32(reg) << 32 | be32(reg + 4);
                d->splash_size = (u64)be32(reg + 8) << 32 | be32(reg + 12);
            }
            return 0;
        } else {
            return -1;
        }
    }
    return -1;
}

/* ABL adds " androidboot.force_normal_boot=1" to the command line of every
 * start but recovery's; Android's first-stage init (Android 11) starts
 * recovery when /proc/cmdline does not contain it (a substring search). */
static const char TOKEN[] TEXT = "androidboot.force_normal_boot=1";
#define TOKEN_LEN 31

/* How many times the token is in the bootargs; with blank, they become
 * spaces (the property keeps its length). */
static u32 token_pass(struct dt *d, int blank) {
    u32 n = 0, len = (u32)str_len(d->bootargs, d->bootargs + d->args_len);
    for (u32 i = 0; i + TOKEN_LEN <= len; i++) {
        u32 j = 0;
        while (j < TOKEN_LEN && d->bootargs[i + j] == (u8)TOKEN[j]) j++;
        if (j < TOKEN_LEN) continue;
        n++;
        if (blank)
            for (j = 0; j < TOKEN_LEN; j++) d->bootargs[i + j] = ' ';
    }
    return n;
}

/* ---- the framebuffer */

struct fb {
    u64 base;      /* the frame's first byte */
    u32 w, h;      /* the frame, pixels */
    u32 rows;      /* the rows inside the splash region */
    u32 stride;    /* bytes */
    u32 bpp, fmt, rot;
    u32 lw, lh; /* the drawing's size (w, h turned by rot) */
};

/* 0xRRGGBB in the frame's format: the value whose low bytes are stored. */
static u32 native(const struct fb *f, u32 rgb) {
    u32 r = rgb >> 16 & 0xFF, g = rgb >> 8 & 0xFF, b = rgb & 0xFF;
    return f->fmt == 0 || f->fmt == 2 ? r << 16 | g << 8 | b : b << 16 | g << 8 | r;
}

/* The physical rectangle [x0, x1) x [y0, y1), clipped to the frame. */
static void fill_phys(const struct fb *f, u32 x0, u32 y0, u32 x1, u32 y1, u32 c) {
    if (x1 > f->w) x1 = f->w;
    if (y1 > f->rows) y1 = f->rows;
    if (x0 >= x1 || y0 >= y1) return;
    for (u32 y = y0; y < y1; y++) {
        u64 a = f->base + (u64)y * f->stride + (u64)x0 * f->bpp;
        u64 e = f->base + (u64)y * f->stride + (u64)x1 * f->bpp;
        if (f->bpp == 4) {
            if (a & 4) {
                *(volatile u32 *)a = c;
                a += 4;
            }
            u64 cc = (u64)c << 32 | c;
            for (; a + 32 <= e; a += 32) {
                *(volatile u64 *)a = cc;
                *(volatile u64 *)(a + 8) = cc;
                *(volatile u64 *)(a + 16) = cc;
                *(volatile u64 *)(a + 24) = cc;
            }
            for (; a + 8 <= e; a += 8) *(volatile u64 *)a = cc;
            if (a < e) *(volatile u32 *)a = c;
        } else {
            for (; a < e; a += 3) {
                *(volatile u8 *)a = (u8)c;
                *(volatile u8 *)(a + 1) = (u8)(c >> 8);
                *(volatile u8 *)(a + 2) = (u8)(c >> 16);
            }
        }
    }
}

/* Logical (x, y) of the drawing -> physical, by rot quarter turns clockwise. */
static void to_phys(const struct fb *f, u32 x, u32 y, u32 *px, u32 *py) {
    if (f->rot == 0) {
        *px = x;
        *py = y;
    } else if (f->rot == 1) {
        *px = f->w - 1 - y;
        *py = x;
    } else if (f->rot == 2) {
        *px = f->w - 1 - x;
        *py = f->h - 1 - y;
    } else {
        *px = y;
        *py = f->h - 1 - x;
    }
}

static void fill(const struct fb *f, u32 x, u32 y, u32 w, u32 h, u32 rgb) {
    if (x >= f->lw || y >= f->lh || !w || !h) return;
    if (w > f->lw - x) w = f->lw - x;
    if (h > f->lh - y) h = f->lh - y;
    u32 ax, ay, bx, by;
    to_phys(f, x, y, &ax, &ay);
    to_phys(f, x + w - 1, y + h - 1, &bx, &by);
    if (ax > bx) {
        u32 t = ax;
        ax = bx;
        bx = t;
    }
    if (ay > by) {
        u32 t = ay;
        ay = by;
        by = t;
    }
    fill_phys(f, ax, ay, bx + 1, by + 1, native(f, rgb));
}

static void put(const struct fb *f, u32 x, u32 y, u32 c) {
    if (x >= f->lw || y >= f->lh) return;
    u32 px, py;
    to_phys(f, x, y, &px, &py);
    if (py >= f->rows) return;
    u64 a = f->base + (u64)py * f->stride + (u64)px * f->bpp;
    if (f->bpp == 4) {
        *(volatile u32 *)a = c;
    } else {
        *(volatile u8 *)a = (u8)c;
        *(volatile u8 *)(a + 1) = (u8)(c >> 8);
        *(volatile u8 *)(a + 2) = (u8)(c >> 16);
    }
}
