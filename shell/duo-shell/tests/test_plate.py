"""plate.py with files an app might name as its picture."""

import os
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from gi.repository import Gio

    from duoshell import plate
except (ImportError, ValueError):
    plate = None


def png(path, w, h):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    pack = zlib.compressobj(9)
    row = b"\0" + b"\x40" * w
    body = b"".join(pack.compress(row) for _ in range(h)) + pack.flush()
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)))
        f.write(chunk(b"IDAT", body) + chunk(b"IEND", b""))


@unittest.skipIf(plate is None, "no GTK 4 here")
class Pictures(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "p")

    def test_a_cover_fills_its_square(self):
        png(self.path, 300, 200)
        self.assertTrue(plate.loadable(self.path))
        pb = plate._pixbuf(Gio.File.new_for_path(self.path), 64, cover=True)
        self.assertEqual((pb.get_width(), pb.get_height()), (64, 64))

    def test_too_many_pixels_are_not_unpacked(self):
        png(self.path, 6000, 6000)
        self.assertLess(os.path.getsize(self.path), 1_000_000)
        self.assertFalse(plate.loadable(self.path))
        with self.assertRaises(ValueError):
            plate._pixbuf(Gio.File.new_for_path(self.path), 64, cover=True)

    def test_a_pipe_holds_nobody(self):
        os.mkfifo(self.path)
        self.assertFalse(plate.loadable(self.path))
        with self.assertRaises(ValueError):
            plate._pixbuf(Gio.File.new_for_path(self.path), 64)

    def test_no_picture(self):
        with open(self.path, "w") as f:
            f.write("words")
        self.assertFalse(plate.loadable(self.path))
        self.assertFalse(plate.loadable(self.path + ".gone"))

    def test_written_anew_is_another_picture(self):
        png(self.path, 10, 10)
        before = plate.stamp(self.path)
        png(self.path, 20, 10)
        self.assertNotEqual(before, plate.stamp(self.path))


if __name__ == "__main__":
    unittest.main()
