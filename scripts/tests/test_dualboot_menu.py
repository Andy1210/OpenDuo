"""The dual-boot image's boot menu (scripts/dualboot-menu/menu.c), run in an
emulator: the bytes scripts/duo2-dualboot-image writes, entered at the
kernel's first instruction as the bootloader enters it (x0 = the device
tree), against a model of the SM8350's SPMI PMIC arbiter (version 5) with
the three keys behind it (Volume Up: PM8350 GPIO 6; Volume Down and Power:
PMK8350's PON), a generic timer (CNTVCT_EL0 / CNTFRQ_EL0), a device tree with
/chosen/bootargs and /reserved-memory/splash_region, and the splash region
as plain memory.

Needs the unicorn emulator (pip install unicorn); without it the emulated
tests are skipped. From scripts/:
    python3 -m unittest tests.test_dualboot_menu

Per run it checks where the code goes (Android's +0x4 with x0-x3 and sp as
the bootloader left them, or the UEFI's stack base with the UEFI copied),
every write outside the splash region (only the menu's own stack, the
bootargs' token for recovery, and the WOA code's UEFI copy), every device
access (aligned 32-bit words; the only writes are read commands to the two
keys' observer channels), that nothing is drawn on a failure, and what the
frame shows: pixel for pixel make-art.py's model of menu.c's drawing (the
highlighted entry, the countdown's bar and line), and that a move, a
countdown step and the start draw only what changes. With
OPENDUO_MENU_SHOTS=DIR the frames are written there as PNG files.

Also: the menu's bytes in duo2-dualboot-image are a fresh build of menu.c
(when clang 18 is installed), and art.h is make-art.py's output (when
Pillow, FreeType, raqm and the Cantarell files are the ones it records).
"""

import array
import gc
import importlib.machinery
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

try:
    import unicorn
    from unicorn import arm64_const as A
except ImportError:
    unicorn = None

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
TOOL = os.path.join(SCRIPTS, "duo2-dualboot-image")
MENU_DIR = os.path.join(SCRIPTS, "dualboot-menu")


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


dbi = load("duo2_dualboot_image", TOOL)
images = load("test_dualboot_image_helpers", os.path.join(HERE, "test_dualboot_image.py"))
build_menu = load("build_menu", os.path.join(MENU_DIR, "build-menu"))
# menu.c's drawing, pixel for pixel (this part of make-art.py needs no Pillow)
art = load("make_art", os.path.join(MENU_DIR, "make-art.py"))
ART = art.load()
D = art.defines()
W, H = art.W, art.H

# sm8350.dtsi spmi_bus: "core", "cnfg", "obsrvr"; qcom,ee = <0>
CORE, CNFG, OBSRVR = 0x0C440000, 0x0C40A000, 0x0E600000
PPID_VOLUP = 1 << 8 | 0x8D  # pm8350 (SID 1), GPIO 6 at 0x8d00
PPID_PON = 0 << 8 | 0x13  # pmk8350 (SID 0), pon@1300
APID_VOLUP, APID_PON = 0x63, 0x0D

IMAGE = 0xA0080000  # the kernel region's start + 0x80000, as ABL loads it
DTB_AT = 0xAF000000
SPLASH, SPLASH_SIZE, SPLASH_MAP = 0xE1000000, 0x2300000, 0x2400000
NEVER = 0xFFFF_FFFF_FFFF_F000
HZ = 19_200_000
TOKEN = b"androidboot.force_normal_boot=1"
BOOTARGS = (
    b"log_buf_len=256K earlycon=msm_geni_serial,0x98c000 rcupdate.rcu_expedited=1 "
    b"rcu_nocbs=0-7 kpti=off androidboot.hardware=qcom androidboot.verifiedbootstate=orange "
    b"androidboot.serialno=SERIAL androidboot.force_normal_boot=1 androidboot.slot_suffix=_b"
)


def page(n):
    return (n + 0xFFF) & ~0xFFF


# --- the device tree --------------------------------------------------------------


def be32s(*v):
    return b"".join(struct.pack(">I", x) for x in v)


def node(name, props=(), children=()):
    return (name, list(props), list(children))


def fdt(root, version=17):
    """A flattened device tree (version 17) of node()s."""
    strings, offs, st = bytearray(), {}, bytearray()

    def pad(b):
        return bytes(b) + bytes(-len(b) % 4)

    def name_off(n):
        if n not in offs:
            offs[n] = len(strings)
            strings.extend(n.encode() + b"\0")
        return offs[n]

    def walk(n):
        name, props, children = n
        st.extend(struct.pack(">I", 1) + pad(name.encode() + b"\0"))
        for pn, pv in props:
            st.extend(struct.pack(">III", 3, len(pv), name_off(pn)) + pad(pv))
        for c in children:
            walk(c)
        st.extend(struct.pack(">I", 2))

    walk(root)
    st.extend(struct.pack(">I", 9))
    off_st = 40 + 16
    off_str = off_st + len(st)
    total = off_str + len(strings)
    head = struct.pack(
        ">10I", 0xD00DFEED, total, off_st, off_str, 40, version, 16, 0, len(strings), len(st)
    )
    return head + bytes(16) + bytes(st) + bytes(strings)


def parse_fdt(b):
    """The tree of a flattened device tree (for the stock one)."""
    off_st, off_str = struct.unpack_from(">II", b, 8)
    p = off_st
    stack = [node("", (), ())]

    def cstr(at):
        return b[at : b.index(b"\0", at)]

    while True:
        (tok,) = struct.unpack_from(">I", b, p)
        p += 4
        if tok == 1:
            name = cstr(p)
            p += (len(name) + 4) & ~3
            n = node(name.decode(), (), ())
            stack[-1][2].append(n)
            stack.append(n)
        elif tok == 2:
            stack.pop()
        elif tok == 3:
            ln, no = struct.unpack_from(">II", b, p)
            p += 8
            stack[-1][1].append((cstr(off_str + no).decode(), b[p : p + ln]))
            p += (ln + 3) & ~3
        elif tok == 9:
            return stack[0][2][0]


def tree(bootargs=BOOTARGS, splash=(SPLASH, SPLASH_SIZE), cells=(2, 2), extra_chosen=()):
    """A device tree as ABL passes it: /chosen/bootargs, reserved memory
    with the splash region (and others around it)."""
    rm_props = [("#address-cells", be32s(cells[0])), ("#size-cells", be32s(cells[1]))]
    rm_props.append(("ranges", b""))
    reg = be32s(splash[0] >> 32, splash[0] & 0xFFFFFFFF, 0, splash[1]) if splash else None
    rm = [
        node("hyp_region@80000000", [("reg", be32s(0, 0x80000000, 0, 0x600000)), ("no-map", b"")]),
        node("cont_splash_region_not@e0000000", [("reg", be32s(0, 0xE0000000, 0, 0x1000))]),
    ]
    if reg is not None:
        rm.append(
            node(
                "splash_region",
                [("reg", reg), ("label", b"cont_splash_region\0"), ("phandle", be32s(0x2E4))],
            )
        )
    rm.append(node("dfps_data_region@e9300000", [("reg", be32s(0, 0xE9300000, 0, 0x100000))]))
    chosen = [("stdout-path", b"serial0\0")]
    if bootargs is not None:
        chosen.append(("bootargs", bootargs + b"\0"))
    chosen += list(extra_chosen)
    return node(
        "",
        [
            ("#address-cells", be32s(2)),
            ("#size-cells", be32s(2)),
            ("model", b"Surface Duo 2\0"),
        ],
        [
            node("chosen", chosen),
            node("cpus", [("#address-cells", be32s(2))], [node("cpu@0", [("reg", be32s(0, 0))])]),
            node("reserved-memory", rm_props, rm),
            node("soc", [("ranges", b"")], [node("splash_region", [("reg", be32s(0, 1, 0, 1))])]),
        ],
    )


def stock_dtb():
    """Microsoft's device tree (the vendor_boot of 2023.501.541, its first
    DTB) when it is on this machine, else None."""
    files = images.ref_files()
    if not files:
        return None
    path = os.path.join(os.path.dirname(files["boot.img"]), "vendor_boot.img")
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        v = f.read()
    if v[:8] != b"VNDRBOOT":
        return None
    page_size, ramdisk = struct.unpack_from("<I", v, 12)[0], struct.unpack_from("<I", v, 24)[0]
    header = struct.unpack_from("<I", v, 2096)[0]
    dtb = v[
        (header + page_size - 1) // page_size * page_size
        + (ramdisk + page_size - 1) // page_size * page_size :
    ]
    (total,) = struct.unpack_from(">I", dtb, 4)
    return dtb[:total]


# --- the devices ------------------------------------------------------------------


class Clock:
    """The generic timer: every CNTVCT_EL0 read moves time on by step ticks
    (the menu only waits by reading it); stuck: it never moves."""

    def __init__(self, hz=HZ, step=HZ // 2000, stuck=False):
        self.freq, self.step, self.stuck = hz, step, stuck
        self.t = 1_000_000_000  # ticks since some earlier start
        self.t0 = self.t
        self.reads = 0

    def seconds(self):
        return (self.t - self.t0) / HZ

    def read(self):
        v = self.t
        self.reads += 1
        if not self.stuck:
            self.t += self.step
        return v


# The board's configuration of the pins, as Linux reads it.
VOLUP_REGS = {0x04: 0x10, 0x05: 0x10, 0x40: 0x00, 0x42: 0x00, 0x46: 0x80}
PON_REGS = {0x04: 0x01, 0x05: 0x09}


def default_map():
    m = {}
    for apid in range(0x1A0):
        if apid % 5 == 4:
            continue
        ppid = (apid * 37 + 0x105) & 0xFFF
        if ppid in (PPID_VOLUP, PPID_PON):
            ppid ^= 0x400
        m[apid] = 1 << 24 | ppid << 8 | (apid & 0xFF)
    m[APID_VOLUP] = 1 << 24 | PPID_VOLUP << 8 | 0x2A
    m[APID_PON] = 1 << 24 | PPID_PON << 8 | 0x11
    return m


class Pmic:
    """The arbiter and the keys. keys: [(seconds, "up" / "down" / "power",
    held)], held from the start when the first event is at 0. trouble:
    (APID, register) -> "timeout" or status error bits, from the nth read
    of that register on (after: n)."""

    def __init__(self, clock, keys=(), **kw):
        self.clock = clock
        self.keys = sorted(keys)
        self.version = kw.get("version", 0x50020000)
        self.features = kw.get("features", 0x1A0)
        self.map = kw.get("map", default_map())
        self.owner = kw.get("owner", {})
        self.regs = {
            APID_VOLUP: {**VOLUP_REGS, **kw.get("volup", {})},
            APID_PON: {**PON_REGS, **kw.get("pon", {})},
        }
        self.trouble = kw.get("trouble", {})
        self.after = kw.get("after", 0)
        self.reads = {}
        self.log = []
        self.wrong = []
        self.pending = {}
        self.commands = 0

    def held(self, key):
        state = False
        for t, k, h in self.keys:
            if k == key and t <= self.clock.seconds():
                state = h
        return state

    def value(self, apid, reg):
        if reg == 0x10 and apid == APID_VOLUP:
            return 0x50 | (0 if self.held("up") else 1)
        if reg == 0x10 and apid == APID_PON:
            return 0x05 | self.held("power") << 7 | self.held("down") << 6
        if reg not in self.regs[apid]:
            return self.bad("a register the model has not", hex(reg))
        return self.regs[apid][reg]

    def bad(self, *what):
        self.wrong.append(what)
        return 0

    def core_read(self, uc, off, size, _):
        if size != 4 or off % 4:
            return self.bad("core read", hex(off), size)
        self.log.append(("r", CORE + off))
        if off == 0:
            return self.version
        if off == 4:
            return self.features
        if 0x900 <= off < 0x1100:
            return self.map.get((off - 0x900) // 4, 0)
        return self.bad("core read", hex(off))

    def cnfg_read(self, uc, off, size, _):
        if size != 4 or off % 4 or not 0x700 <= off < 0x700 + 4 * 512:
            return self.bad("cnfg read", hex(off), size)
        self.log.append(("r", CNFG + off))
        return self.owner.get((off - 0x700) // 4, 0)

    def obs_read(self, uc, off, size, _):
        apid, reg = off >> 7, off & 0x7F
        if size != 4 or off % 4 or apid not in self.pending:
            return self.bad("observer read", hex(off), size)
        preg, polls = self.pending[apid]
        self.log.append(("r", OBSRVR + off))
        trouble = self.trouble.get((apid, preg), 0) if self.reads[(apid, preg)] > self.after else 0
        if reg == 0x08:
            self.pending[apid] = (preg, polls + 1)
            if trouble == "timeout" or polls < 2:
                return 0
            return 0x1 | trouble | 0xFFFFFFF0
        if reg == 0x18:
            return self.value(apid, preg) | 0xA5A5A500
        return self.bad("observer read", hex(off))

    def obs_write(self, uc, off, size, value, _):
        apid = off >> 7
        if size != 4 or off & 0x7F or apid not in (APID_VOLUP, APID_PON):
            self.bad("observer write", hex(off), size, hex(value))
            return
        if value & ~0x0FF0 != 1 << 27:
            self.bad("a command no read of one byte sends", hex(value))
        reg = value >> 4 & 0xFF
        self.log.append(("w", OBSRVR + off, value))
        self.commands += 1
        self.reads[(apid, reg)] = self.reads.get((apid, reg), 0) + 1
        self.pending[apid] = (reg, 0)

    def anywhere(self, name):
        def cb(uc, off, size, value, _):
            self.bad("%s write" % name, hex(off), size, hex(value))

        return cb


# --- one start ------------------------------------------------------------------


def uefi_image():
    f = bytearray(dbi.ZETA_STACK_SIZE)
    for i in range(0, len(f), 4096):
        f[i : i + 4] = struct.pack("<I", 0x14000000)
        f[i + 4 : i + 8] = struct.pack("<I", i)
    f[0x28:0x2C] = b"_FVH"
    return bytes(f)


UEFI = uefi_image()
KERNEL = images.kernel(1, size=0x6000)


def kernel_field(kernel=KERNEL, uefi=UEFI, **settings):
    return dbi.patch_kernel(kernel, uefi, "menu", menu=dbi.menu_settings(**settings))


class Run:
    """One start of a kernel field at IMAGE, entered at IMAGE with x0 = the
    device tree. end: "android" (IMAGE + 4), "uefi" (the UEFI's stack base),
    or what went wrong. snaps: seconds -> the frame at that time."""

    START = {
        0: DTB_AT,
        1: 0x1111_2222_3333_4444,
        2: 0x5555_6666_7777_8888,
        3: 0x9999_AAAA_BBBB_CCCC,
    }
    SP = 0x8F00_0000

    def __init__(
        self,
        field,
        dtb,
        keys=(),
        clock=None,
        x0=DTB_AT,
        snaps=(),
        track=False,
        frame_size=W * H * 4,
        **pmic,
    ):
        self.field, self.dtb = field, dtb
        self.clock = clock or Clock()
        self.pmic = Pmic(self.clock, keys, **pmic)
        klen = struct.unpack_from("<Q", field, 0x30)[0]
        self.menu = IMAGE + klen + dbi.ZETA_STACK_SIZE
        n = struct.unpack_from("<I", field, klen + dbi.ZETA_STACK_SIZE + 4)[0]  # the code's length
        self.stack = (self.menu + dbi.align(n, 16), self.menu + dbi.align(n, 16) + dbi.MENU_STACK)
        uc = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        uc.mem_map(IMAGE, page(len(field)))
        uc.mem_write(IMAGE, field)
        uc.mem_map(dbi.ZETA_STACK_BASE, page(dbi.ZETA_STACK_SIZE))
        uc.mem_map(DTB_AT, page(len(dtb) + 0x1000))
        uc.mem_write(DTB_AT, dtb)
        uc.mem_map(SPLASH, SPLASH_MAP)
        self.splash_before = bytes([0x5A]) * SPLASH_MAP
        uc.mem_write(SPLASH, self.splash_before)
        p = self.pmic
        uc.mmio_map(CORE, 0x2000, p.core_read, None, p.anywhere("core"), None)
        uc.mmio_map(CNFG, 0x26000, p.cnfg_read, None, p.anywhere("cnfg"), None)
        uc.mmio_map(OBSRVR, 0x100000, p.obs_read, None, p.obs_write, None)
        for r in range(31):
            uc.reg_write(getattr(A, "UC_ARM64_REG_X%d" % r), self.START.get(r, 0xDEAD_0000 + r))
        uc.reg_write(A.UC_ARM64_REG_X0, x0)
        uc.reg_write(A.UC_ARM64_REG_SP, self.SP)
        self.x0 = x0
        self.end = None
        self.writes = []
        self.snaps = dict.fromkeys(sorted(snaps))
        self.frame_size = frame_size
        self.uc = uc
        for where, at in (("android", IMAGE + 4), ("uefi", dbi.ZETA_STACK_BASE)):
            uc.hook_add(unicorn.UC_HOOK_CODE, self.stop, where, at, at)
        uc.hook_add(unicorn.UC_HOOK_INSN, self.mrs, None, 1, 0, A.UC_ARM64_INS_MRS)
        uc.hook_add(unicorn.UC_HOOK_MEM_WRITE, self.write, None, 0, SPLASH - 1)
        uc.hook_add(unicorn.UC_HOOK_MEM_WRITE, self.write, None, SPLASH + SPLASH_MAP, NEVER)
        self.drawn = []  # track: [time, stores, the parts of the frame they went to]
        if track:
            uc.hook_add(unicorn.UC_HOOK_MEM_WRITE, self.draw, None, SPLASH, SPLASH + SPLASH_MAP - 1)
        try:
            uc.emu_start(IMAGE, NEVER, count=600_000_000)
        except unicorn.UcError as e:
            if self.end is None:
                self.end = "fault: %s at 0x%x" % (e, uc.reg_read(A.UC_ARM64_REG_PC))
        if self.end is None:
            self.end = "no end (pc 0x%x)" % uc.reg_read(A.UC_ARM64_REG_PC)
        self.splash = bytes(uc.mem_read(SPLASH, SPLASH_MAP))
        self.dtb_after = bytes(uc.mem_read(DTB_AT, len(dtb)))
        self.memory = bytes(uc.mem_read(IMAGE, len(field)))
        self.copied = bytes(uc.mem_read(dbi.ZETA_STACK_BASE, dbi.ZETA_STACK_SIZE))
        # The emulator holds the guest's memory and its hooks hold this object:
        # a reference cycle Python's collector reaches only now and then, so a
        # suite of runs kept gigabytes alive. Free it before the next run.
        self.uc = None
        del uc
        gc.collect()

    def mrs(self, uc, reg, cp, _):
        key = (cp.op0, cp.op1, cp.crn, cp.crm, cp.op2)
        if key == (3, 3, 14, 0, 2):  # CNTVCT_EL0
            v = self.clock.read()
            for at, frame in self.snaps.items():
                if frame is None and self.clock.seconds() >= at:
                    self.snaps[at] = self.frame()
        elif key == (3, 3, 14, 0, 0):  # CNTFRQ_EL0
            v = self.clock.freq
        else:
            return False
        uc.reg_write(reg, v)
        return True

    def frame(self, uc=None):
        return bytes((uc or self.uc).mem_read(SPLASH, self.frame_size))

    def write(self, uc, access, address, size, value, _):
        if not (OBSRVR <= address < OBSRVR + 0x100000):
            self.writes.append((address, size, value))

    def draw(self, uc, access, address, size, value, _):
        t = self.clock.seconds()
        if not self.drawn or self.drawn[-1][0] != t:
            self.drawn.append([t, 0, set()])
        e = self.drawn[-1]
        e[1] += 1
        y, x = divmod(address - SPLASH, W * 4)
        e[2].add(part(x // 4, y))

    def stop(self, uc, address, size, where):
        if self.end is None:
            self.end = where
            self.seconds = self.clock.seconds()
            self.regs = [uc.reg_read(getattr(A, "UC_ARM64_REG_X%d" % r)) for r in range(4)]
            self.sp = uc.reg_read(A.UC_ARM64_REG_SP)
        uc.emu_stop()

    def drew(self):
        return self.splash != self.splash_before


def png(path, frame, w=1344, h=1892, stride=1344 * 4):
    """frame (XRGB8888) as an RGB PNG."""
    rows = []
    for y in range(h):
        row = frame[y * stride : y * stride + w * 4]
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows.append(b"\0" + bytes(rgb))

    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(b"".join(rows), 6)))
        f.write(chunk(b"IEND", b""))


def design(default=0, sel=None, status=None, bar=None):
    """What menu.c draws, 1344 x 1892 pixels 0xRRGGBB: make-art.py's model.
    default, sel: entries (sel None: the default); status: the line's
    pieces (art.status_pieces); bar: the countdown bar's accent width
    (None: no bar)."""
    return art.frame(ART, default, sel, status, bar).px


def pressed(sel, default=0):
    return design(default, sel, art.status_pieces("press"))


def starting(sel, default=0):
    return design(default, sel, art.status_pieces("go", sel))


def in_frame(px, w=W, h=H, fmt="xrgb8888", rot=0):
    """The rows of a w x h frame (fb_format fmt, fb_rotate rot) with the
    design px placed as menu.c places it: centred across, at the top (at the
    bottom when the frame is shorter), the background around it. A row is
    w pixels (the rest of the stride is not drawn)."""
    lw, lh = (h, w) if rot in (90, 270) else (w, h)
    ox = int((lw - W) / 2)  # C's division
    oy = 0 if lh >= H else lh - H
    bg = D["C_BG"]
    lo, hi = max(0, -ox), min(W, lw - ox)
    rows = []
    for y in range(lh):
        if 0 <= y - oy < H:
            row = px[(y - oy) * W + lo : (y - oy) * W + hi].tolist()
            rows.append([bg] * max(0, ox) + row + [bg] * max(0, lw - ox - W))
        else:
            rows.append([bg] * lw)
    if rot == 180:
        rows = [r[::-1] for r in rows[::-1]]
    elif rot == 90:  # the frame's (x, y) is the drawing's (y, w - 1 - x)
        rows = [list(c)[::-1] for c in zip(*rows)]
    elif rot == 270:  # the frame's (x, y) is the drawing's (h - 1 - y, x)
        rows = [list(c) for c in zip(*rows)][::-1]
    out = []
    for r in rows:
        b = bytearray(array.array("I", r).tobytes())
        if fmt in ("xbgr8888", "bgr888"):
            b[0::4], b[2::4] = b[2::4], b[0::4]
        if fmt in ("rgb888", "bgr888"):
            c = bytearray(3 * len(r))
            c[0::3], c[1::3], c[2::3] = b[0::4], b[1::4], b[2::4]
            b = c
        out.append(bytes(b))
    return out


def accent(frame, e):
    """The countdown bar's solid accent pixels on its middle row, on card e."""
    y = D["CARD_TOP"] + e * D["CARD_STEP"] + D["BAR_Y0"] + D["BAR_ROWS"] // 2
    row = array.array("I", frame[y * W * 4 : (y + 1) * W * 4])
    cols = row[D["BAR_X0"] : D["BAR_X0"] + D["BAR_COLS"]]
    return sum(1 for c in cols if c & 0xFFFFFF == D["C_ACCENT"])


def box(e, top, end, x0=None, x1=None):
    y = D["CARD_TOP"] + e * D["CARD_STEP"]
    return (
        D["CARD_X0"] if x0 is None else x0,
        y + top,
        D["CARD_X1"] if x1 is None else x1,
        y + end,
    )


# The parts of the frame a store can go to (the first that holds it).
PARTS = [("bar%d" % e, box(e, D["BAR_Y0"], D["BAR_Y0"] + D["BAR_ROWS"], D["BAR_X0"],
          D["BAR_X0"] + D["BAR_COLS"])) for e in range(3)]  # fmt: skip
PARTS += [("card%d" % e, box(e, D["CARD_BOX_TOP"], D["CARD_BOX_END"])) for e in range(3)]
PARTS += [("status", (D["STATUS_X0"], D["STATUS_Y0"], D["STATUS_X1"], D["STATUS_Y1"]))]


def part(x, y):
    for name, (x0, y0, x1, y1) in PARTS:
        if x0 <= x < x1 and y0 <= y < y1:
            return name
    return "elsewhere"


def shots(name, frame):
    d = os.environ.get("OPENDUO_MENU_SHOTS")
    if d and frame is not None:
        os.makedirs(d, exist_ok=True)
        png(os.path.join(d, name + ".png"), frame)


@unittest.skipIf(unicorn is None, "no unicorn emulator (pip install unicorn)")
class Menu(unittest.TestCase):
    DTB = fdt(tree())

    def start(self, keys=(), field=None, dtb=None, **kw):
        return Run(field or kernel_field(), dtb or self.DTB, keys, **kw)

    def check(self, r, want, drawn=True, recovery=False, frames=1):
        """The run ended as want, and wrote only what it may."""
        self.assertEqual(r.end, want)
        self.assertEqual(r.pmic.wrong, [])
        token_at = DTB_AT + r.dtb.index(TOKEN) if TOKEN in r.dtb else None
        stack = [a for a, s, v in r.writes if r.stack[0] <= a < r.stack[1]]
        for a, size, v in r.writes:
            if r.stack[0] <= a and a + size <= r.stack[1]:
                continue
            if recovery and token_at <= a and a + size <= token_at + len(TOKEN):
                self.assertEqual(v, int.from_bytes(b" " * size, "little"))
                continue
            if want == "uefi" and dbi.ZETA_STACK_BASE <= a < dbi.ZETA_STACK_BASE + len(UEFI):
                continue
            self.fail("a write to 0x%x (%d bytes)" % (a, size))
        if stack:
            self.assertGreater(min(stack), r.stack[0] + 0x1000, "the stack is too small")
        # the image itself: only the stack changed
        lo, hi = r.stack[0] - IMAGE, r.stack[1] - IMAGE
        self.assertEqual(r.memory[:lo], r.field[:lo])
        self.assertEqual(r.memory[hi:], r.field[hi:])
        if recovery:
            at = r.dtb.index(TOKEN)
            self.assertEqual(r.dtb_after, r.dtb[:at] + b" " * len(TOKEN) + r.dtb[at + len(TOKEN) :])
        else:
            self.assertEqual(r.dtb_after, r.dtb)
        if want == "android":
            self.assertEqual(r.regs, [r.x0] + [Run.START[n] for n in (1, 2, 3)])
            self.assertEqual(r.sp, Run.SP)
            self.assertEqual(r.copied, bytes(dbi.ZETA_STACK_SIZE))
        elif want == "uefi":
            self.assertEqual(r.copied, UEFI)
            self.assertEqual(r.regs[:2], [IMAGE + 0xA0, IMAGE + 0xA0])
        self.assertEqual(r.drew(), drawn)
        frame_end = 1344 * 4 * 1892 * frames
        self.assertEqual(r.splash[frame_end:], r.splash_before[frame_end:])
        # the device writes: read commands, one per transaction
        for kind, a, *v in r.pmic.log:
            self.assertTrue(
                CORE <= a < CORE + 0x1100
                or CNFG + 0x700 <= a < CNFG + 0x700 + 4 * 512
                or OBSRVR + 0x80 * APID_VOLUP <= a < OBSRVR + 0x80 * APID_VOLUP + 0x80
                or OBSRVR + 0x80 * APID_PON <= a < OBSRVR + 0x80 * APID_PON + 0x80,
                hex(a),
            )

    def shows(self, frame, px, w=W, h=H, stride=W * 4, fmt="xrgb8888", rot=0):
        """frame (the splash region from the frame's start) is the design
        px, placed in a w x h frame as menu.c places it; the rest of every
        row's stride is not drawn."""
        bpp = 3 if fmt in ("rgb888", "bgr888") else 4
        if (w, h, stride, fmt, rot) == (W, H, W * 4, "xrgb8888", 0):
            if frame[: W * H * 4] == px.tobytes():
                return
        want = in_frame(px, w, h, fmt, rot)
        got = [frame[y * stride : y * stride + w * bpp] for y in range(h)]
        bad = [y for y in range(h) if got[y] != want[y]]
        if bad:
            y = bad[0]
            xs = [
                x
                for x in range(w)
                if got[y][x * bpp : x * bpp + bpp] != want[y][x * bpp : x * bpp + bpp]
            ]
            self.fail(
                "%d rows differ (%d-%d); row %d at x %d-%d"
                % (len(bad), y, bad[-1], y, xs[0], xs[-1])
            )
        if stride > w * bpp:
            pad = {frame[y * stride + w * bpp : (y + 1) * stride] for y in range(h)}
            self.assertEqual(pad, {bytes([0x5A]) * (stride - w * bpp)})

    def counting(self, frame, at, default=0, timeout=3):
        """frame is the countdown's at `at` seconds: default highlighted, the
        line "Starting <default> in N s", the bar's accent as long as the
        time left (to a step of the bar, 50 ms, behind)."""
        left = timeout - at
        secs = -(-left // 1)
        n = accent(frame, default)
        for width in range(max(0, n - 4), min(D["BAR_LEN"], n + 4) + 1):
            want = design(default, status=art.status_pieces("in", (default, int(secs))), bar=width)
            if frame[: W * H * 4] == want.tobytes():
                break
        else:
            self.shows(
                frame, design(default, status=art.status_pieces("in", (default, int(secs))), bar=n)
            )
            self.fail("not the countdown's frame")
        full = D["BAR_LEN"] * left / timeout
        self.assertTrue(
            full - 3 <= width <= full + D["BAR_LEN"] * 0.08 / timeout + 3, (width, full)
        )

    # -- no key, Power, the volume keys

    def test_no_key_counts_down_to_the_default(self):
        r = self.start(snaps=(0.05, 1.5, 2.5))
        self.check(r, "uefi")
        self.assertTrue(3.0 <= r.seconds < 3.2, r.seconds)
        for at in (0.05, 1.5, 2.5):
            self.counting(r.snaps[at], at)
        self.shows(r.splash, starting(0))
        shots("menu-1-start", r.snaps[0.05])
        shots("menu-2-countdown-half-way", r.snaps[1.5])
        shots("menu-3-starting-openduo", r.splash[: W * H * 4])
        r = self.start(field=kernel_field(default="android", timeout=5), snaps=(0.05, 2.5))
        self.check(r, "android")
        self.assertTrue(5.0 <= r.seconds < 5.2, r.seconds)
        for at in (0.05, 2.5):
            self.counting(r.snaps[at], at, default=1, timeout=5)
        self.shows(r.splash, starting(1, default=1))
        shots("menu-8-android-the-default", r.snaps[0.05])

    def test_power_starts_the_highlighted_entry_at_once(self):
        r = self.start([(0.5, "power", True), (0.7, "power", False)])
        self.check(r, "uefi")
        self.assertTrue(0.5 <= r.seconds < 0.6, r.seconds)
        r = self.start([(0.5, "power", True)], field=kernel_field(default="android"))
        self.check(r, "android")
        self.assertTrue(0.5 <= r.seconds < 0.6, r.seconds)

    def test_volume_down_and_power_start_android(self):
        keys = [(0.5, "down", True), (0.6, "down", False), (1.0, "power", True)]
        r = self.start(keys, snaps=(0.8,))
        self.check(r, "android")
        self.assertTrue(1.0 <= r.seconds < 1.1, r.seconds)
        self.shows(r.snaps[0.8], pressed(1))
        self.shows(r.splash, starting(1))
        shots("menu-4-android-highlighted", r.snaps[0.8])
        shots("menu-4b-starting-android", r.splash[: W * H * 4])

    def test_android_recovery_blanks_the_token(self):
        keys = [(0.5, "down", True), (0.6, "down", False), (0.8, "down", True)]
        keys += [(0.9, "down", False), (1.2, "power", True)]
        r = self.start(keys, snaps=(1.1,))
        self.check(r, "android", recovery=True)
        self.shows(r.snaps[1.1], pressed(2))
        self.shows(r.splash, starting(2))
        shots("menu-5-recovery-highlighted", r.snaps[1.1])
        shots("menu-6-starting-recovery", r.splash[: W * H * 4])
        # Volume Up from the first entry goes round to the last
        r = self.start([(0.5, "up", True), (0.6, "up", False), (1.0, "power", True)])
        self.check(r, "android", recovery=True)

    def test_a_token_twice_is_blanked_twice(self):
        args = BOOTARGS + b" " + TOKEN
        dtb = fdt(tree(bootargs=args))
        r = Run(kernel_field(), dtb, [(0.5, "up", True), (0.6, "up", False), (0.9, "power", True)])
        self.assertEqual(r.end, "android")
        self.assertEqual(r.dtb_after, dtb.replace(TOKEN, b" " * len(TOKEN)))

    def test_abl_recovery_starts_android_at_once(self):
        """No token: ABL started recovery itself (Volume Up in its warning)."""
        for args in (BOOTARGS.replace(TOKEN, b""), b"console=ttyMSM0", b""):
            dtb = fdt(tree(bootargs=args))
            r = Run(kernel_field(), dtb, [(0.0, "up", True)])
            self.assertEqual(r.end, "android")
            self.assertEqual(r.pmic.log, [])  # no key read, nothing drawn
            self.assertFalse(r.drew())
            self.assertEqual(r.dtb_after, dtb)
            self.assertEqual(r.regs, [DTB_AT] + [Run.START[n] for n in (1, 2, 3)])
        # a token that is not the whole word still counts (init's substring search)
        dtb = fdt(tree(bootargs=b"x" + TOKEN + b"0"))
        r = Run(kernel_field(), dtb, [(0.5, "power", True)])
        self.assertEqual(r.end, "uefi")

    # -- keys held when the menu appears, the countdown stopped, the long wait

    def test_keys_held_at_the_start_count_only_once_released(self):
        # Power held from the warning, released at 1 s: the countdown goes on
        r = self.start([(0.0, "power", True), (1.0, "power", False)])
        self.check(r, "uefi")
        self.assertTrue(3.0 <= r.seconds < 3.2, r.seconds)
        # released, then pressed again: that press starts the entry
        r = self.start([(0.0, "power", True), (1.0, "power", False), (1.5, "power", True)])
        self.check(r, "uefi")
        self.assertTrue(1.5 <= r.seconds < 1.6, r.seconds)
        # Volume Down held from the start: no move, no stop, until released
        keys = [(0.0, "down", True), (2.0, "down", False)]
        r = self.start(keys, field=kernel_field(timeout=4))
        self.check(r, "uefi")
        self.assertTrue(4.0 <= r.seconds < 4.2, r.seconds)
        # and every key held, released, then Volume Down + Power
        keys = [(0.0, k, True) for k in ("up", "down", "power")]
        keys += [(0.4, k, False) for k in ("up", "down", "power")]
        keys += [(0.6, "down", True), (0.7, "down", False), (0.9, "power", True)]
        r = self.start(keys)
        self.check(r, "android")

    def test_only_what_changes_is_drawn_again(self):
        """The first frame draws everything; then the countdown only its bar
        (20 times a second) and, when the number changes, its line; a move
        the two cards; the start the line."""
        keys = [(1.2, "down", True), (1.3, "down", False), (1.6, "power", True)]
        r = self.start(keys, track=True)
        self.check(r, "android")
        first, *rest = r.drawn
        self.assertEqual(first[2], {p for p, _ in PARTS} | {"elsewhere"})
        self.assertGreaterEqual(first[1], W * H // 4)  # every pixel: 16 bytes a store at most
        steps = [d for d in rest if d[0] < 1.2]
        for d in steps:
            self.assertLessEqual(d[2], {"bar0", "status"})
        self.assertEqual(len([d for d in steps if "status" in d[2]]), 1)  # 3 -> 2
        self.assertTrue(22 <= len([d for d in steps if "bar0" in d[2]]) <= 25)  # 20 a second
        self.assertLess(max(d[1] for d in steps if "status" not in d[2]), 3000)
        self.assertLess(max(d[1] for d in steps), 30000)
        (move,) = [d for d in rest if 1.2 <= d[0] < 1.6]
        self.assertEqual(move[2], {"card0", "bar0", "card1", "bar1", "status"})
        (go,) = [d for d in rest if d[0] >= 1.6]
        self.assertEqual(go[2], {"status"})

    def test_a_bounce_is_no_press(self):
        # held for one sample (10 ms) only
        r = self.start([(0.5, "power", True), (0.505, "power", False)])
        self.check(r, "uefi")
        self.assertTrue(3.0 <= r.seconds < 3.2, r.seconds)

    def test_a_volume_key_stops_the_countdown_and_the_long_wait_ends(self):
        keys = [(0.5, "down", True), (0.6, "down", False)]
        r = self.start(keys, snaps=(4.0,))
        self.check(r, "uefi")  # the default, not the highlighted Android
        self.assertTrue(60.5 <= r.seconds < 60.8, r.seconds)
        self.shows(r.snaps[4.0], pressed(1))
        self.shows(r.splash, starting(0))  # the highlight back on the default
        # down and up again: the default highlighted, the countdown stopped
        back = [(0.5, "down", True), (0.6, "down", False), (0.8, "up", True), (0.9, "up", False)]
        r = self.start(back, field=kernel_field(fallback=5), snaps=(1.5,))
        self.check(r, "uefi")
        self.assertTrue(5.8 <= r.seconds < 6.1, r.seconds)
        self.shows(r.snaps[1.5], pressed(0))
        shots("menu-7-countdown-stopped", r.snaps[1.5])
        # every press starts the wait again
        keys += [(30.0, "down", True), (30.1, "down", False)]
        r = self.start(keys, field=kernel_field(default="android"))
        self.check(r, "android")
        self.assertTrue(90.0 <= r.seconds < 90.3, r.seconds)
        r = self.start([(0.5, "up", True), (0.6, "up", False)], field=kernel_field(fallback=5))
        self.check(r, "uefi")
        self.assertTrue(5.5 <= r.seconds < 5.8, r.seconds)

    def test_ten_minutes_at_most(self):
        keys = []
        for i in range(25):
            keys += [(i * 30.0 + 0.5, "down", True), (i * 30.0 + 0.6, "down", False)]
        r = self.start(keys, clock=Clock(step=HZ // 200))
        self.check(r, "uefi")
        self.assertTrue(599 <= r.seconds < 602, r.seconds)

    # -- every failure: the default, nothing drawn

    def failures(self):
        m = default_map()
        no_volup = dict(m)
        no_volup[APID_VOLUP] = 0
        no_pon = dict(m)
        no_pon[APID_PON] = 0
        yield "version 3", {"version": 0x30000000}
        yield "version 7", {"version": 0x70000000}
        yield "too many APIDs", {"features": 513}
        yield "no Volume Up APID", {"map": no_volup}
        yield "no PON APID", {"map": no_pon}
        yield "the PON's APID past the count", {"features": APID_PON}
        for apid, reg in (
            (APID_VOLUP, 0x04),
            (APID_VOLUP, 0x10),
            (APID_PON, 0x05),
            (APID_PON, 0x10),
        ):
            yield "timeout %x" % reg, {"trouble": {(apid, reg): "timeout"}}
            for bits in (0x2, 0x4, 0x8):
                yield "error %x %x" % (reg, bits), {"trouble": {(apid, reg): bits}}
        yield "not a GPIO", {"volup": {0x04: 0x11}}
        yield "unknown subtype", {"volup": {0x05: 0x02}}
        yield "an output", {"volup": {0x40: 0x01}}  # LV subtype 0x10: direction in bits 1:0
        yield "a pull-down", {"volup": {0x42: 0x05}}
        yield "disabled", {"volup": {0x46: 0x00}}
        yield "another PON", {"pon": {0x05: 0x08}}

    def test_every_arbiter_or_pin_failure_starts_the_default_drawing_nothing(self):
        for name, kw in self.failures():
            for default, want in (("openduo", "uefi"), ("android", "android")):
                with self.subTest(name, default=default):
                    r = self.start(
                        [(0.3, "power", True)], field=kernel_field(default=default), **kw
                    )
                    self.check(r, want, drawn=False)
                    self.assertLess(r.seconds, 0.3)
        # one timeout costs at most 0x40000 status reads
        r = self.start(trouble={(APID_PON, 0x10): "timeout"})
        self.assertEqual(r.end, "uefi")
        self.assertLess(
            len([e for e in r.pmic.log if e[1] == OBSRVR + 0x80 * APID_PON + 8]), 0x40010
        )

    def test_a_failure_in_the_menu_starts_the_default_at_once(self):
        for default, want in (("openduo", "uefi"), ("android", "android")):
            r = self.start(
                [(0.5, "down", True), (0.6, "down", False)],
                field=kernel_field(default=default),
                trouble={(APID_PON, 0x10): 0x4},
                after=50,
            )
            self.check(r, want, drawn=True)
            self.assertTrue(0.3 < r.seconds < 0.8, r.seconds)

    def bad_trees(self):
        good = self.DTB
        yield "no magic", b"\0" * 4 + good[4:]
        yield "version 16", good[:20] + be32s(16) + good[24:]
        yield "totalsize too big", good[:4] + be32s(0x900000) + good[8:]
        yield "struct past the end", good[:8] + be32s(len(good) + 4) + good[12:]
        yield "struct size past the end", good[:36] + be32s(len(good)) + good[40:]
        yield "strings past the end", good[:32] + be32s(len(good)) + good[36:]
        at = good.index(b"Surface Duo 2\0") - 12  # the "model" property's token
        yield "an unknown token", good[:at] + be32s(7) + good[at + 4 :]
        (size_st,) = struct.unpack_from(">I", good, 36)
        yield "struct cut short", good[:36] + be32s(size_st - 8) + good[40:]
        yield "an END_NODE too many", good.replace(be32s(2, 9), be32s(2, 2))
        yield "no splash_region", fdt(tree(splash=None))
        yield "address cells 1", fdt(tree(cells=(1, 2)))
        yield "size cells 1", fdt(tree(cells=(2, 1)))
        yield "no bootargs", fdt(tree(bootargs=None))
        yield "bootargs twice", fdt(tree(extra_chosen=[("bootargs", b"x\0")]))
        t = tree()
        t[2][2][2].append(node("splash_region@e2000000", [("reg", be32s(0, 0xE2000000, 0, 0x100))]))
        yield "two splash regions", fdt(t)
        t = tree()
        t[2][0][1][1] = ("bootargs", BOOTARGS)  # not NUL-terminated
        yield "bootargs without NUL", fdt(t)
        t = tree()
        for p in t[2][2][2]:
            if p[0] == "splash_region":
                p[1][0] = ("reg", be32s(0, SPLASH, 0))
        yield "a 12-byte reg", fdt(t)
        yield "splash at 0", fdt(tree(splash=(0, SPLASH_SIZE)))
        yield "splash too small for the frame", fdt(tree(splash=(SPLASH, 1344 * 4 * 1891)))
        yield "splash over the device tree", fdt(tree(splash=(DTB_AT - 0x1000, 0x2000)))
        yield "splash over the image", fdt(tree(splash=(IMAGE + 0x1000, 0x2300000)))
        yield "splash beyond 64 GiB", fdt(tree(splash=(0x1000000000 + SPLASH, SPLASH_SIZE)))
        yield "splash not 8-byte aligned", fdt(tree(splash=(SPLASH + 4, SPLASH_SIZE)))

    def test_every_device_tree_failure_starts_the_default_drawing_nothing(self):
        for name, dtb in self.bad_trees():
            for default, want in (("openduo", "uefi"), ("android", "android")):
                with self.subTest(name, default=default):
                    r = Run(kernel_field(default=default), dtb, [(0.3, "power", True)])
                    self.assertEqual(r.end, want)
                    self.assertFalse(r.drew())
                    self.assertEqual(r.dtb_after, dtb)
                    self.assertEqual(r.pmic.log, [])  # before any key read
                    if want == "android":
                        self.assertEqual(r.regs, [DTB_AT] + [Run.START[n] for n in (1, 2, 3)])

    def test_a_device_tree_not_8_byte_aligned_or_inside_the_image(self):
        dtb = bytes(4) + self.DTB
        r = Run(kernel_field(), dtb, x0=DTB_AT + 4)
        self.assertEqual((r.end, r.drew()), ("uefi", False))
        field = kernel_field(default="android")
        for x0 in (IMAGE, IMAGE + len(field) - 8):
            r = Run(field, self.DTB, x0=x0)
            self.assertEqual((r.end, r.drew(), r.writes), ("android", False, []))
            self.assertEqual(r.regs, [x0] + [Run.START[n] for n in (1, 2, 3)])
            self.assertEqual(r.sp, Run.SP)

    def test_a_stuck_timer_starts_the_default_drawing_nothing(self):
        r = self.start(clock=Clock(stuck=True), field=kernel_field(default="android"))
        self.check(r, "android", drawn=False)

    def test_a_counter_frequency_of_0_means_19_2_mhz(self):
        r = self.start(clock=Clock(hz=0))
        self.check(r, "uefi")
        self.assertTrue(3.0 <= r.seconds < 3.2, r.seconds)

    def test_settings_menu_c_refuses_start_the_default_drawing_nothing(self):
        base = kernel_field(default="android")
        at = struct.unpack_from("<Q", base, 0x30)[0] + dbi.ZETA_STACK_SIZE + dbi.MENU_CONFIG
        for word, value in (
            (0, 3),
            (0, 2),  # mode 2: not the menu's
            (10, 0),  # hold: unused by the menu, but checked
            (10, 121),
            (2, 0),
            (2, 61),
            (3, 4),
            (5, 639),
            (7, 1344 * 4 - 4),
            (7, 5378),
            (8, 4),
            (9, 4),
            (4, 4),
        ):
            field = bytearray(base)
            struct.pack_into("<I", field, at + 4 * word, value)
            with self.subTest(word=word, value=value):
                r = Run(bytes(field), self.DTB, [(0.3, "power", True)])
                self.assertEqual((r.end, r.drew(), r.pmic.log), ("android", False, []))

    # -- the stock device tree, the formats, the turned drawings

    def test_microsofts_device_tree(self):
        stock = stock_dtb()
        if stock is None:
            self.skipTest("Microsoft's vendor_boot.img is not on this machine")
        t = parse_fdt(stock)
        for n in t[2]:
            if n[0] == "chosen":
                n[1][:] = [(k, v) for k, v in n[1] if k != "bootargs"] + [
                    ("bootargs", BOOTARGS + b"\0")
                ]
        dtb = fdt(t)
        self.assertGreater(len(dtb), 100_000)
        keys = [(0.5, "down", True), (0.6, "down", False), (0.9, "power", True)]
        r = Run(kernel_field(), dtb, keys)
        self.assertEqual(r.end, "android")
        self.assertTrue(r.drew())
        self.assertEqual(r.dtb_after, dtb)

    def test_other_formats_sizes_and_turns(self):
        keys = [(0.3, "down", True), (0.4, "down", False), (0.6, "power", True)]
        want = pressed(1)
        for kw in (
            {"fb_format": "xbgr8888"},
            {"fb_format": "rgb888", "fb_stride": 1344 * 3},
            {"fb_format": "bgr888", "fb_stride": 1344 * 3 + 4},
            {"fb_rotate": 90},
            {"fb_rotate": 180},
            {"fb_rotate": 270},
            {"fb_width": 1440, "fb_height": 2000, "fb_stride": 1440 * 4 + 64},  # wider and taller
            {"fb_width": 1080, "fb_height": 1920, "fb_stride": 1080 * 4},  # narrower: cut
            {"fb_width": 1344, "fb_height": 1600, "fb_stride": 1344 * 4},  # shorter: the bottom
            {"fb_width": 1346, "fb_height": 1892, "fb_stride": 1346 * 4},  # an odd offset
        ):
            with self.subTest(**kw):
                s = dbi.menu_settings(**kw)
                size = s["fb_stride"] * s["fb_height"]
                r = self.start(keys, field=kernel_field(**kw), snaps=(0.5,), frame_size=size)
                self.assertEqual((r.end, r.pmic.wrong), ("android", []))
                place = {"w": s["fb_width"], "h": s["fb_height"], "stride": s["fb_stride"]}
                place.update(fmt=s["fb_format"], rot=s["fb_rotate"])
                self.shows(r.snaps[0.5], want, **place)
                self.assertEqual(r.splash[size:], r.splash_before[size:])
                if s["fb_rotate"]:
                    shots("menu-rotate-%d" % s["fb_rotate"], r.snaps[0.5])


@unittest.skipIf(unicorn is None, "no unicorn emulator (pip install unicorn)")
class MenuRealKernel(unittest.TestCase):
    """Microsoft's 2023.501.541 kernel and the WOA Project's UEFI, when they
    are on this machine (test_dualboot_image.ref_files)."""

    def test_each_way(self):
        files = images.ref_files()
        if not files:
            self.skipTest("Microsoft's boot.img and the WOA zips are not on this machine")
        with open(files["boot.img"], "rb") as f:
            kernel = dbi.unpack_boot(f.read())["kernel"]
        uefi, _ = dbi.read_fd(files[images.FD_ZIP])
        field = dbi.patch_kernel(kernel, uefi, "menu")
        dtb = fdt(tree())
        r = Run(field, dtb)
        self.assertEqual(r.end, "uefi")
        self.assertEqual(r.copied, uefi)
        keys = [(0.5, "down", True), (0.6, "down", False), (1.0, "power", True)]
        r = Run(field, dtb, keys)
        self.assertEqual(r.end, "android")
        self.assertEqual(r.regs, [DTB_AT] + [Run.START[n] for n in (1, 2, 3)])
        lo = r.stack[0] - IMAGE
        self.assertEqual(r.memory[:lo], field[:lo])


# docs/hardware/dual-boot.md: the menu image made from Microsoft's
# 2023.501.541 boot.img with the default settings, the one tested on a Surface
# Duo 2. A change to menu.c changes it: build it, then change this and the
# doc together.
MENU_2023_501_541 = "e606ff566dd552db1eb22caea22f71a20d6be9a2e429c51f45e8053c242ece57"


class MenuAgainstWoa(unittest.TestCase):
    """The menu image against the WOA Project's own dual-boot image for
    2023.501.541: the same boot image but the head at 0x40-0x57 and the menu
    after the UEFI."""

    def test_only_the_head_and_the_tail_differ(self):
        files = images.ref_files()
        if not files:
            self.skipTest("Microsoft's boot.img and the WOA zips are not on this machine")
        import zipfile

        with open(files["boot.img"], "rb") as f:
            boot = f.read()
        uefi, _ = dbi.read_fd(files[images.FD_ZIP])
        with zipfile.ZipFile(files[images.DUAL_ZIP]) as z:
            (name,) = [n for n in z.namelist() if n.endswith(".img")]
            want = dbi.unpack_boot(z.read(name))
        ours = dbi.build(boot, uefi)
        self.assertEqual(dbi.sha256(ours), MENU_2023_501_541)
        got = dbi.unpack_boot(ours)
        for key in ("ramdisk", "os_version", "cmdline"):
            self.assertEqual(got[key], want[key], key)
        k, w = got["kernel"], want["kernel"]
        self.assertEqual(k[:0x40], w[:0x40])
        self.assertEqual(k[0x40:0x58], dbi.MENU_HEAD)
        self.assertEqual(k[0x58 : len(w)], w[0x58:])
        self.assertEqual(k[len(w) :], dbi.menu_tail(dbi.menu_settings()))


class Settings(unittest.TestCase):
    """duo2-dualboot-image's side: the settings it writes and reads back."""

    def test_round_trip_and_refusals(self):
        k = images.kernel(1)
        for kw in (
            {},
            {"default": "android", "timeout": 60, "fallback": 600},
            {"fb_format": "bgr888", "fb_stride": 1344 * 3 + 4, "fb_rotate": 270},
            {"fb_offset": 0x9B3400},
        ):
            s = dbi.menu_settings(**kw)
            field = dbi.patch_kernel(k, images.fd(), "menu", menu=s)
            self.assertEqual(dbi.selector_of(field), ("menu", s))
            # menu.c reads the words in this order (struct config)
            at = len(k) + dbi.ZETA_STACK_SIZE
            self.assertEqual(field[at + 8 : at + 16], b"ODMENU01")
            w = struct.unpack_from("<16I", field, at + dbi.MENU_CONFIG)
            self.assertEqual(w[0], 1)
            self.assertEqual(w[2:4], (s["timeout"], s["fallback"]))
            self.assertEqual(
                w[4:8], (s["fb_offset"], s["fb_width"], s["fb_height"], s["fb_stride"])
            )
            self.assertEqual(w[10], dbi.MENU_HOLD)
            # anything else after the UEFI is not this menu
            bad = bytearray(field)
            bad[at + 0x200] ^= 1
            self.assertIsNone(dbi.selector_of(bytes(bad)))
            bad = bytearray(field)
            bad[-1] = 1  # the stack is zeros
            self.assertIsNone(dbi.selector_of(bytes(bad)))
            bad = bytearray(field)
            struct.pack_into("<I", bad, at + dbi.MENU_CONFIG + 40, 16)  # another hold
            self.assertIsNone(dbi.selector_of(bytes(bad)))
        for kw, msg in (
            ({"default": "windows"}, "openduo or android"),
            ({"timeout": 0}, "1-60"),
            ({"fallback": 601}, "5-600"),
            ({"fb_width": 4097}, "640-4096"),
            ({"fb_stride": 1344 * 4 - 4}, "5376-65536"),
            ({"fb_stride": 5378}, "multiple of 4"),
            ({"fb_offset": 4}, "multiple of 4"),
            ({"fb_format": "rgb565"}, "one of"),
            ({"fb_rotate": 45}, "0, 90, 180 or 270"),
            ({"colour": 1}, "no menu setting"),
        ):
            with self.assertRaisesRegex(dbi.DualBootError, msg):
                dbi.menu_settings(**kw)

    def test_the_command(self):
        import tempfile as tf
        import zipfile

        with tf.TemporaryDirectory() as t:
            boot = os.path.join(t, "boot.img")
            with open(boot, "wb") as f:
                f.write(images.boot_image(images.kernel(1)))
            z = os.path.join(t, "fd.zip")
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("d/UefiPlatZetaNoSb.bin", images.fd())
            out = os.path.join(t, "dual.img")

            def run(*args):  # a made-up FD: --any-fd
                return subprocess.run(
                    ["python3", "-I", TOOL, "--any-fd", *args], capture_output=True, text=True
                )

            r = run("--boot", boot, "--fd", z, "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("the choice: the boot menu after the bootloader's warning", r.stdout)
            self.assertIn("no key -> OpenDuo after 3 s", r.stdout)
            self.assertIn("then OpenDuo after 60 s without Power", r.stdout)
            self.assertIn("1344 x 1892, stride 5376 bytes, xrgb8888, rotate 0", r.stdout)
            r = run("--info", out)
            self.assertIn("a dual-boot image: the boot menu", r.stdout)
            r = run(
                "--boot", boot, "--fd", z, "--out", out, "--menu-default", "android",
                "--menu-timeout", "5", "--menu-fb-format", "rgb888",
            )  # fmt: skip
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("no key -> Android after 5 s", r.stdout)
            self.assertIn("stride 4032 bytes, rgb888", r.stdout)
            os.unlink(out)
            for args, rc, msg in (
                (("--select", "hinge", "--menu-timeout", "5"), 2, "go with the boot menu"),
                (("--select", "hinge", "--menu-default", "android"), 2, "go with the boot menu"),
                (("--select", "hinge", "--menu-fb-width", "1000"), 2, "go with the boot menu"),
                (("--menu-timeout", "61"), 1, "not in 1-60"),
            ):
                r = run("--boot", boot, "--fd", z, "--out", out, *args)
                self.assertEqual(r.returncode, rc, args)
                self.assertIn(msg, r.stderr)
                self.assertFalse(os.path.exists(out))


class Build(unittest.TestCase):
    def test_the_tools_menu_is_a_build_of_menu_c(self):
        try:
            version = build_menu.clang_version()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("no %s" % build_menu.CLANG)
        with open(TOOL) as f:
            text = f.read()
        _, block, _ = build_menu.split_tool(text)
        recorded = re.search(r"compiled by (.*): \d+ bytes", block).group(1)
        if version != recorded:
            self.skipTest("%s, not %s" % (version, recorded))
        blob = dbi.menu_blob()
        self.assertEqual(build_menu.compile_menu(), blob)
        self.assertEqual(build_menu.blob_in(block), blob)

    def test_art_is_make_art_py_s_output(self):
        why = art.can_make()
        if why:
            self.skipTest(why)
        _, text, _ = art.build(art.FONTS)
        with open(art.ART_H) as f:
            self.assertEqual(text, f.read())

    def test_art_h_s_table(self):
        with open(art.ART_H) as f:
            blob = art.art_bytes(f.read())
        self.assertEqual(blob[:4], b"ODA1")
        self.assertEqual(D["ART_BYTES"], len(blob))
        self.assertEqual(len(ART.sprites), len(art.SPRITES))
        for name in ("ART_PALETTE", "ART_KNOTS", "ART_HOLES", "ART_BAR"):
            self.assertEqual(D[name] % 4, 0, name)  # menu.c reads them as words
        for s in ART.sprites:
            self.assertEqual(s.off % 4, 0)
            self.assertTrue(0 < s.w <= W and 0 < s.h <= H)

    def test_no_fp_or_simd_register_and_no_system_register_write(self):
        tool = shutil.which("llvm-objdump-18") or shutil.which("llvm-objdump")
        if not tool:
            self.skipTest("no llvm-objdump")
        try:
            obj = build_menu.compile_object()
        except (OSError, subprocess.CalledProcessError, build_menu.BuildError):
            self.skipTest("no %s" % build_menu.CLANG)
        with tempfile.NamedTemporaryFile(suffix=".o") as f:
            f.write(obj)
            f.flush()
            out = subprocess.run(
                [tool, "-d", "--no-show-raw-insn", f.name], capture_output=True, text=True
            ).stdout
        lines = [re.match(r"\s*[0-9a-f]+:[^\t]*\t(.*)$", ln) for ln in out.splitlines()]
        code = [m.group(1) for m in lines if m and not m.group(1).startswith(".")]
        self.assertGreater(len(code), 1000)
        fp = re.compile(r"(^|[\s,\[{])([qdshb]\d+|v\d+\.)\b")
        self.assertEqual([c for c in code if fp.search(c)], [])
        writes = ("msr", "sys", "dc", "ic", "tlbi")
        self.assertEqual([c for c in code if c.startswith(writes)], [])
        mrs = sorted({c.split(",")[1].strip() for c in code if c.startswith("mrs")})
        self.assertEqual(mrs, ["CNTFRQ_EL0", "CNTVCT_EL0"])


if __name__ == "__main__":
    unittest.main()
