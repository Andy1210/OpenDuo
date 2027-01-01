import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from duoscreencast import recording as r  # noqa: E402

ALL = {"v4l2h264enc", "openh264enc", "x264enc", "pulsesrc", "avenc_aac", "voaacenc"}


def made(have=ALL, panel=(538, 757), **more):
    return r.pipelines(have.__contains__, panel, 7, 42, "/v/a.mp4", **more)


class Recording(unittest.TestCase):
    def test_the_video_core_first_then_software(self):
        self.assertEqual([n for n, _t in made()], ["v4l2h264enc", "openh264enc", "x264enc"])
        self.assertEqual([n for n, _t in made({"x264enc"})], ["x264enc"])
        self.assertEqual(made(set()), [])

    def test_whole_blocks(self):
        self.assertEqual(r.size((538, 757), 1280), (896, 1280))
        for panel in ((538, 757), (757, 538), (1344, 1892), (700, 30)):
            w, h = r.size(panel, 1280)
            self.assertTrue(w % 16 == h % 16 == 0 and 16 <= max(w, h) <= 1280)

    def test_the_video_core_takes_the_panel_as_it_is(self):
        self.assertIn("width=[16,4096,16]", made()[0][1])
        self.assertIn("width=896,height=1280", made()[1][1])
        self.assertEqual([n for n, _t in made(panel=None)], ["v4l2h264enc"])

    def test_the_sound_is_the_phones_own(self):
        text = made()[0][1]
        self.assertIn("pulsesrc name=sound device=@DEFAULT_MONITOR@", text)
        self.assertIn("avenc_aac", text)
        self.assertNotIn("pulsesrc", made(sound=False)[0][1])
        self.assertNotIn("pulsesrc", made(ALL - {"avenc_aac", "voaacenc"})[0][1])

    def test_the_stream(self):
        self.assertIn("pipewiresrc fd=7 path=42 ", made()[0][1])


if __name__ == "__main__":
    unittest.main()
