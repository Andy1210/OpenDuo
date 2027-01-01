"""shots.Screenshots against a stand-in duo-wc: one panel, and both panels
under a window that lies over them."""

import os
import socket
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib

    from duoshell import shots
except (ImportError, ValueError):
    shots = None


def picture(name, sock=None, output=None, path=None):
    """duo-wc's answer, and wc.request's end: the connection is closed."""
    try:
        sock.sendall(b"screenshot\n")
        pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 40, 60)
        pb.fill(0xFF0000FF if output == "DSI-1" else 0x0000FFFF)
        pb.savev(path, "png", [], [])
    finally:
        sock.close()


@unittest.skipIf(shots is None, "no GdkPixbuf here")
class Taken(unittest.TestCase):
    def take(self, placement):
        posted, ends, made = [], [], []

        def connect(_timeout):
            ours, theirs = socket.socketpair()
            made.append(ours)
            ends.append(theirs)
            return ours

        state = {"locked": False, "windows": [{"id": 1, "placement": placement}]}
        shell = types.SimpleNamespace(
            wc_state=state,
            lit=True,
            panel_layout={},
            notifications=types.SimpleNamespace(
                banners={}, post=lambda *a, **k: posted.append((a, k))
            ),
        )
        taker = shots.Screenshots(shell)
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict(os.environ, {"HOME": home}),
            mock.patch.object(shots.wc, "connect", connect),
            mock.patch.object(shots.wc, "request", picture),
        ):
            taker.take("DSI-1")
            while taker.busy:
                GLib.MainContext.default().iteration(True)
            directory = os.path.join(home, "Pictures", "Screenshots")
            files = [os.path.join(directory, f) for f in os.listdir(directory)]
            pictures = [GdkPixbuf.Pixbuf.new_from_file(f) for f in files]
        self.assertTrue(all(s.fileno() == -1 for s in made))
        for end in ends:
            end.close()
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][0][0], "Screenshot saved")
        self.assertEqual(len(pictures), 1)
        return pictures[0]

    def colours(self, pb):
        """The first pixel and the last one."""
        data = pb.get_pixels()
        last = (pb.get_height() - 1) * pb.get_rowstride() + (
            pb.get_width() - 1
        ) * pb.get_n_channels()
        return tuple(data[:3]), tuple(data[last : last + 3])

    def test_one_panel(self):
        pb = self.take({"output": "DSI-1"})
        self.assertEqual((pb.get_width(), pb.get_height()), (40, 60))
        self.assertEqual(self.colours(pb), ((255, 0, 0), (255, 0, 0)))

    def test_both_panels(self):
        pb = self.take("span")
        self.assertEqual(
            (pb.get_width(), pb.get_height()), (40, 120)
        )  # no layout told: one above the other
        self.assertEqual(self.colours(pb), ((255, 0, 0), (0, 0, 255)))


if __name__ == "__main__":
    unittest.main()
