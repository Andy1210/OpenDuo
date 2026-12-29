# SPDX-License-Identifier: Apache-2.0
"""duo2-pend's pure parts (rootfs/overlay/usr/local/sbin/duo2-pend): BlueZ's
storage, the address-resolution flag, the AutoBond state file, the haptic
settings and reports, when the writing feel is armed.  touch/tests/run.sh"""

import importlib.machinery
import importlib.util
import os
import socket
import struct
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "..", "..", "rootfs", "overlay", "usr", "local", "sbin", "duo2-pend")
loader = importlib.machinery.SourceFileLoader("duo2_pend", PATH)
spec = importlib.util.spec_from_loader("duo2_pend", loader)
pend = importlib.util.module_from_spec(spec)
loader.exec_module(pend)

# placeholders, not a real device
INFO_PEN = """[General]
Name=Surface Slim Pen 2
AddressType=static
SupportedTechnologies=LE;
Trusted=true

[IdentityResolvingKey]
Key=00112233445566778899AABBCCDDEEFF

[LongTermKey]
Key=FFEEDDCCBBAA99887766554433221100
"""
INFO_MOUSE = """[General]
Name=Some Mouse
AddressType=public
SupportedTechnologies=LE;
"""
INFO_BREDR = """[General]
Name=Headphones
SupportedTechnologies=BR/EDR;
"""


class Storage(unittest.TestCase):
    def test_parse_info(self):
        self.assertEqual(pend.parse_info(INFO_PEN), ("Surface Slim Pen 2", "static", True))
        self.assertEqual(pend.parse_info(INFO_MOUSE), ("Some Mouse", "public", False))
        # an empty key is no key
        self.assertFalse(pend.parse_info("[IdentityResolvingKey]\nKey=\n")[2])

    def test_surface_pen(self):
        self.assertTrue(pend.is_surface_pen("Surface Slim Pen 2"))
        self.assertTrue(pend.is_surface_pen("Surface Pen"))
        self.assertFalse(pend.is_surface_pen("Surface Headphones"))
        self.assertFalse(pend.is_surface_pen("Pen"))

    def test_scan_storage(self):
        with tempfile.TemporaryDirectory() as d:
            adapter = "00:11:22:33:44:55"
            for dev, text in (
                ("C0:00:00:00:00:01", INFO_PEN),
                ("00:00:00:00:00:02", INFO_MOUSE),
                ("00:00:00:00:00:03", INFO_BREDR),
            ):
                os.makedirs(os.path.join(d, adapter, dev))
                with open(os.path.join(d, adapter, dev, "info"), "w") as f:
                    f.write(text)
            os.makedirs(os.path.join(d, adapter, "cache"))  # not a device
            old = pend.STORAGE
            pend.STORAGE = d
            try:
                got = pend.scan_storage(pend.addr_from_str(adapter))
            finally:
                pend.STORAGE = old
        pen = (pend.addr_from_str("C0:00:00:00:00:01"), pend.BDADDR_LE_RANDOM)
        mouse = (pend.addr_from_str("00:00:00:00:00:02"), pend.BDADDR_LE_PUBLIC)
        self.assertEqual(got, {pen: ("Surface Slim Pen 2", True), mouse: ("Some Mouse", False)})
        self.assertEqual(pen[0][0], 0x01)  # mgmt order: LSB first


class Flags(unittest.TestCase):
    def test_resolution_flag(self):
        # BlueZ 5.82's flags for the pen: remote wakeup + device privacy
        self.assertEqual(pend.flags_with_resolution(0x0F, 0x03), 0x07)
        self.assertIsNone(pend.flags_with_resolution(0x0F, 0x07))  # already set: nothing
        self.assertIsNone(pend.flags_with_resolution(0x03, 0x03))  # not supported: nothing


class AutobondState(unittest.TestCase):
    def test_text(self):
        text = pend.autobond_text(bytes([0x55, 0x44, 0x33, 0x22, 0x11, 0x00]), True, False)
        self.assertIn("host 001122334455 public\n", text)
        self.assertIn("adapter on\n", text)
        self.assertIn("pen-link down\n", text)
        text = pend.autobond_text(None, False, False)
        self.assertNotIn("host", text.replace("duo2-touchd: the AutoBond host", ""))
        self.assertIn("adapter off\n", text)

    def test_text_is_what_touchd_reads(self):
        # the line touch/autobond.h parses: "host <12 hex MSB first> public"
        text = pend.autobond_text(pend.addr_from_str("AA:BB:CC:DD:EE:FF"), True, True)
        self.assertIn("host aabbccddeeff public\n", text)
        self.assertIn("pen-link up\n", text)


class Haptics(unittest.TestCase):
    def test_conf(self):
        self.assertEqual(pend.haptic_conf(""), ("off", 50, False))
        text = (
            "palm_rejection = both\nwriting_feel = pencil\nfeel_strength = 80\nbutton_click = on\n"
        )
        self.assertEqual(pend.haptic_conf(text), ("pencil", 80, True))
        # invalid values are ignored, the last valid line wins
        text = "writing_feel = ink\nwriting_feel = loud\nfeel_strength = 0\nfeel_strength = 101\nbutton_click = yes\n"
        self.assertEqual(pend.haptic_conf(text), ("ink", 50, False))
        self.assertEqual(pend.haptic_conf("writing_feel = marker # comment\n")[0], "marker")

    def test_intensity(self):
        self.assertEqual(pend.intensity(100), 255)
        self.assertEqual(pend.intensity(50), 128)
        self.assertEqual(pend.intensity(1), 3)
        self.assertEqual(pend.intensity(0), 1)
        levels = [pend.intensity(s) for s in range(1, 101)]
        self.assertEqual(levels, sorted(set(levels)))  # every step of the slider counts

    def test_waveform_list_and_ordinals(self):
        # the Slim Pen 2's feature 0x42 (as read from the pen): tip switch, durations, waveforms
        durations = [45, 60, 60, 35, 145, 185, 1995, 1995, 1995, 1995, 1980, 1995, 1980] + [0] * 7
        waves = pend.DEFAULT_WAVEFORMS + [pend.WAVE_NONE] * 7
        report = (
            bytes([0x42])
            + struct.pack("<I", 0x000D0042)
            + struct.pack("<20H", *durations)
            + struct.pack("<20H", *waves)
        )
        got = pend.waveform_list(report)
        self.assertEqual(got, pend.DEFAULT_WAVEFORMS)
        self.assertEqual(pend.ordinal(got, pend.WAVE_CLICK), 3)
        self.assertEqual(
            [
                pend.ordinal(got, pend.FEELS[f])
                for f in ("ink", "pencil", "marker", "chisel", "brush")
            ],
            [9, 10, 11, 12, 13],
        )
        self.assertEqual(pend.ordinal(got, pend.WAVE_NONE), 1)
        self.assertEqual(pend.ordinal(got, pend.WAVE_STOP), 2)
        self.assertIsNone(pend.ordinal(got, 0x1004))  # buzz: the pen has none
        self.assertIsNone(pend.waveform_list(report[:40]))
        self.assertIsNone(pend.waveform_list(b"\x41" + report[1:]))

    def test_the_waveform_list_as_bluez_reads_it(self):
        # read from the pen 2026-11-16: 84 bytes, the last waveform cut in half (ATT MTU)
        raw = bytes.fromhex(
            "42 42 00 0d 00 2d 00 3c 00 3c 00 23 00 91 00 b9 00 cb 07 cb 07 cb 07 cb 07 bc 07 cb 07 bc 07"
            " 00 00 00 00 00 00 00 00 00 00 00 00 00 00 03 10 06 10 07 10 08 10 09 10 0a 10 0b 10 0c 10"
            " 0d 10 0e 10 0f 10 10 10 11 10 01 10 01 10 01 10 01 10 01 10 01 10 01"
        )
        self.assertEqual(len(raw), 84)
        self.assertEqual(pend.waveform_list(raw), pend.DEFAULT_WAVEFORMS)
        self.assertEqual(pend.ordinal(pend.waveform_list(raw), pend.WAVE_HOVER), 6)

    def test_tablet_keys(self):
        # duo2-touchd's tablet device as input_event records (here through a pipe: no
        # EVIOCGKEY and no EVIOCSMASK, which must not matter)
        rfd, wfd = os.pipe()
        try:
            os.set_blocking(rfd, False)
            pend.only_keys(rfd)
            self.assertEqual(pend.keys_down(rfd), set())
            t = pend.PenTablets()
            self.assertFalse(t.near or t.tip)
            t.fds[rfd] = {"name": "Surface Duo 2 Pen Right", "down": set()}

            def write(*events):
                os.write(wfd, b"".join(struct.pack("<qqHHi", 5, 0, *e) for e in events))

            syn = (pend.EV_SYN, 0, 0)
            write((pend.EV_KEY, pend.BTN_TOOL_PEN, 1), (pend.EV_ABS, 0, 100), syn)
            self.assertTrue(t.read(rfd))
            self.assertTrue(t.near and not t.tip)
            write((pend.EV_KEY, pend.BTN_TOUCH, 1), syn)
            self.assertFalse(t.read(rfd))  # it was there already
            self.assertTrue(t.near and t.tip)
            # away and back within one read: a new approach all the same
            write(
                (pend.EV_KEY, pend.BTN_TOUCH, 0),
                (pend.EV_KEY, pend.BTN_TOOL_PEN, 0),
                syn,
                (pend.EV_KEY, pend.BTN_TOOL_RUBBER, 1),
                syn,
            )
            self.assertTrue(t.read(rfd))
            self.assertTrue(t.near and not t.tip)
            write((pend.EV_KEY, pend.BTN_TOOL_RUBBER, 0), syn)
            self.assertFalse(t.read(rfd))
            self.assertFalse(t.near)
            self.assertFalse(t.read(rfd))  # nothing more: no block
            self.assertFalse(t.read(12345))  # not ours
            # events were lost: the keys are read from the device
            saved = pend.keys_down
            pend.keys_down = lambda _fd: {pend.BTN_TOOL_PEN, pend.BTN_TOUCH}
            try:
                write((pend.EV_SYN, pend.SYN_DROPPED, 0), syn)
                self.assertTrue(t.read(rfd))
            finally:
                pend.keys_down = saved
            self.assertTrue(t.near and t.tip)
        finally:
            os.close(wfd)
            os.close(rfd)

    def test_reports(self):
        # feature 0x41: RepeatCount, Intensity, AutoTrigger, RetriggerPeriod (u16)
        self.assertEqual(pend.auto_trigger_report(9, 128), bytes([0x41, 0, 128, 9, 0, 0]))
        # output 0x41: RepeatCount, Intensity, ManualTrigger, WaveformCutoff, RetriggerPeriod (u16)
        self.assertEqual(pend.manual_report(3, 200), bytes([0x41, 0, 200, 3, 20, 0, 0]))
        # the writing feel: no cutoff, the pen's own ordinal of the waveform
        for i, feel in enumerate(("ink", "pencil", "marker", "chisel", "brush")):
            self.assertEqual(
                pend.feel_report(feel, 100, pend.DEFAULT_WAVEFORMS),
                bytes([0x41, 0, 255, 9 + i, 0, 0, 0]),
            )
        self.assertEqual(pend.feel_report("ink", 40, [0x100B]), bytes([0x41, 0, 102, 3, 0, 0, 0]))
        self.assertIsNone(pend.feel_report("ink", 100, [0x1003]))  # not in this pen's list
        self.assertIsNone(pend.feel_report("off", 100, pend.DEFAULT_WAVEFORMS))
        self.assertEqual(pend.STOP_REPORT, bytes([0x41, 0, 255, 2, 0, 0, 0]))

    def test_fw_update_mark(self):
        with tempfile.TemporaryDirectory() as d:
            mark = os.path.join(d, "fw-update")
            self.assertFalse(pend.fw_update_running(mark))
            with open(mark, "w") as f:
                f.write("%d\n" % os.getpid())
            self.assertTrue(pend.fw_update_running(mark))
            with open(mark, "w") as f:
                f.write("999999999\n")
            self.assertFalse(pend.fw_update_running(mark))


class FakeTablets:
    """The pen as the tablet devices would say it: in range, the tip."""

    def __init__(self):
        self.fds = {}
        self.near = self.tip = False
        self.open = False

    def scan(self, now):
        self.open = True

    def close(self):
        self.open = self.near = self.tip = False


class HapticsLoop(unittest.TestCase):
    """The writing feel is armed once per approach, on a settled link, and again when
    something took its place; the reads that may block run as chores."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.saved = (pend.PEN_HID_GLOB, pend.FW_MARK, pend.PEN_CONF, pend.log)
        self.lines = []
        pend.log = self.lines.append
        pend.FW_MARK = os.path.join(self.d.name, "no-mark")
        pend.PEN_CONF = os.path.join(self.d.name, "pen.conf")
        with open(pend.PEN_CONF, "w") as f:
            f.write("writing_feel = ink\nfeel_strength = 100\n")
        self.hids = os.path.join(self.d.name, "hid")
        os.mkdir(self.hids)
        pend.PEN_HID_GLOB = os.path.join(self.hids, "0005:045E:0C0F.*")
        self.node = os.path.join(self.d.name, "hidraw1")
        open(self.node, "w").close()

    def tearDown(self):
        pend.PEN_HID_GLOB, pend.FW_MARK, pend.PEN_CONF, pend.log = self.saved
        self.d.cleanup()

    def haptics(self):
        h = pend.Haptics(chores=pend.Chores(threaded=False))
        h.hidraw = lambda: self.node if h.hid else None
        h.tablets = FakeTablets()
        h.read_conf()
        return h

    def conf(self, text):
        self.stamp = getattr(self, "stamp", 0) + 1
        with open(pend.PEN_CONF, "w") as f:
            f.write(text)
        os.utime(pend.PEN_CONF, ns=(self.stamp, self.stamp))

    def sent(self):
        """The reports written to the pen since the last call."""
        with open(self.node, "rb") as f:
            data = f.read()[getattr(self, "seen", 0) :]
        self.seen = getattr(self, "seen", 0) + len(data)
        return [data[i : i + 7] for i in range(0, len(data), 7)]

    def approach(self, h, now):
        h.tablets.near = True
        h.feel_near(now, True)

    def leave(self, h, now):
        h.tablets.near = h.tablets.tip = False
        h.feel_near(now)

    def connect(self, seq):
        os.mkdir(os.path.join(self.hids, "0005:045E:0C0F.%04X" % seq))
        open(self.node, "w").close()  # a new node, opened anew
        self.seen = 0

    def test_newest_hid(self):
        self.assertEqual(
            pend.newest_hid(
                ["/x/0005:045E:0C0F.00FF", "/x/0005:045E:0C0F.0100", "/x/0005:045E:0C0F.00A0"]
            ),
            "/x/0005:045E:0C0F.0100",
        )
        self.assertIsNone(pend.newest_hid([]))

    INK = bytes([0x41, 0, 255, 9, 0, 0, 0])

    def test_armed_once_per_approach(self):
        h = self.haptics()
        self.connect(0x64)
        h.follow_hid(10.0)
        h.feel_send(15.0)  # no pen near
        self.assertIsNone(h.feel_wait(15.0))
        self.approach(h, 20.0)
        self.assertAlmostEqual(h.feel_wait(20.0), pend.ARM_HOVER)
        h.feel_send(20.1)
        self.assertEqual(self.sent(), [])
        h.feel_send(20.2)
        self.assertEqual(self.sent(), [self.INK])
        self.assertIsNone(h.feel_wait(20.2))  # nothing more to wait for
        h.tablets.tip = True
        for t in (20.3, 21.0, 25.0):  # strokes: the pen plays by itself
            h.feel_near(t)
            h.feel_send(t)
        self.assertEqual(self.sent(), [])
        self.leave(h, 26.0)
        h.feel_send(27.0)
        self.assertEqual(self.sent(), [])
        self.approach(h, 28.0)
        h.feel_send(28.2)
        self.assertEqual(self.sent(), [self.INK])
        self.assertEqual(h.stats.armed, 2)
        self.assertEqual(self.lines.count("haptics: the pen's ink waveform armed"), 1)

    def test_armed_again_on_a_new_link(self):
        h = self.haptics()
        self.approach(h, 19.0)
        h.feel_send(20.0)  # no link yet
        self.connect(0x64)
        h.follow_hid(20.0)
        self.assertAlmostEqual(h.feel_wait(20.5), pend.ARM_SETTLE - 0.5)
        h.feel_send(21.0)
        self.assertEqual(self.sent(), [])
        h.feel_send(21.3)
        self.assertEqual(self.sent(), [self.INK])
        # the link drops while the pen is near and is back with a new device
        h.link_changed(False)
        self.assertIsNone(h.feel_wait(22.0))
        h.link_changed(True)
        os.rmdir(os.path.join(self.hids, "0005:045E:0C0F.0064"))
        self.connect(0x65)
        self.assertTrue(h.follow_hid(22.0))
        self.assertIn("haptics: pen link 2.0 s, writing feel: armed once", self.lines)
        h.feel_send(23.0)
        self.assertEqual(self.sent(), [])
        h.feel_send(23.3)
        self.assertEqual(self.sent(), [self.INK])

    def test_a_failed_write_is_tried_again_not_at_once(self):
        h = self.haptics()
        self.connect(0x64)
        h.follow_hid(0.0)
        self.approach(h, 10.0)
        node, h.hidraw = h.hidraw, lambda: os.path.join(self.d.name, "gone", "hidraw1")
        h.feel_send(10.2)
        self.assertEqual((h.stats.failed, h.stats.armed), (1, 0))
        self.assertTrue(h.stats.error)
        self.assertAlmostEqual(h.feel_wait(10.2), pend.ARM_RETRY)
        h.hidraw = node
        h.feel_send(10.3)
        self.assertEqual(self.sent(), [])
        h.feel_send(11.3)
        self.assertEqual(self.sent(), [self.INK])

    def test_the_setting_changes(self):
        h = self.haptics()
        self.connect(0x64)
        h.follow_hid(0.0)
        self.approach(h, 10.0)
        h.feel_send(10.2)
        self.sent()
        self.conf("writing_feel = brush\nfeel_strength = 100\n")
        h.read_conf()
        h.feel_send(11.0)
        self.assertEqual(self.sent(), [bytes([0x41, 0, 255, 13, 0, 0, 0])])
        self.conf("writing_feel = brush\nfeel_strength = 20\n")
        h.read_conf()
        h.feel_send(12.0)
        self.assertEqual(self.sent(), [bytes([0x41, 0, 51, 13, 0, 0, 0])])
        # off: stopped once, also when the pen has left meanwhile
        self.leave(h, 12.5)
        self.conf("writing_feel = off\n")
        h.read_conf()
        h.feel_send(13.0)
        h.feel_send(13.1)
        self.assertEqual(self.sent(), [pend.STOP_REPORT])
        self.assertIsNone(h.feel_wait(13.1))
        self.approach(h, 14.0)
        h.feel_send(15.0)
        self.assertEqual(self.sent(), [])

    def test_off_reads_nothing_and_sends_nothing(self):
        self.conf("writing_feel = off\n")
        h = self.haptics()
        h.apps.look = lambda *a: None
        self.connect(0x64)
        h.tablets.scan(0.0)
        h.tick()
        self.assertFalse(h.tablets.open)
        self.assertIsNone(h.feel_wait(1e9))
        self.assertEqual(self.sent(), [])
        self.conf("writing_feel = ink\n")
        h.tick()
        self.assertTrue(h.tablets.open)

    def test_switched_on_while_the_pen_is_near(self):
        self.conf("writing_feel = off\n")
        h = self.haptics()
        self.connect(0x64)
        h.follow_hid(0.0)
        self.conf("writing_feel = ink\nfeel_strength = 100\n")
        h.read_conf()
        h.tablets.near = True  # as keys_down() finds it when the device is opened
        h.feel_near(10.0)
        h.feel_send(10.2)
        self.assertEqual(self.sent(), [self.INK])

    def test_armed_again_after_a_click_or_an_app_pulse(self):
        h = self.haptics()
        self.connect(0x64)
        h.follow_hid(0.0)
        self.approach(h, 10.0)
        h.feel_send(10.2)
        self.sent()
        click = pend.APP_WAVES["click"]
        h.app_pulse(click, 200, 11.0)
        h.feel_send(11.1)  # it still plays
        h.app_pulse(click, 200, 11.2)
        h.feel_send(11.4)
        self.assertEqual(self.sent(), [pend.manual_report(3, 200)] * 2)
        h.feel_send(11.5)
        self.assertEqual(self.sent(), [self.INK])
        now = pend.time.monotonic()
        h.click()
        self.assertGreaterEqual(h.last_pulse, now)
        self.assertEqual(self.sent(), [pend.manual_report(3, 255)])
        h.feel_send(h.last_pulse + 0.3)
        self.assertEqual(self.sent(), [self.INK])
        # the pen gone meanwhile: nothing, and nothing of ours left in it to stop
        h.app_pulse(click, 200, h.last_pulse + 10.0)
        self.sent()
        self.leave(h, h.last_pulse + 0.1)
        h.feel_send(h.last_pulse + 5.0)
        self.conf("writing_feel = off\n")
        h.read_conf()
        h.feel_send(h.last_pulse + 6.0)
        self.assertEqual(self.sent(), [])

    def test_a_pen_without_the_waveform(self):
        h = self.haptics()
        h.waves = pend.DEFAULT_WAVEFORMS[:3]
        self.connect(0x64)
        h.follow_hid(0.0)
        for t in (10.0, 20.0):
            self.approach(h, t)
            h.feel_send(t + 1.0)
        self.assertEqual(self.sent(), [])
        self.assertEqual(sum("no ink waveform" in l for l in self.lines), 1)

    def test_nothing_during_a_firmware_update(self):
        h = self.haptics()
        h.apps.look = lambda *a: None
        self.connect(0x64)
        h.follow_hid(0.0)
        with open(pend.FW_MARK, "w") as f:
            f.write("%d\n" % os.getpid())
        self.approach(h, 5.0)
        h.feel_send(6.0)
        self.assertEqual(self.sent(), [])
        self.assertIsNone(h.feel_wait(6.0))  # no busy loop meanwhile
        h.tick()
        self.assertIsNone(h.feel_wait(1e9))
        os.remove(pend.FW_MARK)
        h.fw_wanted = False
        h.chores_asked = True
        h.tick()
        h.feel_send(1e9)
        self.assertEqual(self.sent(), [self.INK])

    def test_chores_wait_for_a_settled_quiet_link_and_back_off(self):
        h = self.haptics()
        calls, asked = [], []

        def answer(node, data, size=None):
            calls.append((data[0], size))
            asked.append(data[0])
            if size is None:
                return True, 0.01, None
            if data[0] == pend.REPORT_WAVEFORMS:
                if asked.count(pend.REPORT_WAVEFORMS) == 1:
                    return None, 5.0, OSError(5, "Input/output error")  # uhid gave up
                return (
                    bytes([0x42]) + bytes(44) + struct.pack("<3H", *pend.DEFAULT_WAVEFORMS[:3]),
                    0.01,
                    None,
                )
            return bytes([0x41, 0, 255, 1, 0, 0]), 0.01, None

        saved = pend.feature_request
        pend.feature_request = answer
        try:
            self.connect(0x64)
            h.follow_hid(100.0)
            h.ask_chores(101.0)  # not yet settled
            self.assertEqual(calls, [])
            h.tablets.tip = True
            h.ask_chores(104.0)  # the tip is down: never while writing
            self.assertEqual(calls, [])
            h.tablets.tip = False
            h.last_pulse = 103.5
            h.ask_chores(104.0)  # a pulse half a second ago
            self.assertEqual(calls, [])
            h.ask_chores(105.0)
            self.assertEqual(calls, [(pend.REPORT_WAVEFORMS, 128)])
            self.assertTrue(any("did not answer feature 0x42" in l for l in self.lines))
            self.assertIsNone(h.waves)  # the built-in list meanwhile
            self.assertGreater(h.slow_until, 0)
            calls.clear()
            os.rmdir(os.path.join(self.hids, "0005:045E:0C0F.0064"))
            self.connect(0x65)
            h.follow_hid(110.0)
            h.ask_chores(115.0)  # backing off: nothing asked of the pen
            self.assertEqual(calls, [])
            h.slow_until = 0.0
            h.chores_asked = False
            h.fw_wanted = False
            h.ask_chores(116.0)
            self.assertEqual(calls[-2:], [(pend.REPORT_WAVEFORMS, 128), (pend.REPORT_HAPTIC, 16)])
            self.assertEqual(h.waves, pend.DEFAULT_WAVEFORMS[:3])
            self.assertTrue(h.auto_checked)  # it was at NONE: nothing written
            calls.clear()
            os.rmdir(os.path.join(self.hids, "0005:045E:0C0F.0065"))
            self.connect(0x66)
            h.follow_hid(120.0)
            h.ask_chores(125.0)  # all known: the next connections ask nothing
            self.assertEqual(calls, [])
        finally:
            pend.feature_request = saved

    def test_app_pulses(self):
        h = self.haptics()
        click = pend.APP_WAVES["click"]
        h.app_pulse(click, 200, 10.0)  # no pen yet
        self.connect(0x64)
        h.follow_hid(20.0)
        h.app_pulse(click, 200, 20.5)  # the link settling
        h.app_pulse(click, 200, 21.2)
        h.app_pulse(click, 90, 21.22)  # too close to the last
        h.app_pulse(pend.APP_WAVES["success"], 255, 21.3)
        with open(self.node, "rb") as f:
            self.assertEqual(f.read(), pend.manual_report(3, 200) + pend.manual_report(7, 255))
        self.assertEqual(
            h.stats.app, {"sent": 2, "too close together": 1, "held back while the link settled": 1}
        )
        h.follow_hid(21.3)
        os.rmdir(os.path.join(self.hids, "0005:045E:0C0F.0064"))
        self.connect(0x65)
        h.follow_hid(22.0)
        self.assertTrue(
            any(
                l.startswith(
                    "haptics: pen link 2.0 s, app pulses: 2 sent, 1 too close together, "
                    "1 held back while the link settled"
                )
                for l in self.lines
            ),
            self.lines,
        )
        # a click just now holds the app's back too (one pulse at a time)
        h.last_pulse = 30.0
        h.app_pulse(click, 100, 30.01)
        self.assertEqual(h.stats.app, {"too close together": 1})

    def test_app_pulse_budget(self):
        h = self.haptics()
        click = pend.APP_WAVES["click"]
        self.connect(0x64)
        h.follow_hid(10.0)
        t = 20.0
        for _ in range(40):  # one every 50 ms for 2 s: past APP_GAP, over the budget
            h.app_pulse(click, 100, t)
            t += 0.05
        sent = h.stats.app.get("sent", 0)
        # the burst, then APP_RATE a second
        self.assertLessEqual(sent, pend.APP_BURST + 2 * pend.APP_RATE + 1)
        self.assertGreaterEqual(sent, pend.APP_BURST)
        self.assertGreater(h.stats.app.get("over the budget", 0), 0)
        h.app_pulse(click, 100, t + 10.0)  # a pause refills it
        self.assertEqual(h.stats.app["sent"], sent + 1)

    def test_summary_text(self):
        st = pend.LinkStats(1.0)
        self.assertIsNone(st.summary(2.0))
        st.failed, st.error = 2, "No such device"
        self.assertEqual(
            st.summary(3.5),
            "haptics: pen link 2.5 s, writing feel: 2 failed (last error: No such device)",
        )
        st = pend.LinkStats(1.0)
        st.armed = 3
        st.count_app("sent")
        self.assertEqual(
            st.summary(2.0),
            "haptics: pen link 1.0 s, writing feel: armed 3 times, app pulses: 1 sent",
        )
        gap = pend.LinkStats(1.0, linked=False)
        gap.count_app("with no link")
        self.assertEqual(
            gap.summary(1.5), "haptics: no pen link for 0.5 s, app pulses: 1 with no link"
        )


class AppHaptics(unittest.TestCase):
    """The apps' socket: what a request may say, who may send one."""

    def test_requests(self):
        self.assertEqual(pend.app_request(b"pulse click 200"), (pend.WAVE_CLICK, 200))
        self.assertEqual(pend.app_request(b"pulse success 1\n"), (0x1009, 1))
        self.assertEqual(pend.app_request(b"pulse hover 255"), (pend.WAVE_HOVER, 255))
        for bad in (
            b"",
            b"pulse click",
            b"pulse click 0",
            b"pulse click 256",
            b"pulse ink 100",
            b"pulse eraser 100",
            b"pulse CLICK 100",
            b"pulse click -5",
            b"pulse click 1e2",
            b"buzz click 100",
            b"pulse click 100 now",
            b"pulse \xff 100",
            b"x" * 100,
        ):
            self.assertIsNone(pend.app_request(bad), bad)

    def test_conf(self):
        self.assertEqual(pend.app_conf(""), (True, None))
        self.assertEqual(pend.app_conf("app_haptics = off\n"), (False, None))
        self.assertEqual(
            pend.app_conf("app_haptics = maybe\napp_haptics_group = games # them\n"),
            (True, "games"),
        )

    def test_socket(self):
        with tempfile.TemporaryDirectory() as d:
            session = os.path.join(d, "duo-wc")
            os.mkdir(session)
            path = os.path.join(d, "duo2-pen", "haptics")
            lines = []
            saved = pend.log
            pend.log = lines.append
            try:
                a = pend.AppSocket(path, session, owner=os.getuid())
                a.look(0.0, True, None)
                st = os.stat(path)
                self.assertEqual((st.st_mode & 0o777, st.st_gid), (0o660, os.stat(session).st_gid))
                self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o711)
                c = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                c.sendto(b"pulse press 120", path)
                c.sendto(b"rm -rf /", path)
                self.assertEqual(a.requests(), [(pend.WAVE_PRESS, 120), None])
                self.assertEqual(a.requests(), [])
                a.look(1.0, True, None)  # not yet time to look again
                a.look(6.0, True, None)  # all as it should be: kept
                c.sendto(b"pulse click 9", path)
                self.assertEqual(a.requests(), [(pend.WAVE_CLICK, 9)])
                # a flood: a full read, then the socket rests
                c.setblocking(False)
                sent = 0
                for _ in range(500):
                    try:
                        c.sendto(b"pulse click 9", path)
                        sent += 1
                    except BlockingIOError:
                        break
                self.assertLess(sent, 500)  # the small buffer pushes back
                self.assertEqual(len(a.requests(7.0)), pend.APP_READ_MAX)
                self.assertIsNone(a.fileno(7.0 + pend.APP_FLOOD_PAUSE / 2))
                self.assertIsNotNone(a.fileno(7.0 + pend.APP_FLOOD_PAUSE))
                while a.requests(8.0):
                    pass
                a.look(12.0, True, "no-such-group-here")
                self.assertFalse(os.path.exists(path))
                self.assertIsNone(a.fileno())
                a.look(18.0, True, None)
                self.assertTrue(os.path.exists(path))
                a.look(24.0, False, None)  # app_haptics = off
                self.assertFalse(os.path.exists(path))
                c.close()
            finally:
                pend.log = saved
            self.assertIn("haptics: app pulses off (pen.conf)", lines)


class FirmwareCache(unittest.TestCase):
    def test_versions_go_to_the_cache(self):
        with tempfile.TemporaryDirectory() as d:
            tool = os.path.join(d, "pen-fw.py")
            with open(tool, "w") as f:
                f.write(
                    "import json, sys\nassert sys.argv[1:] == ['version', '--json']\n"
                    "print(json.dumps({'read_at': 1, 'components': [{'name': 'BLE', 'version': '5.148.139', "
                    "'component': 17, 'raw': 83924107, 'bank': 1}]}))\n"
                )
            cache = os.path.join(d, "cache", "firmware.json")
            old_mark = pend.FW_MARK
            pend.FW_MARK = os.path.join(d, "no-mark")
            try:
                self.assertTrue(pend.cache_firmware_versions(tool, cache))
            finally:
                pend.FW_MARK = old_mark
            import json

            with open(cache) as f:
                self.assertEqual(json.load(f)["components"][0]["version"], "5.148.139")
            self.assertEqual(os.stat(cache).st_mode & 0o777, 0o644)
            # a failing tool: nothing written, no exception
            with open(tool, "w") as f:
                f.write("import sys\nsys.exit(1)\n")
            os.remove(cache)
            self.assertFalse(pend.cache_firmware_versions(tool, cache))
            self.assertFalse(os.path.exists(cache))
            self.assertFalse(pend.cache_firmware_versions(os.path.join(d, "none.py"), cache))


if __name__ == "__main__":
    unittest.main()
