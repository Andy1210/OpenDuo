"""scripts/duo2-dualboot-image: python3 -m unittest discover -s tests (from
scripts/).

The patch is checked on made-up kernels (both branch slots, no branch, the
PE/COFF header an arm64 Image has) and, when the files are on this machine,
on Microsoft's 2023.501.541 boot.img: with --select hinge the image must be
the WOA Project's own prebuilt dual-boot image byte for byte, the proof of
the port (OPENDUO_TEST_DUALBOOT_REF: a directory with boot.img and the two
WOA zips; else the main checkout's firmware/ota-2023.501.541/img/boot.img and
firmware/uefi/2611.01/). The hinge test runs in an emulator in
test_dualboot_hinge.py, the boot menu in test_dualboot_menu.py."""

import importlib.machinery
import importlib.util
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "duo2-dualboot-image")


def load(path):
    loader = importlib.machinery.SourceFileLoader("duo2_dualboot_image", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


dbi = load(TOOL)

FD_ZIP = (
    "Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.FD.for.making.your.own.Dual.Boot.Image.zip"
)
DUAL_ZIP = "Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.Dual.Boot.zip"


NOP = struct.pack("<I", 0xD503201F)


def pe_header(k, text=0x1000, sections=2):
    """What arm64's efi-header.S puts at 0x40 of an Image (Microsoft's 5.4
    kernel: two sections, .text from 0x1000): "PE\\0\\0", the COFF header,
    a 0xa0-byte optional header (SizeOfHeaders = .text's offset), the
    section table, then nop up to .text."""
    struct.pack_into("<4sHHIIIHH", k, 0x40, b"PE\0\0", 0xAA64, sections, 0, 0, 0, 0xA0, 0x206)
    opt = 0x58
    k[opt : opt + 0xA0] = bytes(0xA0)
    struct.pack_into("<HBB", k, opt, 0x20B, 2, 20)
    struct.pack_into("<I", k, opt + 60, text)
    table = opt + 0xA0
    for i in range(sections):
        name = b".text" if i == 0 else b".data%d" % i
        raw = text if i == 0 else len(k) + 0x1000 * i
        struct.pack_into("<8sIIII", k, table + 40 * i, name, 0x800, raw, 0x800, raw)
        k[table + 40 * i + 24 : table + 40 * i + 40] = bytes(16)
    end = table + 40 * sections
    k[end:text] = NOP * ((text - end) // 4)


def kernel(slot, size=0x2000, branch=0x400, pe=True):
    """A made-up arm64 kernel Image: its branch ("b +branch*4") in slot 0 or
    1 (slot 1 as an EFI-stub kernel: "MZ" first), the magic at 0x38, the
    PE/COFF header at 0x40 with nop padding up to .text at 0x1000."""
    k = bytearray(size)
    for i in range(size):
        k[i] = (i * 7 + 3) & 0xFF
    b = struct.pack("<I", 0x14000000 | branch)
    if slot == 0:
        k[0:4], k[4:8] = b, bytes(4)
    elif slot == 1:
        k[0:4], k[4:8] = b"MZ\x00\x91", b
    else:
        k[0:8] = b"MZ\x00\x91\x00\x00\x00\x00"
    k[0x38:0x3C] = b"ARM\x64"
    k[0x3C:0x40] = b"\x40\x00\x00\x00"
    if pe:
        pe_header(k)
    # the kernel's own data must not look like a firmware volume
    return bytes(k).replace(b"_FVH", b"_FVX")


def fd():
    """A made-up FD of the size the shell code copies."""
    f = bytearray(dbi.ZETA_STACK_SIZE)
    f[0x28:0x2C] = b"_FVH"
    f[-4:] = b"END!"
    return bytes(f)


def boot_image(k, ramdisk=b"ramdisk" * 300, osv=0x1600018A, cmdline=b""):
    return dbi.pack_boot(k, ramdisk, osv, cmdline)


def ref_files():
    d = os.environ.get("OPENDUO_TEST_DUALBOOT_REF")
    if d:
        files = {n: os.path.join(d, n) for n in ("boot.img", FD_ZIP, DUAL_ZIP)}
    else:
        common = subprocess.run(
            ["git", "-C", HERE, "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        root = os.path.dirname(common) if common else ""
        files = {
            "boot.img": os.path.join(root, "firmware/ota-2023.501.541/img/boot.img"),
            FD_ZIP: os.path.join(root, "firmware/uefi/2611.01", FD_ZIP),
            DUAL_ZIP: os.path.join(root, "firmware/uefi/2611.01", DUAL_ZIP),
        }
    return files if all(os.path.isfile(p) for p in files.values()) else None


class Patch(unittest.TestCase):
    def test_branch_in_slot_1_is_kept(self):
        k = kernel(1)
        out = dbi.patch_kernel(k, fd(), "hinge", "android")
        self.assertEqual(out[0:4], b"\x10\x00\x00\x14")  # b #0x40
        self.assertEqual(out[4:8], k[4:8])
        self.assertEqual(len(out), len(k) + dbi.ZETA_STACK_SIZE)
        self.assertEqual(out[len(k) :], fd())

    def test_branch_in_slot_0_moves_to_slot_1_one_instruction_shorter(self):
        k = kernel(0, branch=0x400)
        out = dbi.patch_kernel(k, fd(), "hinge", "android")
        self.assertEqual(out[0:4], b"\x10\x00\x00\x14")
        self.assertEqual(struct.unpack_from("<I", out, 4)[0], 0x14000000 | 0x3FF)
        # the same target: slot 0 + 0x400 instructions = slot 1 + 0x3ff
        self.assertEqual(0 + 0x400 * 4, 4 + 0x3FF * 4)

    def test_no_branch_is_the_woa_error(self):
        with self.assertRaises(dbi.DualBootError) as e:
            dbi.patch_kernel(kernel(None, pe=False), fd(), "hinge", "android")
        self.assertIn(
            "Branch instruction not found within first two instruction slots", str(e.exception)
        )

    def test_header_words(self):
        k = kernel(1, size=0x12340)
        for select in ("hinge", "menu"):
            out = dbi.patch_kernel(k, fd(), select, "openduo")
            base, size, length = struct.unpack_from("<QQQ", out, 0x20)
            self.assertEqual((base, size, length), (0x9FC41000, 0x2BF000, 0x12340))
            # Program.cs's bytes, written out
            self.assertEqual(out[0x20:0x28], bytes([0, 0x10, 0xC4, 0x9F, 0, 0, 0, 0]))
            self.assertEqual(out[0x28:0x30], bytes([0, 0xF0, 0x2B, 0, 0, 0, 0, 0]))
            self.assertEqual(out[0x38:0x3C], b"ARM\x64")  # the magic is left alone
            # nothing else of the kernel changes
            changed = [i for i in range(len(k)) if out[i] != k[i]]
            self.assertTrue(all(i < 0x38 or 0x40 <= i < 0xA0 for i in changed), changed[:20])
            self.assertEqual(out[0x58:0xA0], dbi.ZETA_SHELL_CODE[0x18:])  # WOA's copy and start
            self.assertEqual(out[len(k) : len(k) + len(fd())], fd())


class Mapping(unittest.TestCase):
    """The shell code's one conditional branch, decoded by hand (and by a
    real disassembler when one is on this machine)."""

    @staticmethod
    def decode(word, at):
        """cbz / cbnz (32-bit register) and b: (mnemonic, register, target)."""
        if word >> 24 in (0x34, 0x35):
            imm19 = (word >> 5) & 0x7FFFF
            if imm19 & 0x40000:
                imm19 -= 0x80000
            return ("cbz" if word >> 24 == 0x34 else "cbnz", "w%d" % (word & 31), at + imm19 * 4)
        if word >> 26 == 0x05:
            imm26 = word & 0x3FFFFFF
            if imm26 & 0x2000000:
                imm26 -= 0x4000000
            return ("b", None, at + imm26 * 4)
        return (hex(word), None, None)

    def shim(self, open_boots):
        out = dbi.patch_kernel(kernel(1), fd(), "hinge", open_boots)
        return out, [struct.unpack_from("<I", out, a)[0] for a in (0x50, 0x54)]

    def test_openduo_mapping_is_program_cs_byte_for_byte(self):
        out, _ = self.shim("openduo")
        self.assertEqual(out[0x40:0xA0], dbi.ZETA_SHELL_CODE)
        self.assertEqual(
            self.decode(struct.unpack_from("<I", out, 0x50)[0], 0x50), ("cbz", "w5", 0x58)
        )

    def test_android_mapping_flips_the_branch_and_nothing_else(self):
        o, _ = self.shim("openduo")
        a, words = self.shim("android")
        self.assertEqual([i for i in range(len(a)) if a[i] != o[i]], [0x53])
        self.assertEqual((o[0x53], a[0x53]), (0x34, 0x35))
        # 0x50: the hall bit set (closed) -> 0x58, the UEFI's copy and start
        self.assertEqual(self.decode(words[0], 0x50), ("cbnz", "w5", 0x58))
        # 0x54: the bit clear (open) -> 0x4, Android's own branch
        self.assertEqual(self.decode(words[1], 0x54), ("b", None, 0x4))
        self.assertEqual(struct.unpack_from("<I", a, 0x58)[0], 0x10FFFD44)  # adr x4, 0x0

    def test_mapping_is_read_back(self):
        for m in ("openduo", "android"):
            self.assertEqual(dbi.selector_of(self.shim(m)[0]), ("hinge", m))
        self.assertIsNone(dbi.selector_of(kernel(1)))

    def test_a_real_disassembler_agrees(self):
        mc = next(
            (
                shutil.which(n)
                for n in ("llvm-mc", "llvm-mc-18", "llvm-mc-19", "llvm-mc-20")
                if shutil.which(n)
            ),
            None,
        )
        if not mc:
            self.skipTest("no llvm-mc on this machine")
        for m, want in (("openduo", "cbz\tw5, #8"), ("android", "cbnz\tw5, #8")):
            out, _ = self.shim(m)
            text = " ".join("0x%02x" % b for b in out[0x50:0x58])
            r = subprocess.run(
                [mc, "--disassemble", "-triple=aarch64"], input=text, capture_output=True, text=True
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = [
                x.strip()
                for x in r.stdout.splitlines()
                if x.strip() and not x.strip().startswith(".")
            ]
            self.assertEqual(lines, [want, "b\t#-80"], r.stdout)


class BootImage(unittest.TestCase):
    def test_v3_round_trip(self):
        img = boot_image(kernel(1, size=5000), ramdisk=b"r" * 4097, cmdline=b"console=ttyMSM0")
        self.assertEqual(len(img), 4096 + 8192 + 8192)
        b = dbi.unpack_boot(img)
        self.assertEqual(len(b["kernel"]), 5000)
        self.assertEqual(b["ramdisk"], b"r" * 4097)
        self.assertEqual(b["os_version"], 0x1600018A)
        self.assertEqual(b["cmdline"], b"console=ttyMSM0")
        self.assertEqual(
            dbi.pack_boot(b["kernel"], b["ramdisk"], b["os_version"], b["cmdline"]), img
        )
        # the header as mkbootimg writes it
        self.assertEqual(img[:8], b"ANDROID!")
        self.assertEqual(struct.unpack_from("<4I", img, 8), (5000, 4097, 0x1600018A, 1580))
        self.assertEqual(img[24:40], bytes(16))
        self.assertEqual(struct.unpack_from("<I", img, 40)[0], 3)
        self.assertEqual(img[1580:4096], bytes(4096 - 1580))

    def test_a_partition_dump_is_read_up_to_the_image(self):
        img = boot_image(kernel(1))
        b = dbi.unpack_boot(img + b"\xa5" * 100000)
        self.assertEqual(
            dbi.pack_boot(b["kernel"], b["ramdisk"], b["os_version"], b["cmdline"]), img
        )

    def test_other_versions_and_short_files_are_refused(self):
        img = bytearray(boot_image(kernel(1)))
        with self.assertRaisesRegex(dbi.DualBootError, "cut short"):
            dbi.unpack_boot(bytes(img[:6000]))
        for n in (8, 20, 44, 1580, 4095):  # shorter than the header: no struct.error
            with self.assertRaisesRegex(dbi.DualBootError, "cut short: %d bytes" % n):
                dbi.unpack_boot(bytes(img[:n]))
        img[40:44] = struct.pack("<I", 2)
        with self.assertRaisesRegex(dbi.DualBootError, "header version 2"):
            dbi.unpack_boot(bytes(img))
        with self.assertRaisesRegex(dbi.DualBootError, "not an Android boot image"):
            dbi.unpack_boot(b"\0" * 8192)
        with self.assertRaisesRegex(dbi.DualBootError, "not an Android boot image"):
            dbi.unpack_boot(b"AND")

    def test_os_version_text(self):
        self.assertEqual(dbi.os_version_text(0x1600018A), "Android 11.0.0, patch level 2024-10")

    def test_build_is_deterministic_and_keeps_the_ramdisk(self):
        img = boot_image(kernel(1, size=9000), ramdisk=b"initramfs" * 1000)
        a = dbi.build(img, fd(), "hinge")
        self.assertEqual(a, dbi.build(img, fd(), "hinge"))
        b = dbi.unpack_boot(a)
        self.assertEqual(b["ramdisk"], b"initramfs" * 1000)
        self.assertEqual(len(b["kernel"]), 9000 + dbi.ZETA_STACK_SIZE)
        self.assertEqual(dbi.selector_of(b["kernel"]), ("hinge", "openduo"))
        # the boot menu (the default): after the UEFI, with its stack
        img = boot_image(kernel(1, size=9008), ramdisk=b"initramfs" * 1000)
        tail = dbi.align(len(dbi.menu_blob()), 16) + dbi.MENU_STACK
        for menu in (None, dbi.menu_settings(default="android", timeout=5)):
            a = dbi.build(img, fd(), "menu", None, menu)
            self.assertEqual(a, dbi.build(img, fd(), "menu", None, menu))
            b = dbi.unpack_boot(a)
            self.assertEqual(b["ramdisk"], b"initramfs" * 1000)
            self.assertEqual(len(b["kernel"]), 9008 + dbi.ZETA_STACK_SIZE + tail)
            self.assertEqual(b["kernel"][9008 : 9008 + dbi.ZETA_STACK_SIZE], fd())
            self.assertEqual(dbi.selector_of(b["kernel"]), ("menu", menu or dbi.menu_settings()))
        self.assertEqual(dbi.build(img, fd()), dbi.build(img, fd(), "menu"))

    def test_refusals(self):
        img = boot_image(kernel(1))
        for select in ("menu", "hinge"):
            hybrid = dbi.build(img, fd(), select)
            for again in ("menu", "hinge"):
                with self.assertRaisesRegex(dbi.DualBootError, "dual-boot image already"):
                    dbi.build(hybrid, fd(), again)
        with self.assertRaisesRegex(dbi.DualBootError, "goes with --select hinge"):
            dbi.build(img, fd(), "menu", "android")
        with self.assertRaisesRegex(dbi.DualBootError, "do not go with --select hinge"):
            dbi.build(img, fd(), "hinge", None, dbi.menu_settings())
        for bad in ("auto", "none"):
            with self.assertRaisesRegex(dbi.DualBootError, "menu or hinge, not"):
                dbi.build(img, fd(), bad)
        with self.assertRaisesRegex(dbi.DualBootError, "not a multiple of 16"):
            dbi.build(boot_image(kernel(1, size=0x2004)), fd())
        with self.assertRaisesRegex(dbi.DualBootError, "openduo or android"):
            dbi.build(img, fd(), "hinge", "closed")
        uefi = bytearray(kernel(1, size=0x3000))
        uefi[0x1098:0x109C] = b"_FVH"  # where the WOA UEFI-only image has it
        with self.assertRaisesRegex(dbi.DualBootError, "holds a UEFI"):
            dbi.build(boot_image(bytes(uefi)), fd())
        nomagic = bytearray(kernel(1))
        nomagic[0x38:0x3C] = b"\0\0\0\0"
        with self.assertRaisesRegex(dbi.DualBootError, "not an arm64 kernel"):
            dbi.build(boot_image(bytes(nomagic)), fd())
        with self.assertRaisesRegex(dbi.DualBootError, "copies exactly"):
            dbi.build(img, fd()[:-4096])
        with self.assertRaisesRegex(dbi.DualBootError, "no firmware volume"):
            dbi.build(img, bytes(dbi.ZETA_STACK_SIZE))


def gpt_head(attrs, sector=4096, count=128, extra=()):
    """The start of a disk: a protective MBR, a GPT header and its entries."""
    esize = 128
    entries = bytearray(count * esize)
    names = [("xbl_a", 0)] + [("boot_" + s, a) for s, a in attrs.items()] + list(extra)
    for i, (name, attr) in enumerate(names):
        e = bytearray(esize)
        e[0:16] = bytes(range(1, 17))
        e[16:32] = bytes([i + 1]) * 16
        struct.pack_into("<QQQ", e, 32, 10 + i * 100, 10 + i * 100 + 99, attr)
        e[56 : 56 + len(name) * 2] = name.encode("utf-16-le")
        entries[i * esize : (i + 1) * esize] = e
    hdr = bytearray(92)
    hdr[0:8] = b"EFI PART"
    struct.pack_into("<II", hdr, 8, 0x10000, 92)
    struct.pack_into("<QQQQ", hdr, 24, 1, 1000, 6, 900)
    struct.pack_into("<QII", hdr, 72, 2, count, esize)
    struct.pack_into("<I", hdr, 88, zlib.crc32(entries))
    struct.pack_into("<I", hdr, 16, zlib.crc32(hdr))
    head = bytearray(sector * 6)
    head[sector : sector + 92] = hdr
    head[2 * sector : 2 * sector + len(entries)] = entries
    return bytes(head)


ACTIVE = 1 << 50 | 1 << 54 | 3 << 51  # active, successful, tries 3
INACTIVE = 1 << 54


class Slot(unittest.TestCase):
    def test_active_slot(self):
        self.assertEqual(dbi.active_slot(gpt_head({"a": ACTIVE, "b": INACTIVE}))[0], "a")
        slot, bits = dbi.active_slot(gpt_head({"a": INACTIVE, "b": ACTIVE}))
        self.assertEqual(slot, "b")
        self.assertEqual(
            bits["b"], {"active": True, "successful": True, "unbootable": False, "tries": 3}
        )

    def test_512_byte_sectors(self):
        self.assertEqual(dbi.active_slot(gpt_head({"a": ACTIVE, "b": 0}, sector=512))[0], "a")

    def test_both_or_neither_active_is_refused(self):
        for a, b, word in ((ACTIVE, ACTIVE, "both"), (0, 0, "neither")):
            with self.assertRaisesRegex(dbi.DualBootError, word):
                dbi.active_slot(gpt_head({"a": a, "b": b}))

    def test_a_damaged_read_is_refused(self):
        head = bytearray(gpt_head({"a": ACTIVE, "b": 0}))
        head[8192 + 60] ^= 1  # an entry's name
        with self.assertRaisesRegex(dbi.DualBootError, "checksum"):
            dbi.active_slot(bytes(head))
        with self.assertRaisesRegex(dbi.DualBootError, "were read"):
            dbi.active_slot(gpt_head({"a": ACTIVE, "b": 0})[: 4096 * 4])

    def test_a_disk_without_boot_partitions(self):
        with self.assertRaisesRegex(dbi.DualBootError, "no boot_a and no boot_b"):
            dbi.active_slot(gpt_head({}))


class Command(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)

    def path(self, name, data=None):
        p = os.path.join(self.t, name)
        if data is not None:
            with open(p, "wb") as f:
                f.write(data)
        return p

    def run_tool(self, *args):
        return subprocess.run(["python3", "-I", TOOL, *args], capture_output=True, text=True)

    def fd_zip(self, name="fd.zip", data=None):
        z = self.path(name)
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
            f.writestr("dir/", "")
            f.writestr("dir/UefiPlatZetaNoSb.bin", fd() if data is None else data)
        return z

    def test_build_from_the_zip_and_info(self):
        boot = self.path("boot_a.img", boot_image(kernel(1)) + b"\0" * 8192)
        z = self.fd_zip()
        out = self.path("dual.img")
        r = self.run_tool("--boot", boot, "--fd", z, "--out", out, "--any-fd")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, "rb") as f:
            data = f.read()
        self.assertIn("%s  %s" % (dbi.sha256(data), out), r.stdout)
        self.assertIn("the choice: the boot menu after the bootloader's warning", r.stdout)
        self.assertIn("NOT the FD OpenDuo pins (--any-fd)", r.stdout)
        r = self.run_tool("--info", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("a dual-boot image: the boot menu", r.stdout)
        hinge = "the WOA Project's hinge test: hall bit "
        for args, text in (
            ((), "OPEN -> OpenDuo (the UEFI), CLOSED -> Android"),
            (("--open-boots", "android"), "OPEN -> Android, CLOSED -> OpenDuo"),
        ):
            out2 = self.path("woa.img")
            r = self.run_tool(
                "--boot", boot, "--fd", z, "--out", out2, "--any-fd", "--select", "hinge", *args
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("the choice: " + hinge + text, r.stdout)
            self.assertIn("a check of the port, not a choice", r.stdout)
            r = self.run_tool("--info", out2)
            self.assertIn("a dual-boot image: " + hinge + text, r.stdout)
        out3 = self.path("no.img")
        for args, msg in (
            (("--open-boots", "android"), "--open-boots goes with --select hinge"),
            (("--select", "menu", "--open-boots", "openduo"), "--open-boots goes with"),
            (("--select", "hinge", "--menu-timeout", "5"), "go with the boot menu"),
            (("--select", "hinge", "--menu-fb-width", "1000"), "go with the boot menu"),
            (("--select", "auto"), "invalid choice"),
        ):
            r = self.run_tool("--boot", boot, "--fd", z, "--out", out3, "--any-fd", *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn(msg, r.stderr, args)
            self.assertFalse(os.path.exists(out3))
        text = " ".join(self.run_tool("--help").stdout.split())  # argparse wraps it
        self.assertIn("checks the port; does not choose on a Surface Duo 2", text)
        self.assertIn("--menu-fb-width PX for another firmware's framebuffer", text)

    def test_only_the_pinned_fd_without_any_fd(self):
        boot = self.path("boot.img", boot_image(kernel(1)))
        out = self.path("dual.img")
        for z in (self.fd_zip(), self.path("fd.bin", fd())):
            r = self.run_tool("--boot", boot, "--fd", z, "--out", out)
            self.assertEqual(r.returncode, 1)
            self.assertIn("not the one OpenDuo pins", r.stderr)
            self.assertIn(next(iter(dbi.KNOWN_FD)), r.stderr)
            self.assertIn("--any-fd builds from it anyway", r.stderr)
            self.assertFalse(os.path.exists(out))

    def test_the_fds_size_is_checked_before_it_is_read(self):
        boot = self.path("boot.img", boot_image(kernel(1)))
        out = self.path("dual.img")
        big = self.fd_zip("big.zip", bytes(64 << 20))  # 64 MiB of zeros, a small zip
        r = self.run_tool("--boot", boot, "--fd", big, "--out", out, "--any-fd")
        self.assertEqual(r.returncode, 1)
        self.assertIn("dir/UefiPlatZetaNoSb.bin in %s is %d bytes" % (big, 64 << 20), r.stderr)
        self.assertIn("copies exactly 2879488", r.stderr)
        short = self.path("short.bin", fd()[:-4096])
        r = self.run_tool("--boot", boot, "--fd", short, "--out", out, "--any-fd")
        self.assertEqual(r.returncode, 1)
        self.assertIn("%s is %d bytes" % (short, len(fd()) - 4096), r.stderr)
        self.assertFalse(os.path.exists(out))
        with zipfile.ZipFile(big) as zf:
            self.assertGreater(zf.infolist()[1].file_size, zf.infolist()[1].compress_size * 100)

    def test_short_files_give_a_clean_error(self):
        z = self.fd_zip()
        out = self.path("dual.img")
        for n in (0, 8, 30, 1000, 4095):
            data = (b"ANDROID!" + bytes(4096))[:n]
            short = self.path("short%d.img" % n, data)
            for args in (
                ("--info", short),
                ("--boot", short, "--fd", z, "--out", out, "--any-fd"),
            ):
                r = self.run_tool(*args)
                self.assertEqual(r.returncode, 1, (n, args))
                self.assertNotIn("Traceback", r.stderr)
                self.assertTrue(
                    "cut short" in r.stderr or "not an Android boot image" in r.stderr, r.stderr
                )
        head = self.path("head.bin", bytes(4096) + b"EFI PART" + bytes(8))
        r = self.run_tool("--active-slot", head)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("no GPT header", r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_errors_write_nothing(self):
        boot = self.path("boot.img", boot_image(kernel(None)))
        f = self.path("fd.bin", fd())
        out = self.path("dual.img")
        r = self.run_tool("--boot", boot, "--fd", f, "--out", out, "--any-fd")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Invalid Kernel Image", r.stderr)
        self.assertFalse(os.path.exists(out))
        self.assertEqual([n for n in os.listdir(self.t) if n.startswith(".")], [])
        r = self.run_tool("--boot", boot, "--fd", f, "--out", boot)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("must not be one of the inputs", r.stderr)

    def test_active_slot(self):
        head = self.path("gpt-sde-head.bin", gpt_head({"a": INACTIVE, "b": ACTIVE}))
        r = self.run_tool("--active-slot", head)
        self.assertEqual((r.returncode, r.stdout), (0, "b\n"), r.stderr)
        self.assertIn("boot_b: active, successful, tries left 3", r.stderr)

    def test_kind_of_a_boot_partitions_start(self):
        """The installer's question for each slot (dd bs=4096 count=17)."""
        pad = bytes(1 << 20)  # a partition dump goes on past the image
        android = boot_image(kernel(1, size=0x3000))
        v2 = bytearray(android)  # another header version is still Android's
        struct.pack_into("<I", v2, 40, 2)
        gz = bytearray(android)  # so is a kernel that is not a plain arm64 Image
        gz[4096:4100] = b"\x1f\x8b\x08\x00"
        uefi = bytearray(kernel(1, size=0x3000))
        uefi[0x1098:0x109C] = b"_FVH"
        for data, want in (
            (android, "android"),
            (bytes(v2), "android"),
            (bytes(gz), "android"),
            (dbi.build(android, fd()), "dualboot"),
            (dbi.build(android, fd(), "hinge"), "dualboot"),
            (boot_image(bytes(uefi)), "uefi"),
            (bytes(64 << 10), "other"),
        ):
            head = (data + pad)[: dbi.HEAD_SIZE]
            self.assertEqual(dbi.head_kind(head), want)
            r = self.run_tool("--kind", self.path("head.bin", head))
            self.assertEqual((r.returncode, r.stdout), (0, want + "\n"), r.stderr)
            # a whole partition dump: the same answer
            r = self.run_tool("--kind", self.path("whole.img", data + pad))
            self.assertEqual((r.returncode, r.stdout), (0, want + "\n"), r.stderr)
        # a read cut short is no answer (never "other", never "android")
        short = self.path("short.bin", (android + pad)[: dbi.HEAD_SIZE - 1])
        r = self.run_tool("--kind", short)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("the start of a boot partition is read as 69632", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class AgainstWoa(unittest.TestCase):
    """The proof of the port: with --select hinge, the WOA Project's prebuilt
    dual-boot image for 2023.501.541 is what this tool builds (open: the
    UEFI), byte for byte."""

    def setUp(self):
        files = ref_files()
        if not files:
            self.skipTest("Microsoft's boot.img and the WOA zips are not on this machine")
        with open(files["boot.img"], "rb") as f:
            self.boot = f.read()
        self.fd, _ = dbi.read_fd(files[FD_ZIP])
        with zipfile.ZipFile(files[DUAL_ZIP]) as z:
            (name,) = [n for n in z.namelist() if n.endswith(".img")]
            self.want = z.read(name)

    def test_identical_to_the_woa_prebuilt_image(self):
        want = self.want
        self.assertIn(dbi.sha256(self.fd), dbi.KNOWN_FD)
        ours = dbi.build(self.boot, self.fd, "hinge", "openduo")
        self.assertEqual(dbi.sha256(ours), dbi.sha256(want))
        swapped = dbi.build(self.boot, self.fd, "hinge", "android")
        at = 4096 + 0x53  # the kernel starts at 4096: the hinge branch's top byte
        self.assertEqual(len(swapped), len(want))
        self.assertEqual((want[at], swapped[at]), (0x34, 0x35))
        self.assertEqual(swapped[:at] + swapped[at + 1 :], want[:at] + want[at + 1 :])


if __name__ == "__main__":
    unittest.main()
