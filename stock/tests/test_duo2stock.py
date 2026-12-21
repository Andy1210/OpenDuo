"""Tests of duo2stock: the GPT slot bits, super's LP metadata, the extent
copy, the ELF dependency reader and the firmware merge (no phone, no root).

    cd stock && python3 -m unittest discover -s tests
"""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import duo2stock as ds


def gpt_disk(path, sector, parts):
    """A disk image with a GPT: parts = [(name, first, last, attr)]."""
    entries = b""
    for name, first, last, attr in parts:
        e = b"\x01" * 16 + b"\x02" * 16 + struct.pack("<QQQ", first, last, attr)
        e += name.encode("utf-16-le").ljust(72, b"\0")
        entries += e
    entries = entries.ljust(128 * 128, b"\0")
    hdr = bytearray(92)
    hdr[:8] = b"EFI PART"
    struct.pack_into("<QII", hdr, 72, 2, 128, 128)
    with open(path, "wb") as f:
        f.write(b"\0" * sector)
        f.write(bytes(hdr).ljust(sector, b"\0"))
        f.write(entries)


def lp_super(path, slots):
    """A super image: slots = [{name: [(start_sector, sectors), ...]}], with
    valid checksums; data at each extent = a byte pattern per partition."""
    max_size = 65536
    geo = bytearray(4096)
    struct.pack_into("<II", geo, 0, ds.LP_GEOMETRY_MAGIC, 52)
    struct.pack_into("<III", geo, 40, max_size, len(slots), 4096)
    geo[8:40] = hashlib.sha256(bytes(geo[:52])).digest()
    metas = []
    for parts in slots:
        ptab, etab = b"", b""
        n_ext = 0
        for name, spans in parts.items():
            ptab += name.encode().ljust(36, b"\0") + struct.pack("<IIII", 1, n_ext, len(spans), 0)
            for start, sectors in spans:
                etab += struct.pack("<QIQI", sectors, 0, start, 0)
                n_ext += 1
        tables = ptab + etab
        hsize = 256
        h = bytearray(hsize)
        struct.pack_into("<IHHI", h, 0, ds.LP_HEADER_MAGIC, 10, 2, hsize)
        struct.pack_into("<I", h, 44, len(tables))
        h[48:80] = hashlib.sha256(tables).digest()
        struct.pack_into("<III", h, 80, 0, len(parts), 52)
        struct.pack_into("<III", h, 92, len(ptab), n_ext, 24)
        h[12:44] = hashlib.sha256(bytes(h)).digest()
        metas.append((bytes(h) + tables).ljust(max_size, b"\0"))
    with open(path, "wb") as f:
        f.write(b"\0" * 4096 + bytes(geo) + bytes(geo))
        for m in metas:
            f.write(m)
        for parts in slots:
            for name, spans in parts.items():
                for i, (start, sectors) in enumerate(spans):
                    f.seek(start * 512)
                    f.write(bytes([(len(name) + i) & 0xFF]) * (sectors * 512))


class Gpt(unittest.TestCase):
    def test_entries_and_active_slot(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "disk")
            gpt_disk(
                p,
                4096,
                [
                    ("boot_a", 10, 20, 0x0073000000000000),
                    ("boot_b", 21, 30, 0x0077000000000000),
                ],
            )
            e = ds.gpt_entries(p, 4096)
            self.assertEqual(e["boot_a"][:2], (10, 20))
            self.assertFalse(ds.slot_active(e["boot_a"][2]))
            self.assertTrue(ds.slot_active(e["boot_b"][2]))
            self.assertEqual(ds.slot_order({"a": e["boot_a"][2], "b": e["boot_b"][2]}), ["b", "a"])

    def test_slot_order_without_one_active(self):
        self.assertEqual(ds.slot_order({}), ["a", "b"])
        both = 1 << 50
        self.assertEqual(ds.slot_order({"a": both, "b": both}), ["a", "b"])
        self.assertEqual(ds.slot_order({"a": both, "b": 0}), ["a", "b"])

    def test_no_gpt(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"\0" * 16384)
            f.flush()
            with self.assertRaises(ds.StockError):
                ds.gpt_entries(f.name, 4096)


class Super(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.p = os.path.join(self.d, "super")
        lp_super(
            self.p,
            [
                {"vendor_a": [(400, 8)], "system_a": [(500, 4), (300, 2)]},
                {"vendor_b": [(600, 8)], "system_b": [(700, 2), (800, 2), (900, 1)]},
            ],
        )

    def test_partitions_per_slot(self):
        with open(self.p, "rb") as f:
            a = ds.lp_partitions(f, 0)
            b = ds.lp_partitions(f, 1)
        self.assertEqual(a["system_a"], [(500 * 512, 4 * 512), (300 * 512, 2 * 512)])
        self.assertEqual(b["system_b"], [(700 * 512, 1024), (800 * 512, 1024), (900 * 512, 512)])
        self.assertNotIn("vendor_b", a)

    def test_copy_joins_the_extents_in_order(self):
        with open(self.p, "rb") as f:
            spans = ds.lp_partitions(f, 1)["system_b"]
            out = os.path.join(self.d, "system.img")
            digest = ds.copy_spans(f, spans, out)
        data = open(out, "rb").read()
        want = bytes([8]) * 1024 + bytes([9]) * 1024 + bytes([10]) * 512
        self.assertEqual(data, want)
        self.assertEqual(digest, hashlib.sha256(want).hexdigest())

    def test_a_bad_checksum_is_refused(self):
        with open(self.p, "r+b") as f:
            f.seek(4096 * 3 + 300)  # inside slot 0's tables
            f.write(b"\xff")
        with open(self.p, "rb") as f:
            with self.assertRaises(ds.StockError):
                ds.lp_partitions(f, 0)
            self.assertIn("vendor_b", ds.lp_partitions(f, 1))

    def test_no_such_slot(self):
        with open(self.p, "rb") as f:
            with self.assertRaises(ds.StockError):
                ds.lp_partitions(f, 2)


class Elf(unittest.TestCase):
    def test_needed_matches_readelf(self):
        exe = shutil.which("readelf")
        target = os.path.realpath(sys.executable)
        if not exe:
            self.skipTest("no readelf")
        out = subprocess.run([exe, "-d", target], capture_output=True, text=True).stdout
        want = [
            line.split("[", 1)[1].rstrip("]") for line in out.splitlines() if "(NEEDED)" in line
        ]
        with open(target, "rb") as f:
            if f.read(6)[4:6] != b"\x02\x01":
                self.skipTest("not a 64-bit little-endian ELF")
        self.assertEqual(ds.elf_needed(target), want)

    def test_not_an_elf(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"#!/bin/sh\n")
            f.flush()
            with self.assertRaises(ds.StockError):
                ds.elf_needed(f.name)


def fake_hal(key):
    """A synthetic ELF laid out like the touch-pen HAL where it matters: a
    PT_LOAD segment (file 0x1000, address 0x42000) with KEY at the key's
    address. Not the HAL: its sha256 is patched in the tests."""
    data = bytearray(0x3000)
    data[:4] = b"\x7fELF"
    data[4], data[5], data[6] = 2, 1, 1
    struct.pack_into("<Q", data, 0x20, 64)  # e_phoff
    struct.pack_into("<HH", data, 0x36, 56, 1)  # e_phentsize, e_phnum
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 6, 0x1000, 0x42000, 0x42000, 0x2000, 0x2000, 0x1000)
    off = 0x1000 + ds.PEN_KEY_VADDR - 0x42000
    data[off : off + 16] = key
    return bytes(data)


KEY = bytes(range(0x30, 0x40))  # synthetic


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


class PenKey(unittest.TestCase):
    def test_elf_offset(self):
        data = fake_hal(KEY)
        self.assertEqual(ds.elf_offset(data, ds.PEN_KEY_VADDR, 16), 0x1C30)
        with self.assertRaises(ds.StockError):
            ds.elf_offset(data, 0x10, 16)  # in no segment
        with self.assertRaises(ds.StockError):
            ds.elf_offset(b"#!/bin/sh\n" + bytes(64), 0x42C30, 16)

    def test_only_the_known_build(self):
        data = fake_hal(KEY)
        with self.assertRaises(ds.StockError):
            ds.pen_key_from_hal(data)  # another sha256
        with mock.patch.object(ds, "PEN_HAL_SHA256", hashlib.sha256(data).hexdigest()):
            self.assertEqual(ds.pen_key_from_hal(data), KEY)
        zero = fake_hal(bytes(16))
        with mock.patch.object(ds, "PEN_HAL_SHA256", hashlib.sha256(zero).hexdigest()):
            with self.assertRaises(ds.StockError):
                ds.pen_key_from_hal(zero)

    def test_write_key(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "var/lib/duo2-pen/autobond.key")
            ds.write_key(KEY, path)
            self.assertEqual(read_bytes(path), KEY)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            # a stale temporary, readable by all: made anew, never written into as it was
            stale = path + ".new"
            with open(stale, "wb") as f:
                f.write(b"old")
            os.chmod(stale, 0o644)
            seen = []
            real_write = os.write

            def write(fd, data):
                seen.append(os.fstat(fd).st_mode & 0o777)
                return real_write(fd, data)

            with mock.patch.object(ds.os, "write", write):
                ds.write_key(KEY, path)
            self.assertEqual(seen, [0o600])
            self.assertEqual(read_bytes(path), KEY)
            self.assertFalse(os.path.exists(stale))
            self.assertTrue(ds.pen_key_present(d))
            self.assertFalse(ds.pen_key_present(os.path.join(d, "none")))

    def vendor_super(self, d, spans):
        """super with vendor_a = an ext4 holding the fake HAL, over SPANS
        (start sector, sectors), or skip without mke2fs / debugfs."""
        if not shutil.which("mke2fs") or not shutil.which("debugfs"):
            self.skipTest("no mke2fs / debugfs")
        tree = os.path.join(d, "tree")
        os.makedirs(os.path.join(tree, "bin", "hw"))
        hal = fake_hal(KEY)
        with open(os.path.join(tree, ds.PEN_HAL), "wb") as f:
            f.write(hal)
        img = os.path.join(d, "vendor.img")
        size = sum(n for _s, n in spans) * 512
        with open(img, "wb") as f:
            f.truncate(size)
        subprocess.run(
            ["mke2fs", "-q", "-F", "-t", "ext4", "-O", "^has_journal", "-d", tree, img], check=True
        )
        bylabel = os.path.join(d, "by-partlabel")
        os.makedirs(bylabel)
        sup = os.path.join(bylabel, "super")
        lp_super(sup, [{"vendor_a": spans}, {"vendor_b": [(spans[0][0], 8)]}])
        with open(img, "rb") as src, open(sup, "r+b") as dst:
            for start, sectors in spans:
                dst.seek(start * 512)
                dst.write(src.read(sectors * 512))
        return bylabel, hashlib.sha256(hal).hexdigest()

    def test_import_reads_one_extent_in_place(self):
        with tempfile.TemporaryDirectory() as d:
            bylabel, digest = self.vendor_super(d, [(4096, 4096)])
            root = os.path.join(d, "root")
            with mock.patch.object(ds, "PEN_HAL_SHA256", digest):
                self.assertEqual(ds.pen_key_import(root, "a", bylabel), "a")
            self.assertEqual(read_bytes(os.path.join(root, ds.PEN_KEY)), KEY)
            # nothing left behind but the key and the (empty) state directory
            self.assertEqual(os.listdir(os.path.join(root, ds.STATE)), [])

    def test_import_copies_several_extents(self):
        with tempfile.TemporaryDirectory() as d:
            bylabel, digest = self.vendor_super(d, [(8192, 2048), (4096, 2048)])
            root = os.path.join(d, "root")
            with mock.patch.object(ds, "PEN_HAL_SHA256", digest):
                ds.pen_key_import(root, "a", bylabel)
            self.assertEqual(read_bytes(os.path.join(root, ds.PEN_KEY)), KEY)

    def test_another_hal_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            bylabel, _digest = self.vendor_super(d, [(4096, 4096)])
            root = os.path.join(d, "root")
            with self.assertRaises(ds.StockError):
                ds.pen_key_import(root, "a", bylabel)
            self.assertFalse(ds.pen_key_present(root))

    def test_an_unknown_hal_is_remembered_per_vendor_image(self):
        for spans in ([(4096, 4096)], [(8192, 2048), (4096, 2048)]):
            with tempfile.TemporaryDirectory() as d:
                bylabel, digest = self.vendor_super(d, spans)
                root = os.path.join(d, "root")
                with mock.patch.object(ds, "active_slot", lambda _b=None: "a"):
                    self.assertFalse(ds.pen_key_unknown_hal(root, bylabel)[0])
                    with self.assertRaises(ds.UnknownHal):
                        ds.pen_key_import(root, None, bylabel)
                    with open(os.path.join(root, ds.STATE, ds.PEN_KEY_STATE)) as f:
                        rec = json.load(f)
                    self.assertEqual(rec["vendor_sha256"], ds.vendor_sha256("a", bylabel))
                    self.assertEqual(ds.pen_key_unknown_hal(root, bylabel)[0], True)
                    # an Android update (another vendor image): tried again
                    with open(os.path.join(bylabel, "super"), "r+b") as f:
                        f.seek((spans[0][0] + spans[0][1]) * 512 - 1)
                        f.write(b"\x01")
                    self.assertFalse(ds.pen_key_unknown_hal(root, bylabel)[0])
                    # the known build after all: the key, and the record gone
                    with mock.patch.object(ds, "PEN_HAL_SHA256", digest):
                        ds.pen_key_import(root, None, bylabel)
                    self.assertTrue(ds.pen_key_present(root))
                    self.assertEqual(os.listdir(os.path.join(root, ds.STATE)), [])


class Props(unittest.TestCase):
    def test_vndk_version(self):
        self.assertEqual(ds.vndk_version(["ro.vndk.version=30\n"]), "30")
        self.assertEqual(ds.vndk_version(["a=b\n", "ro.vendor.build.version.sdk=31\n"]), "31")
        with self.assertRaises(ds.StockError):
            ds.vndk_version(["a=b"])


class Images(unittest.TestCase):
    def test_release_needs_every_image(self):
        img = ds.Images({}, None, "b", {n: d for n, (_s, d) in ds.KNOWN.items()})
        self.assertEqual(img.release(), ds.KNOWN_RELEASE)
        h = dict(img.hashes, vendor="0" * 64)
        self.assertIsNone(ds.Images({}, None, "b", h).release())


class SensorRegistry(unittest.TestCase):
    V2 = b"version=2\nfile=hw_platform=/sys/devices/soc0/hw_platform\n"
    V1 = b"version=1\nfile=hw_platform=/sys/devices/soc0/hw_platform\n"

    def test_versions(self):
        self.assertEqual(ds.sns_version(self.V2), 2)
        self.assertEqual(ds.sns_version(b"version=2\0"), 2)  # Android's trailing NUL
        self.assertEqual(ds.sns_version(b" Version = 3 \n"), 3)
        self.assertIsNone(ds.sns_version(b"file=x\n"))
        self.assertIsNone(ds.sns_version(b"version=two\n"))

    def test_identical_copy_passes(self):
        ds.check_registry(self.V2, self.V2, b"")

    def test_older_copy_passes_when_the_registry_is_the_configs_version(self):
        # issue #1: the copy beside the registry still version 1
        ds.check_registry(self.V2, self.V1, b"version=2\0")

    def test_a_registry_of_another_version_is_refused(self):
        for version in (b"version=1\0", b"", b"garbage"):
            with self.assertRaises(ds.StockError):
                ds.check_registry(self.V2, self.V1, version)
        with self.assertRaises(ds.StockError):
            ds.check_registry(b"file=x\n", self.V1, b"version=2")


class Install(unittest.TestCase):
    def test_merge_keeps_other_files_and_drops_old_imports(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "fw")
            os.makedirs(os.path.join(dest, "x"))
            open(os.path.join(dest, "regulatory.db"), "w").write("debian")
            man = os.path.join(d, "firmware.list")
            new = os.path.join(d, "new")
            os.makedirs(os.path.join(new, "qca"))
            open(os.path.join(new, "qca", "a.tlv"), "w").write("1")
            open(os.path.join(new, "qca", "gone.bin"), "w").write("old")
            os.symlink("a.tlv", os.path.join(new, "qca", "wcna.tlv"))
            self.assertEqual(ds.merge_firmware(new, dest, man), 3)
            self.assertTrue(os.path.islink(os.path.join(dest, "qca", "wcna.tlv")))
            os.remove(os.path.join(new, "qca", "gone.bin"))
            open(os.path.join(new, "qca", "a.tlv"), "w").write("2")
            self.assertEqual(ds.merge_firmware(new, dest, man), 2)
            self.assertFalse(os.path.exists(os.path.join(dest, "qca", "gone.bin")))
            self.assertEqual(open(os.path.join(dest, "qca", "a.tlv")).read(), "2")
            self.assertEqual(open(os.path.join(dest, "regulatory.db")).read(), "debian")

    def test_replace_dir(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "opt", "duo2-touch")
            os.makedirs(dest)
            open(os.path.join(dest, "old"), "w").close()
            new = os.path.join(d, "new")
            os.makedirs(new)
            open(os.path.join(new, "linker64"), "w").close()
            ds.replace_dir(new, dest)
            self.assertEqual(os.listdir(dest), ["linker64"])
            self.assertFalse(os.path.exists(dest + ".old"))

    def test_the_ta_has_its_own_directory(self):
        """The whole import: the TA into its own directory, never the
        firmware tree; an import without it (not the active slot, or a
        modem without one) leaves no earlier TA behind."""
        with tempfile.TemporaryDirectory() as d:
            stage, root = os.path.join(d, "stage"), os.path.join(d, "root")
            os.makedirs(os.path.join(stage, ds.FIRMWARE, "qcom"))
            open(os.path.join(stage, ds.FIRMWARE, "qcom", "adsp.mbn"), "w").close()
            os.makedirs(os.path.join(stage, ds.FINGERPRINT))
            open(os.path.join(stage, ds.FINGERPRINT, "fpcrel.mdt"), "w").close()
            ds.install(stage, root, {"firmware": 1, "fingerprint": 1})
            self.assertEqual(os.listdir(os.path.join(root, ds.FINGERPRINT)), ["fpcrel.mdt"])
            with open(os.path.join(root, ds.STATE, "firmware.list")) as f:
                self.assertEqual(f.read(), "qcom/adsp.mbn\n")
            ds.install(stage, root, {"firmware": 1})
            self.assertFalse(os.path.exists(os.path.join(root, ds.FINGERPRINT)))


def split_image(d, name, sizes):
    """A made-up split image: NAME.mdt (an ELF64 header and program headers
    with these file sizes, 0 = no data) and NAME.bNN for each with data."""
    ph = b"".join(struct.pack("<IIQQQQQQ", 1, 0, 0, 0, 0, n, n, 0) for n in sizes)
    hdr = bytearray(64)
    hdr[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<Q", hdr, 0x20, 64)
    struct.pack_into("<HH", hdr, 0x36, 56, len(sizes))
    with open(os.path.join(d, name + ".mdt"), "wb") as f:
        f.write(bytes(hdr) + ph)
    for i, n in enumerate(sizes):
        if n:
            with open(os.path.join(d, "%s.b%02d" % (name, i)), "wb") as f:
                f.write(bytes([i]) * n)


class Fingerprint(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "work", "stock", "modem", "image")
        os.makedirs(self.src)
        self.ta = os.path.join(self.d, "stage", ds.FINGERPRINT)

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_the_ta_and_its_pieces_are_copied(self):
        split_image(self.src, "fpcrel", [100, 0, 30, 7])
        split_image(self.src, "adsp", [5])
        self.assertEqual(
            ds.mdt_pieces(os.path.join(self.src, "fpcrel.mdt")),
            [("fpcrel.b00", 100), ("fpcrel.b02", 30), ("fpcrel.b03", 7)],
        )
        self.assertEqual(ds.build_fingerprint(os.path.join(self.d, "work"), self.ta), 4)
        dest = self.ta
        self.assertEqual(
            sorted(os.listdir(dest)), ["fpcrel.b00", "fpcrel.b02", "fpcrel.b03", "fpcrel.mdt"]
        )
        self.assertEqual(os.stat(os.path.join(dest, "fpcrel.b02")).st_mode & 0o777, 0o644)
        self.assertEqual(open(os.path.join(dest, "fpcrel.b03"), "rb").read(), b"\x03" * 7)

    def test_a_partial_ta_is_not_installed(self):
        split_image(self.src, "fpcrel", [100, 30])
        with open(os.path.join(self.src, "fpcrel.b01"), "ab") as f:
            f.write(b"x")
        with self.assertRaises(ds.StockError):
            ds.build_fingerprint(os.path.join(self.d, "work"), self.ta)
        os.remove(os.path.join(self.src, "fpcrel.b01"))
        with self.assertRaises(ds.StockError):
            ds.build_fingerprint(os.path.join(self.d, "work"), self.ta)
        self.assertFalse(os.path.exists(self.ta))

    def test_no_ta_is_optional(self):
        self.assertIn("fingerprint", ds.OPTIONAL)
        with self.assertRaises(ds.StockError):
            ds.build_fingerprint(os.path.join(self.d, "work"), self.ta)

    def test_present_and_outside_the_firmware_tree(self):
        """The TA is no kernel firmware, and an update's postinst may import
        it: nothing of it goes under /usr/lib/firmware, whose changes
        duo2-update's check after an upgrade takes as a fault."""
        self.assertFalse(ds.FINGERPRINT.startswith(ds.FIRMWARE))
        root = os.path.join(self.d, "root")
        self.assertFalse(ds.fingerprint_present(root))
        split_image(self.src, "fpcrel", [100, 30])
        ds.build_fingerprint(os.path.join(self.d, "work"), self.ta)
        ds.replace_dir(self.ta, os.path.join(root, ds.FINGERPRINT))
        self.assertTrue(ds.fingerprint_present(root))
        # a piece cut short: not present (the import runs again)
        dest = os.path.join(root, ds.FINGERPRINT)
        with open(os.path.join(dest, "fpcrel.b01"), "r+b") as f:
            f.truncate(5)
        self.assertFalse(ds.fingerprint_present(root))
        self.assertEqual(ds.remove_fingerprint(root), 3)
        self.assertFalse(os.path.exists(dest))
        self.assertEqual(ds.remove_fingerprint(root), 0)

    def test_import_needs_a_modem_partition(self):
        root = os.path.join(self.d, "root")
        with self.assertRaises(ds.StockError) as e:
            ds.fingerprint_import(root, "a", bylabel=os.path.join(self.d, "nolabels"))
        self.assertIn("no partition modem_a", str(e.exception))
        self.assertEqual(os.listdir(os.path.join(root, ds.STATE)), [])


class FingerprintSlot(unittest.TestCase):
    """fingerprint_import / fingerprint_current against made-up partitions
    (mcopy stood in for: it copies a made-up TA when the modem has one)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.labels = os.path.join(self.d, "labels")
        self.root = os.path.join(self.d, "root")
        os.makedirs(self.labels)
        for slot in ("a", "b"):
            self.modem(slot, slot.encode() * 4096)
        self.ta = os.path.join(self.d, "ta")
        os.makedirs(self.ta)
        split_image(self.ta, "fpcrel", [100, 30])
        self.has_ta = {"a": True, "b": True}
        self.copies = []
        self.active = "a"
        real_run = ds.run

        def run(cmd, **kw):
            if cmd[0] != "mcopy":
                return real_run(cmd, **kw)
            with open(cmd[3], "rb") as f:
                slot = "a" if f.read(1) == b"a" else "b"
            self.copies.append(slot)
            if not self.has_ta[slot]:
                raise ds.StockError("mcopy: no image/fpcrel.*")
            for n in os.listdir(self.ta):
                shutil.copyfile(os.path.join(self.ta, n), os.path.join(cmd[-1], n))
            return ""

        self.patches = [
            mock.patch.object(ds, "run", run),
            mock.patch.object(ds, "active_slot", lambda bylabel=None: self.active),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.d)

    def modem(self, slot, data):
        with open(os.path.join(self.labels, "modem_" + slot), "wb") as f:
            f.write(data)

    def current(self):
        return ds.fingerprint_current(self.root, self.labels)

    def test_only_the_active_slot(self):
        self.active = "b"
        os.remove(os.path.join(self.labels, "modem_b"))
        with self.assertRaises(ds.StockError) as e:
            ds.fingerprint_import(self.root, bylabel=self.labels)
        self.assertIn("modem_b", str(e.exception))
        self.assertEqual(self.copies, [])  # never the other slot's
        self.assertFalse(ds.fingerprint_present(self.root))
        # an explicit slot is taken
        self.assertEqual(ds.fingerprint_import(self.root, "a", self.labels), ("a", 3))

    def test_recorded_and_imported_again_when_it_changes(self):
        self.assertEqual(self.current()[0], False)  # no record yet
        self.assertEqual(ds.fingerprint_import(self.root, bylabel=self.labels), ("a", 3))
        state = ds.read_fingerprint_state(self.root)
        self.assertEqual(state["slot"], "a")
        self.assertEqual(state["modem_sha256"], hashlib.sha256(b"a" * 4096).hexdigest())
        self.assertEqual(sorted(state["ta"]), ["fpcrel.b00", "fpcrel.b01", "fpcrel.mdt"])
        self.assertEqual(self.current(), (True, "the TA of modem_a"))
        # a piece rewritten (an interrupted update): not current
        piece = os.path.join(self.root, ds.FINGERPRINT, "fpcrel.b01")
        with open(piece, "r+b") as f:
            f.write(b"x")
        self.assertFalse(self.current()[0])
        ds.fingerprint_import(self.root, bylabel=self.labels)
        self.assertTrue(self.current()[0])
        # Android updated: the other slot is active, then this slot's modem changed
        self.active = "b"
        self.assertIn("active slot is b", self.current()[1])
        self.active = "a"
        self.modem("a", b"a" * 8192)
        self.assertEqual(self.current(), (False, "modem_a changed"))
        self.assertEqual(self.copies, ["a", "a"])  # checking copies nothing

    def test_a_modem_without_a_ta_is_not_copied_again(self):
        self.has_ta["a"] = False
        with self.assertRaises(ds.StockError):
            ds.fingerprint_import(self.root, bylabel=self.labels)
        self.assertIsNone(ds.read_fingerprint_state(self.root)["ta"])
        self.assertEqual(self.current(), (True, "modem_a has no fingerprint TA"))
        self.assertEqual(self.copies, ["a"])
        self.assertFalse(ds.fingerprint_present(self.root))
        self.active = "b"  # the update brought one
        self.assertFalse(self.current()[0])
        self.assertEqual(ds.fingerprint_import(self.root, bylabel=self.labels), ("b", 3))
        self.assertTrue(self.current()[0])

    def test_a_modem_without_a_ta_removes_the_earlier_one(self):
        """An Android update to a modem without a TA: the earlier modem's TA
        is not this TrustZone's, so it is not left to load."""
        self.assertEqual(ds.fingerprint_import(self.root, bylabel=self.labels), ("a", 3))
        self.assertTrue(ds.fingerprint_present(self.root))
        self.modem("a", b"a" * 8192)
        self.has_ta["a"] = False
        with self.assertRaises(ds.StockError):
            ds.fingerprint_import(self.root, bylabel=self.labels)
        self.assertFalse(ds.fingerprint_present(self.root))
        self.assertFalse(os.path.exists(os.path.join(self.root, ds.FINGERPRINT)))
        self.assertEqual(self.current(), (True, "modem_a has no fingerprint TA"))
        # nothing of it ever went into the firmware tree
        self.assertFalse(os.path.exists(os.path.join(self.root, ds.FIRMWARE)))


class Unit(unittest.TestCase):
    def test_the_unit_runs_once_and_before_its_users(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        text = open(os.path.join(here, "duo2-stock-import.service")).read()
        self.assertIn("ConditionPathExists=!/var/lib/duo2-stock/imported", text)
        for u in ("duo-wc.service", "duo2-touchd.service", "hexagonrpcd.service"):
            self.assertIn(u, text.split("Before=", 1)[1].split("\n", 1)[0])
        self.assertIn("After=local-fs.target", text)


@unittest.skipUnless(
    os.environ.get("DUO2_STOCK_IMAGES") and shutil.which("debugfs") and shutil.which("mcopy"),
    "DUO2_STOCK_IMAGES (an unpacked OTA's img/), DUO2_STOCK_PERSIST, debugfs and mcopy",
)
class FromImages(unittest.TestCase):
    """The whole import from real stock images (the maintainer's machine)."""

    def test_import(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        repo = os.path.dirname(here)
        with tempfile.TemporaryDirectory() as d:
            helpers = os.path.join(d, "helpers")
            os.makedirs(os.path.join(helpers, "scripts"))
            for f in (
                "collect-firmware.sh",
                "mdt2mbn.py",
                "camx-sensor-tables.py",
                "camx-module-dump.py",
                "axml2xml.py",
            ):
                shutil.copy(os.path.join(repo, "scripts", f), os.path.join(helpers, "scripts"))
            root = os.path.join(d, "root")
            img = ds.Images.from_dir(
                os.environ["DUO2_STOCK_IMAGES"], os.environ["DUO2_STOCK_PERSIST"]
            )
            st = os.path.join(root, ds.STATE)
            os.makedirs(st)
            touchd = os.environ.get("DUO2_STOCK_TOUCHD", os.path.join(repo, "out", "touchd"))
            state = ds.import_from(img, root, helpers, touchd, st)
            self.assertEqual(
                sorted(state["parts"]), ["camera", "firmware", "power", "sensors", "touch"]
            )
            self.assertTrue(
                os.path.exists(os.path.join(root, ds.TOUCH, "lib64", "libsurfacetouch_c1.so"))
            )
            self.assertTrue(
                os.path.exists(os.path.join(root, ds.FIRMWARE, "qcom/sm8350/microsoft/adsp.mbn"))
            )


if __name__ == "__main__":
    unittest.main()
