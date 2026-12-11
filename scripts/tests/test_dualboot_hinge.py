"""The WOA Project's hinge test as duo2-dualboot-image --select hinge writes
it (a check of the port: tests/test_dualboot_image.py compares the image
with the WOA Project's prebuilt one byte for byte), run in an emulator: the
kernel entered at its first instruction as the bootloader enters it, the
TLMM word with the hall sensor's bit as a device.

Per case it checks where the code goes (Android's own first branch, the
kernel's +0x4, with x0-x3 and sp as the bootloader left them and memory
untouched, or the UEFI's stack base with the UEFI copied there and the
registers the WOA Project's code sets), and that the one device access is
the read of the hall bit.

Needs the unicorn emulator (pip install unicorn); without it the tests are
skipped. From scripts/:
    python3 -m unittest tests.test_dualboot_hinge
"""

import gc
import importlib.machinery
import importlib.util
import os
import struct
import unittest

try:
    import unicorn
    from unicorn import arm64_const as A
except ImportError:
    unicorn = None

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "duo2-dualboot-image")


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


dbi = load("duo2_dualboot_image", TOOL)
images = load("test_dualboot_image_helpers", os.path.join(HERE, "test_dualboot_image.py"))

TLMM = 0x0F100000  # the hinge test's hall bit: 0x0F100004 bit 0
LOAD = 0x80000000  # where the bootloader put the kernel (any 2 MiB boundary)
NEVER = 0xFFFF_FFFF_FFFF_F000
DTB = 0x83E00000


def page(n):
    return (n + 0xFFF) & ~0xFFF


def uefi_image():
    """A made-up UEFI of the size the WOA code copies."""
    f = bytearray(dbi.ZETA_STACK_SIZE)
    for i in range(0, len(f), 4096):
        f[i : i + 4] = struct.pack("<I", 0x14000000)  # b . (never run)
        f[i + 4 : i + 8] = struct.pack("<I", i)
    f[0x28:0x2C] = b"_FVH"
    return bytes(f)


class Run:
    """One start: the image's kernel at LOAD, entered at LOAD with the
    bootloader's registers; it ends at LOAD + 4 (Android) or at the UEFI's
    stack base, or anywhere else (a fault, the step limit)."""

    START = {0: DTB, 1: 0x1111_2222_3333_4444, 2: 0x5555_6666_7777_8888, 3: 0x9999_AAAA_BBBB_CCCC}
    SP = 0x8F00_0000

    def __init__(self, kernel, uefi, open_boots, hall, limit=8_000_000):
        self.image = dbi.patch_kernel(kernel, uefi, "hinge", open_boots)
        self.hall = hall
        self.log = []
        uc = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        uc.mem_map(LOAD, page(len(self.image)))
        uc.mem_write(LOAD, self.image)
        uc.mem_map(dbi.ZETA_STACK_BASE, page(dbi.ZETA_STACK_SIZE))
        uc.mmio_map(TLMM, 0x1000, self.tlmm_read, None, self.tlmm_write, None)
        for n in range(31):
            uc.reg_write(getattr(A, "UC_ARM64_REG_X%d" % n), self.START.get(n, 0xDEAD_0000 + n))
        uc.reg_write(A.UC_ARM64_REG_SP, self.SP)
        self.end = None
        for where, at in (("android", LOAD + 4), ("uefi", dbi.ZETA_STACK_BASE)):
            uc.hook_add(unicorn.UC_HOOK_CODE, self.stop, where, at, at)
        try:
            uc.emu_start(LOAD, NEVER, count=limit)
        except unicorn.UcError as e:
            if self.end is None:
                self.end = "fault: %s at 0x%x" % (e, uc.reg_read(A.UC_ARM64_REG_PC))
        if self.end is None:
            self.end = "no end in %d steps (pc 0x%x)" % (limit, uc.reg_read(A.UC_ARM64_REG_PC))
        self.memory = bytes(uc.mem_read(LOAD, len(self.image)))
        self.copied = bytes(uc.mem_read(dbi.ZETA_STACK_BASE, dbi.ZETA_STACK_SIZE))
        # The emulator holds the guest's memory and its hooks hold this object:
        # a reference cycle Python's collector reaches only now and then, so a
        # suite of runs kept gigabytes alive. Free it before the next run.
        del uc
        gc.collect()

    def tlmm_read(self, uc, offset, size, data):
        v = (0xFFFFFFFE | self.hall) if offset == 4 and size == 4 else 0
        self.log.append(("r", TLMM + offset, size, v))
        return v

    def tlmm_write(self, uc, offset, size, value, data):
        self.log.append(("w", TLMM + offset, size, value))

    def stop(self, uc, address, size, where):
        if self.end is None:
            self.end = where
            self.regs = [uc.reg_read(getattr(A, "UC_ARM64_REG_X%d" % n)) for n in range(4)]
            self.sp = uc.reg_read(A.UC_ARM64_REG_SP)
        uc.emu_stop()


@unittest.skipIf(unicorn is None, "no unicorn emulator (pip install unicorn)")
class Hinge(unittest.TestCase):
    def check(self, kernel, uefi):
        for open_boots, hall, want in (
            ("openduo", 0, "uefi"),
            ("openduo", 1, "android"),
            ("android", 0, "android"),
            ("android", 1, "uefi"),
        ):
            r = Run(kernel, uefi, open_boots, hall)
            with self.subTest(open_boots=open_boots, hall=hall):
                self.assertEqual(r.end, want)
                # one read of the hall bit (only bit 0 counts), nothing else
                self.assertEqual(r.log, [("r", TLMM + 4, 4, 0xFFFFFFFE | hall)])
                self.assertEqual(r.memory, r.image, "the image was written")
                if want == "android":
                    self.assertEqual(r.regs, [Run.START[n] for n in range(4)])
                    self.assertEqual(r.sp, Run.SP)
                    self.assertEqual(r.copied, bytes(dbi.ZETA_STACK_SIZE))
                else:
                    self.assertEqual(r.copied, uefi, "the UEFI was not copied")
                    self.assertEqual(r.regs[:2], [LOAD + 0xA0, LOAD + 0xA0])  # adr x0 / x1, 0xa0

    def test_the_hall_bit_chooses(self):
        self.check(images.kernel(1, size=0x6000), uefi_image())

    def test_microsofts_kernel(self):
        """Microsoft's 2023.501.541 kernel and the WOA Project's UEFI, when they
        are on this machine (see test_dualboot_image.ref_files)."""
        files = images.ref_files()
        if not files:
            self.skipTest("Microsoft's boot.img and the WOA zips are not on this machine")
        with open(files["boot.img"], "rb") as f:
            kernel = dbi.unpack_boot(f.read())["kernel"]
        uefi, _ = dbi.read_fd(files[images.FD_ZIP])
        self.check(kernel, uefi)


if __name__ == "__main__":
    unittest.main()
