# SPDX-License-Identifier: Apache-2.0
"""duo2-pend's AutoBond pairing (rootfs/overlay/usr/local/sbin/duo2-pend): the pen's
address from its id (a SYNTHETIC key, never the stock HAL's), the reports, the stock
app's rules, the stale-key rule, the cache, and the engine against a fake kernel, duo2-touchd
and BlueZ.  touch/tests/run.sh"""

import errno
import importlib.machinery
import importlib.util
import json
import os
import socket
import stat
import struct
import tempfile
import time
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "..", "..", "rootfs", "overlay", "usr", "local", "sbin", "duo2-pend")
loader = importlib.machinery.SourceFileLoader("duo2_pend_ab", PATH)
spec = importlib.util.spec_from_loader("duo2_pend_ab", loader)
pend = importlib.util.module_from_spec(spec)
loader.exec_module(pend)

# Synthetic keys and placeholder ids and addresses, not a real device's. The vectors were
# computed once with openssl / sha1sum: SHA-1(key || the id reversed).
KEY1 = bytes(range(16))
KEY2 = bytes([0xA5] * 16)
VECTORS = (
    (KEY1, "01020304", "e85eae109606"),
    (KEY1, "78563412", "c426770ebb6f"),
    (KEY2, "deadbeef", "d57b80bd3d35"),
)
HOST = bytes.fromhex("001122334455")  # MSB first
PEN_ID = bytes.fromhex("01020304")


def in_range(pen_id=PEN_ID, paired=False, capable=True):
    info = (pend.INFO_PAIRED if paired else 0) | (pend.INFO_CAPABLE if capable else 0)
    return bytes([0x6E]) + pen_id + bytes(6) + bytes([info])


def ltk(addr_msb, key_type=pend.LTK_AUTHENTICATED, atype=2):
    """mgmt New Long Term Key: store hint, address and type, key type, central, enc size,
    ediv, rand, value (zeros: never a real key)."""
    return bytes([1]) + addr_msb[::-1] + bytes([atype, key_type, 0, 16]) + bytes(2 + 8 + 16)


def irk(rpa_msb, identity_msb, atype=2):
    """mgmt New IRK: store hint, RPA, identity address and type, value (zeros)."""
    return bytes([1]) + rpa_msb[::-1] + identity_msb[::-1] + bytes([atype]) + bytes(16)


class Derivation(unittest.TestCase):
    def test_vectors(self):
        for key, pid, want in VECTORS:
            self.assertEqual(pend.pen_static_address(key, bytes.fromhex(pid)).hex(), want)

    def test_a_static_random_address(self):
        for key, pid, _ in VECTORS:
            self.assertEqual(pend.pen_static_address(key, bytes.fromhex(pid))[0] & 0xC0, 0xC0)

    def test_sizes(self):
        with self.assertRaises(ValueError):
            pend.pen_static_address(KEY1[:15], PEN_ID)
        with self.assertRaises(ValueError):
            pend.pen_static_address(KEY1, PEN_ID[:3])

    def test_ab_address(self):
        static = bytes.fromhex("e85eae109606")
        ab = pend.ab_address(static, HOST)
        # XOR, then the top two bits 11
        self.assertEqual(ab.hex(), "e84f8c23d253")
        self.assertEqual(pend.ab_address(static, bytes(6)), static)
        self.assertEqual(pend.ab_address(bytes(6), bytes(6))[0], 0xC0)


class Reports(unittest.TestCase):
    def test_in_range(self):
        r = pend.parse_in_range(in_range(paired=True))
        self.assertEqual(r["pen_id"], PEN_ID)
        self.assertTrue(r["paired"] and r["capable"] and not r["public"])
        self.assertFalse(pend.parse_in_range(in_range(paired=False))["paired"])
        self.assertIsNone(pend.parse_in_range(in_range()[:11]))
        self.assertIsNone(pend.parse_in_range(b"\x6f" + in_range()[1:]))

    def test_tk_report_is_the_hals(self):
        static = bytes.fromhex("c0a1a2a3a4a5")
        tk = bytes(range(0x10, 0x20))  # as SMP and mgmt hold it: LSB first
        r = pend.tk_report(PEN_ID, static, tk)
        self.assertEqual(len(r), 28)
        self.assertEqual(r[0], 0x6F)
        self.assertEqual(r[1:5], PEN_ID)  # as 0x6e carried it
        self.assertEqual(r[5:11], static[::-1])  # LSB first
        self.assertEqual(r[11], 0)  # the type
        self.assertEqual(r[12:], tk)  # as SMP holds it (the HAL reverses it twice)
        with self.assertRaises(ValueError):
            pend.tk_report(PEN_ID, static, tk[:15])

    def test_oob_params(self):
        ab = bytes.fromhex("c0a1a2a3a4a5")
        tk = bytes(range(16))
        p = pend.oob_params(ab, tk)
        self.assertEqual(len(p), 71)  # mgmt's extended form
        self.assertEqual(p[:6], ab[::-1])
        self.assertEqual(p[6], pend.BDADDR_LE_RANDOM)
        self.assertEqual(p[7:23], bytes(16))  # P-192 hash: zero
        self.assertEqual(p[23:39], tk)  # P-192 randomizer: the TK
        self.assertEqual(p[39:], bytes(32))  # no P-256 data
        self.assertEqual(pend.oob_params(ab, None)[23:39], bytes(16))


class Rules(unittest.TestCase):
    def test_the_stock_rule(self):
        self.assertEqual(pend.ab_rule(False, False), "pair")
        self.assertEqual(pend.ab_rule(False, True), "pair")
        self.assertEqual(pend.ab_rule(True, True), "watch")
        self.assertEqual(pend.ab_rule(True, False), "forget")
        # a report right after a pairing may predate it
        self.assertEqual(pend.ab_rule(True, False, since_pairing=2.0), "settle")
        self.assertEqual(pend.ab_rule(True, False, since_pairing=60.0), "forget")

    def test_gate(self):
        ok = dict(
            active=True,
            powered=True,
            discovering=False,
            busy=False,
            have_key=True,
            method="oob",
            retry_in=0.0,
        )
        self.assertIsNone(pend.ab_gate(**ok))
        for k, v, word in (
            ("active", False, "dark or locked"),
            ("powered", False, "Bluetooth is off"),
            ("discovering", True, "discovering"),
            ("busy", True, "running"),
            ("have_key", False, "no AutoBond key"),
            ("method", None, "LE legacy OOB"),
            ("retry_in", 10.0, "failed attempt"),
        ):
            self.assertIn(word, pend.ab_gate(**dict(ok, **{k: v})))

    def test_stale(self):
        self.assertEqual(pend.stale_due(500.0, None), "drop")
        self.assertEqual(pend.stale_due(500.0, 400.0), "held")
        self.assertEqual(pend.stale_due(800.0, 400.0), "drop")

    def test_screen(self):
        self.assertTrue(pend.screen_active({"lit": ["DSI-1"], "locked": False}))
        self.assertFalse(pend.screen_active({"lit": [], "locked": False}))
        self.assertFalse(pend.screen_active({"lit": ["DSI-1"], "locked": True}))
        self.assertFalse(pend.screen_active({"lit": ["DSI-1"], "blanked": True}))
        self.assertFalse(pend.screen_active({"lit": ["DSI-1"], "ambient": "peek"}))
        self.assertFalse(pend.screen_active(None))


class Files(unittest.TestCase):
    def test_cache(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "autobond.json")
            self.assertEqual(pend.load_cache(path), {})
            pens = {"c0a1a2a3a4a5": {"ab": "c1b2b3b4b5b6", "identity": "c0a1a2a3a4a5"}}
            pend.save_cache(pens, path)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(pend.load_cache(path), pens)
            with open(path, "w") as f:
                f.write("{not json")
            self.assertEqual(pend.load_cache(path), {})
            with open(path, "w") as f:
                json.dump({"pens": {"short": {"ab": "x"}, "c0a1a2a3a4a5": "x"}}, f)
            self.assertEqual(pend.load_cache(path), {})

    def test_key(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "autobond.key")
            uid = os.getuid()
            self.assertIsNone(pend.read_key(path, uid))
            fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.write(fd, KEY1)
            os.close(fd)
            self.assertEqual(pend.read_key(path, uid), KEY1)
            self.assertIsNone(pend.read_key(path, uid + 1))  # another owner's
            os.chmod(path, 0o644)
            self.assertIsNone(pend.read_key(path, uid))  # readable by others
            os.chmod(path, 0o600)
            with open(path, "ab") as f:
                f.write(b"x")
            self.assertIsNone(pend.read_key(path, uid))  # not 16 bytes

    def test_bluez_devices(self):
        objects = {
            "type": "a{oa{sa{sv}}}",
            "data": [
                {
                    "/org/bluez/hci0": {"org.bluez.Adapter1": {}},
                    "/org/bluez/hci0/dev_C0_00_00_00_00_A5": {
                        "org.bluez.Device1": {
                            "Address": {"type": "s", "data": "C0:00:00:00:00:A5"},
                            "Paired": {"type": "b", "data": True},
                            "Connected": {"type": "b", "data": False},
                        }
                    },
                }
            ],
        }
        self.assertEqual(
            pend.bluez_devices(objects),
            [("/org/bluez/hci0/dev_C0_00_00_00_00_A5", "C0:00:00:00:00:A5", True, False)],
        )
        self.assertEqual(pend.bluez_devices({}), [])


# --- the engine against fakes -----------------------------------------------------------------


def read_info(addr_le, settings):
    """mgmt Read Info's return parameters: address, version, manufacturer, supported and
    current settings, class, names."""
    return addr_le + bytes(3) + struct.pack("<II", 0x1FFFF, settings) + bytes(3 + 249 + 11)


class FakeMgmt:
    def __init__(self, oob_status=0, settings=None, links=()):
        self.commands = []  # (op, index, params)
        self.sent = []
        self.oob_status = oob_status
        self.settings = settings  # Read Info's current settings (None: an empty answer)
        self.links = list(links)  # Get Connections: (addr LSB first, type)
        self.backlog = []

    def command(self, op, index, params=b"", timeout=3.0):
        self.commands.append((op, index, bytes(params)))
        if op == pend.OP_ADD_REMOTE_OOB_DATA:
            return self.oob_status, params[:7]
        if op == pend.OP_READ_INDEX_LIST:
            return 0, struct.pack("<HH", 1, 0)
        if op == pend.OP_READ_INFO and self.settings is not None:
            return 0, read_info(HOST[::-1], self.settings)
        if op == pend.OP_GET_CONNECTIONS:
            return 0, struct.pack("<H", len(self.links)) + b"".join(
                a + bytes([t]) for a, t in self.links
            )
        return 0, b""

    def send(self, op, index, params=b""):
        self.sent.append((op, index, bytes(params)))

    def ops(self):
        return [c[0] for c in self.commands]


class FailingMgmt(FakeMgmt):
    """A mgmt socket that fails (OSError) at the commands named."""

    def __init__(self, fail=(), **kw):
        super().__init__(**kw)
        self.fail = set(fail)

    def command(self, op, index, params=b"", timeout=3.0):
        if op in self.fail:
            raise OSError(errno.EBADF, "mgmt socket failed")
        return super().command(op, index, params, timeout)


class FakeScreen:
    active = True


class FakePend:
    def __init__(self, mgmt, bondable=False):
        self.m = mgmt
        self.adapters = {
            0: {
                "addr": HOST[::-1],
                "powered": True,
                "settings": 0x01 | (pend.SETTING_BONDABLE if bondable else 0),
            }
        }
        self.devices = {0: {}}
        self.pens_up = set()
        self.connected = set()
        self.screen = FakeScreen()
        self.paired = []

        self.ready = True
        self.monitor = object()  # the HCI monitor is there

    def adapter(self):
        return 0, self.adapters[0]

    def host_ready(self, _now):
        return self.ready

    def connections(self, _index):
        return self.m.links

    def pen_paired(self, addrs):
        self.paired.append(addrs)


class FakeLink:
    def __init__(self, err=None):
        self.err = err
        self.reports = []

    def send_tk(self, report):
        self.reports.append(bytes(report))
        return self.err


class FakeBluez:
    def __init__(self, devices=()):
        self.devs = list(devices)  # (path, address, paired, connected)
        self.removed = []
        self.trusted = []

    def devices(self):
        return list(self.devs)

    def find(self, addr_msb):
        want = pend.addr_str(addr_msb)
        return [d for d in self.devs if d[1] == want]

    def remove(self, path):
        self.removed.append(path)
        self.devs = [d for d in self.devs if d[0] != path]
        return None

    def trust(self, path):
        self.trusted.append(path)
        return None

    def restart(self):
        self.restarts = getattr(self, "restarts", 0) + 1


class ManualChores:
    """The worker thread's chores, run when the test says so."""

    def __init__(self):
        self.jobs = []

    def submit(self, name, fn):
        self.jobs.append((name, fn))
        return True

    def run(self):
        jobs, self.jobs = self.jobs, []
        for _name, fn in jobs:
            fn()


class Engine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.key_path = os.path.join(self.tmp.name, "autobond.key")
        fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT, 0o600)
        os.write(fd, KEY1)
        os.close(fd)
        self.cache = os.path.join(self.tmp.name, "autobond.json")
        self.static = bytes.fromhex("e85eae109606")  # KEY1, PEN_ID
        self.ab = pend.ab_address(self.static, HOST)
        self.old_jw = pend.AB_JUSTWORKS
        pend.AB_JUSTWORKS = os.path.join(self.tmp.name, "no-such-file")
        self.old_sleep = pend.time.sleep
        pend.time.sleep = lambda _s: None
        self.old_log = pend.log
        pend.log = lambda _m: None

    def tearDown(self):
        pend.AB_JUSTWORKS = self.old_jw
        pend.time.sleep = self.old_sleep
        pend.log = self.old_log
        self.tmp.cleanup()

    def engine(self, mgmt=None, link=None, bluez=None, bondable=False):
        mgmt = mgmt or FakeMgmt()
        fp = FakePend(mgmt, bondable)
        ab = pend.AutoBond(
            fp,
            link=link or FakeLink(),
            bluez=bluez or FakeBluez(),
            chores=pend.Chores(threaded=False, prefix="AutoBond"),
            cache_path=self.cache,
            key_path=self.key_path,
        )
        ab.key_owner = os.getuid()
        ab.probe_kernel(0)
        return ab, fp, mgmt

    def test_the_kernel_probe(self):
        ab, _fp, mgmt = self.engine()
        self.assertTrue(ab.oob[0])
        self.assertEqual(
            mgmt.ops()[:2], [pend.OP_ADD_REMOTE_OOB_DATA, pend.OP_REMOVE_REMOTE_OOB_DATA]
        )
        ab2, _fp2, _m2 = self.engine(FakeMgmt(oob_status=0x0D))
        self.assertFalse(ab2.oob[0])
        self.assertIsNone(ab2.method(0))

    def pair_until_sent(self, ab, mgmt, link, now=100.0):
        mgmt.commands.clear()
        ab.in_range(in_range(), now)
        self.assertIsNotNone(ab.attempt)
        return ab.attempt

    def test_a_new_pen_is_paired_as_stock(self):
        link = FakeLink()
        manual = ("/org/bluez/hci0/dev_static", pend.addr_str(self.static), True, False)
        bluez = FakeBluez([manual])
        ab, fp, mgmt = self.engine(link=link, bluez=bluez)
        a = self.pair_until_sent(ab, mgmt, link)
        # the TK into the kernel for the AutoBond address, bondable on, Pair Device
        op, _i, params = mgmt.commands[0]
        self.assertEqual(op, pend.OP_ADD_REMOTE_OOB_DATA)
        self.assertEqual(params[:6], self.ab[::-1])
        tk = params[23:39]
        self.assertNotEqual(tk, bytes(16))
        self.assertEqual(mgmt.commands[1], (pend.OP_SET_BONDABLE, 0, b"\x01"))
        self.assertEqual(
            mgmt.sent[-1],
            (pend.OP_PAIR_DEVICE, 0, self.ab[::-1] + bytes([pend.BDADDR_LE_RANDOM, 0x03])),
        )
        # the same TK to the pen, through duo2-touchd, as the HAL lays out 0x6f
        self.assertEqual(link.reports, [pend.tk_report(PEN_ID, self.static, tk)])
        # the kernel's keys: the identity is the AutoBond address (no IRK)
        ab.new_ltk(ltk(self.ab))
        mgmt.commands.clear()
        new = ("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, True)
        bluez.devs.append(new)
        ab.pair_complete(0)
        self.assertIsNone(ab.attempt)
        self.assertIsNone(a.tk)  # wiped
        # the OOB entry removed, bondable off again (still on: nobody else switched it)
        self.assertEqual(
            mgmt.commands,
            [
                (pend.OP_REMOVE_REMOTE_OOB_DATA, 0, self.ab[::-1] + bytes([pend.BDADDR_LE_RANDOM])),
                (pend.OP_READ_INFO, 0, b""),
                (pend.OP_SET_BONDABLE, 0, b"\x00"),
            ],
        )
        cache = pend.load_cache(self.cache)
        self.assertEqual(cache[self.static.hex()]["ab"], self.ab.hex())
        self.assertEqual(cache[self.static.hex()]["host"], HOST.hex())
        self.assertEqual(stat.S_IMODE(os.stat(self.cache).st_mode), 0o600)
        # trusted, the manual bond removed, the link counted as the pen's
        self.assertEqual(bluez.trusted, ["/org/bluez/hci0/dev_ab"])
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_static"])
        self.assertIn(self.ab[::-1], fp.paired[-1])
        # a report just after the pairing says nothing about it
        ab.in_range(in_range(paired=False), time.monotonic())
        self.assertIn(self.static.hex(), ab.pens)

    def test_bondable_already(self):
        ab, _fp, mgmt = self.engine(bondable=True)
        self.pair_until_sent(ab, mgmt, None)
        self.assertNotIn(pend.OP_SET_BONDABLE, mgmt.ops())
        mgmt.commands.clear()
        ab.pair_complete(0)
        self.assertNotIn(pend.OP_SET_BONDABLE, mgmt.ops())

    def test_identity_is_the_static_address(self):
        # the pen gives its static address as identity: the manual bond is the new bond
        manual = ("/org/bluez/hci0/dev_static", pend.addr_str(self.static), True, True)
        bluez = FakeBluez([manual])
        ab, _fp, mgmt = self.engine(bluez=bluez)
        self.pair_until_sent(ab, mgmt, None)
        # (the kernel keeps no such IRK for a static AutoBond address: an RPA's case)
        ab.new_irk(irk(self.ab, self.static))
        ab.new_ltk(ltk(self.static))
        ab.pair_complete(0)
        self.assertEqual(bluez.trusted, ["/org/bluez/hci0/dev_static"])
        self.assertEqual(bluez.removed, [])
        self.assertEqual(ab.pens[self.static.hex()]["identity"], self.static.hex())

    def test_a_timeout_cancels_and_waits(self):
        bluez = FakeBluez()
        ab, _fp, mgmt = self.engine(bluez=bluez)
        a = self.pair_until_sent(ab, mgmt, None, now=time.monotonic())
        bluez.devs.append(("/org/bluez/hci0/dev_half", pend.addr_str(self.ab), False, False))
        ab.tick(a.deadline + 0.1)
        self.assertIsNone(ab.attempt)
        self.assertEqual(mgmt.sent[-1], (pend.OP_CANCEL_PAIR_DEVICE, 0, self.ab[::-1] + bytes([2])))
        self.assertIn(pend.OP_REMOVE_REMOTE_OOB_DATA, mgmt.ops())
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_half"])
        self.assertEqual(ab.pens, {})
        # the next approach within AB_RETRY: not now
        mgmt.sent.clear()
        ab.in_range(in_range(), time.monotonic() + pend.AB_REPEAT + 1)
        self.assertIsNone(ab.attempt)
        self.assertEqual(mgmt.sent, [])

    def test_a_failure_status(self):
        ab, _fp, mgmt = self.engine()
        self.pair_until_sent(ab, mgmt, None)
        mgmt.sent.clear()
        ab.pair_complete(0x05)  # Authentication Failed
        self.assertIsNone(ab.attempt)
        self.assertEqual(ab.pens, {})
        self.assertEqual(mgmt.sent, [])  # answered: nothing to cancel

    def test_the_digitizer_refuses_the_key(self):
        ab, _fp, mgmt = self.engine()
        self.pair_until_sent(ab, mgmt, None)
        ab.tk_ack(11)
        self.assertIsNone(ab.attempt)
        self.assertEqual(mgmt.sent[-1][0], pend.OP_CANCEL_PAIR_DEVICE)

    def test_no_touchd(self):
        ab, _fp, mgmt = self.engine(link=FakeLink(err="duo2-touchd is not connected"))
        ab.in_range(in_range(), 100.0)
        self.assertIsNone(ab.attempt)
        self.assertEqual(mgmt.sent[-1][0], pend.OP_CANCEL_PAIR_DEVICE)

    def test_gated(self):
        ab, fp, mgmt = self.engine()
        fp.screen.active = False
        mgmt.commands.clear()
        ab.in_range(in_range(), 100.0)
        self.assertIsNone(ab.attempt)
        self.assertEqual(mgmt.commands, [])
        fp.screen.active = True
        ab.discovering.add(0)
        ab.in_range(in_range(), 200.0)
        self.assertIsNone(ab.attempt)
        ab.discovering.clear()
        os.unlink(self.key_path)
        ab.key = None
        ab.key_checked = 0.0
        ab.in_range(in_range(), 300.0)
        self.assertIsNone(ab.attempt)

    def test_the_same_report_again_is_the_same_approach(self):
        ab, _fp, mgmt = self.engine()
        self.pair_until_sent(ab, mgmt, None, now=100.0)
        ab.pair_complete(0x05)
        ab.failed_at = -1e9
        ab.in_range(in_range(), 101.0)  # within AB_REPEAT: ignored
        self.assertIsNone(ab.attempt)
        ab.in_range(in_range(), 103.0)
        self.assertIsNotNone(ab.attempt)

    def cached_engine(self, bluez=None):
        ab, fp, mgmt = self.engine(bluez=bluez)
        ab.pens = {
            self.static.hex(): {
                "ab": self.ab.hex(),
                "identity": self.ab.hex(),
                "identity_type": 2,
                "host": HOST.hex(),
                "time": 0,
                "method": "oob",
            }
        }
        return ab, fp, mgmt

    def test_cached_and_not_paired_forgets(self):
        bluez = FakeBluez([("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False)])
        ab, _fp, mgmt = self.cached_engine(bluez)
        mgmt.commands.clear()
        ab.in_range(in_range(paired=False), 100.0)
        self.assertEqual(ab.pens, {})
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_ab"])
        self.assertIsNone(ab.attempt)  # stock: the next approach pairs
        self.assertEqual(pend.load_cache(self.cache), {})
        ab.in_range(in_range(paired=False), 110.0)
        self.assertIsNotNone(ab.attempt)

    def test_cached_paired_and_connected_is_left_alone(self):
        bluez = FakeBluez([("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, True)])
        ab, fp, mgmt = self.cached_engine(bluez)
        fp.pens_up.add((0, self.ab[::-1]))
        mgmt.commands.clear()
        ab.in_range(in_range(paired=True), 100.0)
        ab.tick(101.0)
        self.assertIsNone(ab.attempt)
        self.assertIn(self.static.hex(), ab.pens)
        self.assertEqual(bluez.removed, [])
        self.assertEqual(mgmt.commands, [])

    def test_cached_paired_and_not_connected_is_paired_anew(self):
        # AB_REPAIR: the pen does not come back through its AutoBond bond (measured)
        bluez = FakeBluez([("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False)])
        ab, _fp, mgmt = self.cached_engine(bluez)
        ab.load_key(0.0)
        ab.in_range(in_range(paired=True), 100.0)
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_ab"])
        self.assertNotIn(self.static.hex(), ab.pens)
        self.assertIsNone(ab.attempt)  # after the removal, at the next tick
        ab.tick(101.0)
        self.assertIsNotNone(ab.attempt)
        self.assertEqual(mgmt.sent[-1][0], pend.OP_PAIR_DEVICE)
        ab.new_ltk(ltk(self.ab))
        ab.pair_complete(0)
        self.assertIn(self.static.hex(), ab.pens)
        # not again within AB_REPAIR_GAP
        ab.paired_at.clear()
        ab.in_range(in_range(paired=True), 110.0)
        ab.tick(111.0)
        self.assertIsNone(ab.attempt)
        self.assertIn(self.static.hex(), ab.pens)

    def test_paired_anew_only_while_the_pen_is_near_and_the_screen_on(self):
        ab, fp, _mgmt = self.cached_engine()
        ab.load_key(0.0)
        ab.in_range(in_range(paired=True), 100.0)
        ab.tick(100.0 + pend.AB_REPAIR_WINDOW + 1)  # the removal took too long: gone
        self.assertIsNone(ab.attempt)
        ab2, fp2, _m2 = self.cached_engine()
        ab2.load_key(0.0)
        ab2.in_range(in_range(paired=True), 100.0)
        fp2.screen.active = False
        ab2.tick(101.0)
        self.assertIsNone(ab2.attempt)

    def test_a_failed_authentication_drops_the_bond(self):
        bluez = FakeBluez([("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False)])
        ab, _fp, _mgmt = self.cached_engine(bluez)
        ab.auth_failed(bytes(6), 100.0)  # another device's: nothing
        self.assertIn(self.static.hex(), ab.pens)
        ab.auth_failed(self.ab[::-1], 100.0)
        self.assertEqual(ab.pens, {})
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_ab"])
        # the next approach pairs
        ab.in_range(in_range(paired=True), 110.0)
        self.assertIsNotNone(ab.attempt)

    def test_a_failed_authentication_drops_at_most_every_few_minutes(self):
        ab, _fp, _mgmt = self.cached_engine()
        ab.last_drop = 290.0
        ab.auth_failed(self.ab[::-1], 300.0)
        self.assertIn(self.static.hex(), ab.pens)  # held
        ab.auth_failed(self.ab[::-1], 290.0 + pend.AB_DROP_GAP + 1)
        self.assertEqual(ab.pens, {})

    def test_the_pairings_own_failure_is_not_a_stale_bond(self):
        ab, _fp, mgmt = self.cached_engine()
        ab.pens = {}
        self.pair_until_sent(ab, mgmt, None)
        ab.pens["other"] = {"ab": self.ab.hex(), "identity": self.ab.hex()}
        ab.auth_failed(self.ab[::-1], 100.0)
        self.assertIn("other", ab.pens)

    def test_unpaired_and_prune(self):
        ab, _fp, _mgmt = self.cached_engine()
        ab.known.add(self.static.hex())  # paired here before
        ab.unpaired(bytes(6))
        self.assertIn(self.static.hex(), ab.pens)
        ab.unpaired(self.ab[::-1])
        self.assertEqual(ab.pens, {})
        # removed in Settings: the pen is new again (its next pairing is told)
        self.assertNotIn(self.static.hex(), ab.known)
        # our own drop: the entry goes first, the Device Unpaired after it changes nothing
        ab3, _fp3, _m3 = self.cached_engine()
        ab3.known.add(self.static.hex())
        ab3.forget(self.static.hex(), "test")
        ab3.unpaired(self.ab[::-1])
        self.assertIn(self.static.hex(), ab3.known)
        ab2, _fp2, _m2 = self.cached_engine()
        ab2.prune({(self.ab[::-1], 2)})
        self.assertIn(self.static.hex(), ab2.pens)
        ab2.prune(set())
        self.assertEqual(ab2.pens, {})

    def test_same_pen(self):
        ab, _fp, _mgmt = self.cached_engine()
        ab.pens[self.static.hex()]["identity"] = self.static.hex()
        self.assertEqual(ab.same_pen(self.static[::-1]), {self.static[::-1], self.ab[::-1]})
        self.assertEqual(ab.same_pen(bytes(6)), {bytes(6)})

    def test_just_works_diagnosis(self):
        ab, _fp, mgmt = self.engine()
        with open(pend.AB_JUSTWORKS, "w"):
            pass
        self.assertEqual(ab.method(0), "justworks")
        mgmt.commands.clear()
        ab.in_range(in_range(), 100.0)
        self.assertNotIn(pend.OP_ADD_REMOTE_OOB_DATA, mgmt.ops())
        ab.user_confirm(bytes(6), 2)  # another device: not answered
        self.assertNotEqual(mgmt.sent[-1][0], pend.OP_USER_CONFIRM_REPLY)
        ab.user_confirm(self.ab[::-1], 2)
        self.assertEqual(mgmt.sent[-1], (pend.OP_USER_CONFIRM_REPLY, 0, self.ab[::-1] + b"\x02"))

    # -- review round 1 -----------------------------------------------------------------------
    def test_nothing_is_done_while_dark_locked_or_bluetooth_off(self):
        # a cached pen that says "not paired" (forget) or whose link is down (pair anew):
        # with the screen dark or locked, or Bluetooth off, its bond and its entry stay
        for paired in (False, True):
            for what in ("screen", "bluetooth"):
                dev = ("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False)
                bluez = FakeBluez([dev])
                ab, fp, mgmt = self.cached_engine(bluez)
                ab.load_key(0.0)
                if what == "screen":
                    fp.screen.active = False
                else:
                    fp.adapters[0]["powered"] = False
                mgmt.commands.clear()
                ab.in_range(in_range(paired=paired), 100.0)
                ab.tick(100.5)
                self.assertIn(self.static.hex(), ab.pens, (paired, what))
                self.assertEqual(bluez.removed, [], (paired, what))
                self.assertIsNone(ab.attempt)
                self.assertIsNone(ab.repair)
                self.assertEqual(mgmt.commands, [])
                self.assertEqual(mgmt.sent, [])
                # the same report once the screen is unlocked and Bluetooth on: acted on
                fp.screen.active = True
                fp.adapters[0]["powered"] = True
                ab.in_range(in_range(paired=paired), 101.0)
                self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_ab"], (paired, what))

    def test_a_failed_authentication_while_locked_keeps_the_bond(self):
        bluez = FakeBluez([("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False)])
        ab, fp, _mgmt = self.cached_engine(bluez)
        fp.screen.active = False
        ab.auth_failed(self.ab[::-1], 100.0)
        self.assertIn(self.static.hex(), ab.pens)
        self.assertEqual(bluez.removed, [])

    def test_a_pen_that_cannot_autobond_is_left_alone(self):
        ab, _fp, mgmt = self.engine()
        mgmt.commands.clear()
        ab.in_range(in_range(capable=False), 100.0)
        self.assertIsNone(ab.attempt)
        self.assertEqual(mgmt.commands, [])
        ab2, _fp2, _m2 = self.cached_engine()
        ab2.in_range(in_range(paired=False, capable=False), 100.0)
        self.assertIn(self.static.hex(), ab2.pens)

    def test_only_the_pens_key_counts(self):
        # another device pairs during the attempt: its key is not the pen's
        other = bytes.fromhex("c01122334455")
        ab, _fp, mgmt = self.engine()
        self.pair_until_sent(ab, mgmt, None)
        ab.new_irk(irk(other, other))  # its RPA is not the AutoBond address
        ab.new_ltk(ltk(other))
        self.assertIsNone(ab.attempt.identity)
        self.assertEqual(ab.attempt.ltk_types, set())
        ab.new_ltk(ltk(self.ab))
        ab.pair_complete(0)
        self.assertEqual(ab.pens[self.static.hex()]["identity"], self.ab.hex())
        self.assertNotIn(other[::-1], ab.pen_addrs())

    def test_an_unauthenticated_key_fails_the_pairing(self):
        # a device at the AutoBond address that did not take the TK (Just Works)
        dev = ("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, True)
        bluez = FakeBluez()
        ab, _fp, mgmt = self.engine(bluez=bluez)
        self.pair_until_sent(ab, mgmt, None)
        ab.new_ltk(ltk(self.ab, key_type=0))
        bluez.devs.append(dev)
        ab.pair_complete(0)
        self.assertIsNone(ab.attempt)
        self.assertEqual(ab.pens, {})
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_ab"])
        self.assertEqual(bluez.trusted, [])
        # "Already Paired" (no new key at all): not the out-of-band pairing either
        ab.failed_at = -1e9
        self.pair_until_sent(ab, mgmt, None, now=200.0)
        ab.pair_complete(0x13)
        self.assertEqual(ab.pens, {})

    def test_a_pairing_waits_until_the_old_bond_is_gone(self):
        chores = ManualChores()
        dev = ("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False)
        bluez = FakeBluez([dev])
        ab, _fp, mgmt = self.cached_engine(bluez)
        ab.chores = chores
        ab.in_range(in_range(paired=False), 100.0)  # forget: the removal is queued
        self.assertEqual(ab.pens, {})
        ab.in_range(in_range(paired=False), 110.0)  # pair: not before it is gone
        self.assertIsNone(ab.attempt)
        chores.run()
        self.assertEqual(bluez.removed, ["/org/bluez/hci0/dev_ab"])
        ab.in_range(in_range(paired=False), 120.0)
        self.assertIsNotNone(ab.attempt)
        # a failed attempt's removal: the next one waits for it too
        ab.tick(ab.attempt.deadline + 0.1)
        self.assertTrue(ab.removal_pending([self.ab]))
        ab.failed_at = -1e9
        ab.in_range(in_range(paired=False), 140.0)
        self.assertIsNone(ab.attempt)
        chores.run()
        self.assertFalse(ab.removal_pending([self.ab]))

    def test_a_second_removal_is_not_dropped(self):
        chores = ManualChores()
        other = bytes.fromhex("c0aabbccddee")
        bluez = FakeBluez(
            [
                ("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, False),
                ("/org/bluez/hci0/dev_other", pend.addr_str(other), True, False),
            ]
        )
        ab, _fp, _mgmt = self.cached_engine(bluez)
        ab.chores = chores
        ab.pens["c0a0a0a0a0a0"] = {"ab": other.hex(), "identity": other.hex()}
        ab.forget(self.static.hex(), "test")
        ab.forget("c0a0a0a0a0a0", "test")
        chores.run()
        self.assertEqual(
            sorted(bluez.removed), ["/org/bluez/hci0/dev_ab", "/org/bluez/hci0/dev_other"]
        )

    def test_a_new_socket_ends_the_attempt_on_it(self):
        ab, _fp, mgmt = self.engine()
        a = self.pair_until_sent(ab, mgmt, None)
        new = FakeMgmt(settings=0x01 | pend.SETTING_BONDABLE)
        fp2 = FakePend(new)
        ab.attach(fp2)
        self.assertIsNone(ab.attempt)
        self.assertIsNone(a.tk)
        self.assertEqual(new.sent[0][0], pend.OP_CANCEL_PAIR_DEVICE)
        self.assertEqual(
            new.ops(),
            [pend.OP_REMOVE_REMOTE_OOB_DATA, pend.OP_READ_INFO, pend.OP_SET_BONDABLE],
        )
        self.assertEqual(new.commands[-1][2], b"\x00")

    def test_a_failing_socket_leaves_the_cleanup_to_the_next(self):
        ab, fp, mgmt = self.engine()
        a = self.pair_until_sent(ab, mgmt, None)
        broken = FailingMgmt(fail={pend.OP_REMOVE_REMOTE_OOB_DATA})
        fp.m = broken
        ab.finish(False, "the screen went dark or locked")
        self.assertIsNone(ab.attempt)
        self.assertIsNone(a.tk)  # wiped at once, whatever the socket does
        self.assertIs(ab.unclean, a)
        self.assertEqual([o for o, _i, _p in broken.sent], [pend.OP_CANCEL_PAIR_DEVICE])
        # the next socket does the rest, once: no second cancel
        new = FakeMgmt(settings=0x01 | pend.SETTING_BONDABLE)
        ab.attach(FakePend(new))
        self.assertIsNone(ab.unclean)
        self.assertEqual(new.sent, [])
        self.assertEqual(
            new.ops(), [pend.OP_REMOVE_REMOTE_OOB_DATA, pend.OP_READ_INFO, pend.OP_SET_BONDABLE]
        )
        self.assertEqual(new.commands[-1][2], b"\x00")
        # and again only when that one fails too
        ab.attach(FakePend(FakeMgmt()))
        self.assertIsNone(ab.unclean)

    def test_a_socket_failing_mid_setup(self):
        ab, fp, _mgmt = self.engine()
        fp.m = FailingMgmt(fail={pend.OP_SET_BONDABLE, pend.OP_REMOVE_REMOTE_OOB_DATA})
        with self.assertRaises(OSError):
            ab.in_range(in_range(), 100.0)
        self.assertIsNone(ab.attempt)
        a = ab.unclean
        self.assertIsNotNone(a)
        self.assertIsNone(a.tk)
        new = FakeMgmt()
        ab.attach(FakePend(new))
        self.assertEqual(new.ops(), [pend.OP_REMOVE_REMOTE_OOB_DATA])
        self.assertIsNone(ab.unclean)

    def test_bondable_is_left_as_someone_else_set_it(self):
        on = 0x01 | pend.SETTING_BONDABLE
        # bluetoothd switched it off and on again during the attempt: its wish, kept
        ab, _fp, mgmt = self.engine(FakeMgmt(settings=on))
        self.pair_until_sent(ab, mgmt, None)
        ab.settings_changed(0, 0x01)
        ab.settings_changed(0, on)
        mgmt.commands.clear()
        ab.new_ltk(ltk(self.ab))
        ab.pair_complete(0)
        self.assertNotIn(pend.OP_SET_BONDABLE, mgmt.ops())
        # switched off meanwhile: nothing to restore
        os.unlink(self.cache)
        ab2, _fp2, mgmt2 = self.engine(FakeMgmt(settings=0x01))
        self.pair_until_sent(ab2, mgmt2, None)
        ab2.settings_changed(0, 0x01)
        mgmt2.commands.clear()
        ab2.pair_complete(0x05)
        self.assertNotIn(pend.OP_SET_BONDABLE, mgmt2.ops())

    def test_a_new_pen_is_announced_a_repairing_is_not(self):
        told = []
        old = pend.desktop_notify
        pend.desktop_notify = lambda summary, body: told.append(summary) or True
        try:
            ab, _fp, mgmt = self.engine()
            self.pair_until_sent(ab, mgmt, None)
            ab.new_ltk(ltk(self.ab))
            ab.pair_complete(0)
            self.assertEqual(told, ["Pen paired"])
            # the same pen paired anew (its link did not come back): silent
            ab.paired_at.clear()
            ab.in_range(in_range(paired=True), 200.0)
            ab.tick(200.5)
            self.assertIsNotNone(ab.attempt)
            ab.new_ltk(ltk(self.ab))
            ab.pair_complete(0)
            self.assertEqual(told, ["Pen paired"])
            # dropped (the pen lost the bond), then paired at its next approach: silent too
            ab.paired_at.clear()
            ab.in_range(in_range(paired=False), 300.0)
            ab.in_range(in_range(paired=False), 310.0)
            ab.new_ltk(ltk(self.ab))
            ab.pair_complete(0)
            self.assertIn(self.static.hex(), ab.pens)
            self.assertEqual(told, ["Pen paired"])
        finally:
            pend.desktop_notify = old

    def test_a_bond_bluetoothd_shows_late_is_trusted_later(self):
        bluez = FakeBluez()
        ab, _fp, mgmt = self.engine(bluez=bluez)
        self.pair_until_sent(ab, mgmt, None)
        ab.new_ltk(ltk(self.ab))
        ab.pair_complete(0)
        self.assertEqual(bluez.trusted, [])
        when = ab.trust_later[2]
        ab.tick(when - 1.0)
        self.assertIsNotNone(ab.trust_later)  # not yet
        bluez.devs.append(("/org/bluez/hci0/dev_ab", pend.addr_str(self.ab), True, True))
        ab.tick(when)
        self.assertEqual(bluez.trusted, ["/org/bluez/hci0/dev_ab"])
        self.assertIsNone(ab.trust_later)

    def test_a_late_bond_is_not_looked_for_without_end_nor_once_forgotten(self):
        for forget in (True, False):
            bluez = FakeBluez()
            ab, _fp, mgmt = self.engine(bluez=bluez)
            self.pair_until_sent(ab, mgmt, None)
            ab.new_ltk(ltk(self.ab))
            ab.pair_complete(0)
            if forget:
                ab.unpaired(self.ab[::-1])
            looks = 0
            while ab.trust_later is not None:
                looks += 1
                self.assertLessEqual(looks, pend.AB_TRUST_TRIES)
                ab.tick(ab.trust_later[2])
            self.assertEqual(looks, 1 if forget else pend.AB_TRUST_TRIES)

    def test_the_timeout_is_no_option_of_busctl(self):
        argv = pend.notify_argv("Sum", "Body")
        self.assertEqual(argv[-1], "-1")
        self.assertLess(argv.index("--"), argv.index("call"))

    def test_a_malformed_cache_entry_is_skipped(self):
        good = {"ab": self.ab.hex(), "identity": self.ab.hex()}
        with open(self.cache, "w") as f:
            json.dump(
                {
                    "pens": {
                        self.static.hex(): good,
                        "c0a0a0a0a0a0": {"ab": self.ab.hex(), "identity": 5},
                        "c0a0a0a0a0a1": {"ab": "zz" * 6},
                        "zzzzzzzzzzzz": {"ab": self.ab.hex()},
                    }
                },
                f,
            )
        pens = pend.load_cache(self.cache)
        self.assertEqual(pens, {self.static.hex(): good})
        ab, _fp, _mgmt = self.engine()
        ab.prune({(self.ab[::-1], 2)})
        self.assertEqual(list(ab.pens), [self.static.hex()])


RPA = bytes.fromhex("5a1122334466")  # MSB first: the top bits 01


class Privacy(Engine):
    """LE privacy on: the pen has our IRK and reconnects by itself."""

    def setUp(self):
        super().setUp()
        self.ab2 = pend.ab_address(self.static, RPA)
        self.old_mark = pend.PRIVACY_MARK, pend.STORAGE
        pend.STORAGE = os.path.join(self.tmp.name, "bluetooth")
        pend.PRIVACY_MARK = os.path.join(self.tmp.name, "d", "le-privacy")
        self.old_conf, pend.BT_CONF = pend.BT_CONF, os.path.join(self.tmp.name, "main.conf")

    def tearDown(self):
        pend.PRIVACY_MARK, pend.STORAGE = self.old_mark
        pend.BT_CONF = self.old_conf
        super().tearDown()

    def private(self, cached=None, bluez=None, up=False):
        ab, fp, mgmt = self.engine(bluez=bluez)
        fp.adapters[0].update(
            host=RPA[::-1], settings=0x01 | pend.SETTING_PRIVACY, supported=pend.SETTING_PRIVACY
        )
        if cached is not None:
            ab.pens = {
                self.static.hex(): {"ab": self.ab2.hex(), "identity": self.ab2.hex(), "irk": cached}
            }
        if up:
            fp.pens_up.add((0, self.ab2[::-1]))
        return ab, fp, mgmt

    def test_paired_from_the_private_address(self):
        ab, _fp, mgmt = self.private()
        ab.in_range(in_range(), 100.0)
        self.assertEqual(ab.attempt.ab, self.ab2)
        self.assertEqual(mgmt.sent[-1][2][:6], self.ab2[::-1])
        ab.new_ltk(ltk(self.ab2))
        ab.pair_complete(0)
        self.assertTrue(pend.load_cache(self.cache)[self.static.hex()]["irk"])

    def test_waits_until_the_digitizer_knows_a_lasting_address(self):
        ab, fp, _m = self.private()
        fp.ready = False
        ab.in_range(in_range(), 100.0)
        ab.tick(101.0)
        self.assertIsNone(ab.attempt)
        fp.ready = True
        ab.tick(102.0)
        self.assertTrue(ab.attempt.new)

    def test_a_new_address_during_an_attempt_starts_it_again(self):
        ab, fp, _m = self.private()
        ab.in_range(in_range(), 100.0)
        other = bytes.fromhex("6b1122334477")
        fp.adapters[0]["host"] = other[::-1]
        ab.tick(101.0)
        self.assertEqual(ab.attempt.host, other)

    def test_a_sleeping_pen_gets_its_chance(self):
        bluez = FakeBluez([("/p", pend.addr_str(self.ab2), True, False)])
        ab, fp, _m = self.private(cached=True, bluez=bluez)
        ab.in_range(in_range(paired=True), 100.0)
        ab.tick(100.0 + pend.AB_CHANCE + 0.1)
        self.assertEqual((bluez.removed, ab.attempt), ([], None))  # one miss: kept
        ab.in_range(in_range(paired=True), 110.0)
        fp.pens_up.add((0, self.ab2[::-1]))
        ab.tick(111.0)  # it came: the misses start anew
        fp.pens_up.clear()
        ab.in_range(in_range(paired=True), 120.0)
        ab.tick(125.0)
        self.assertEqual(bluez.removed, [])
        ab.in_range(in_range(paired=True), 130.0)
        ab.tick(135.0)  # the second miss in a row
        self.assertEqual(bluez.removed, ["/p"])
        self.assertIsNotNone(ab.attempt)

    def test_paired_with_another_host_meanwhile(self):
        bluez = FakeBluez([("/p", pend.addr_str(self.ab2), True, False)])
        ab, _fp, _m = self.private(cached=True, bluez=bluez)
        ab.in_range(in_range(paired=False), 100.0)
        ab.tick(101.0)
        self.assertEqual(bluez.removed, [])  # a chance even so
        ab.tick(105.0)
        self.assertEqual(bluez.removed, ["/p"])
        self.assertIsNotNone(ab.attempt)

    def test_a_connected_pen_is_never_dropped(self):
        ab, _fp, _m = self.private(cached=True, up=True)
        ab.in_range(in_range(paired=False), 100.0)
        ab.tick(110.0)
        self.assertIn(self.static.hex(), ab.pens)
        self.assertIsNone(ab.attempt)

    def test_nothing_is_dropped_when_the_screen_went_dark(self):
        ab, fp, _m = self.private(cached=True)
        ab.in_range(in_range(paired=False), 100.0)
        fp.screen.active = False
        ab.tick(110.0)
        self.assertIn(self.static.hex(), ab.pens)
        fp.screen.active = True

    def test_an_old_bond_is_made_anew_once(self):
        ab, _fp, _m = self.private(cached=False)
        ab.in_range(in_range(paired=True), 100.0)
        ab.tick(100.5)
        self.assertFalse(ab.attempt.new)  # silent
        ab.new_ltk(ltk(self.ab2))
        ab.pair_complete(0)
        self.assertTrue(ab.pens[self.static.hex()]["irk"])

    def off(self, links=()):
        bluez = FakeBluez()
        ab, fp, mgmt = self.engine(bluez=bluez)
        fp.adapters[0]["supported"] = pend.SETTING_PRIVACY
        mgmt.links = list(links)
        return ab, fp, bluez

    def test_privacy_is_turned_on_once(self):
        ab, _fp, bluez = self.off()
        ab.in_range(in_range(), 100.0)
        self.assertEqual(bluez.restarts, 1)
        self.assertTrue(os.path.exists(pend.PRIVACY_MARK))
        self.assertEqual(os.listdir(pend.STORAGE), [pend.addr_str(HOST)])
        self.assertIsNone(ab.attempt)
        ab.in_range(in_range(), 110.0)  # still off (the user's own setting): the old way
        self.assertEqual(bluez.restarts, 1)
        self.assertEqual(ab.attempt.ab, self.ab)

    def test_no_privacy_without_the_monitor(self):
        ab, fp, bluez = self.off()
        fp.monitor = None  # the host's private address would never be known
        ab.in_range(in_range(), 100.0)
        self.assertEqual(getattr(bluez, "restarts", 0), 0)
        self.assertFalse(os.path.exists(pend.PRIVACY_MARK))
        self.assertEqual(ab.attempt.ab, self.ab)  # paired the old way

    def test_no_restart_when_bluetoothd_had_a_privacy_setting(self):
        for text, restarts in (
            ("[General]\nPrivacy = off\n", 0),
            ("[General]\nPrivacy = device\n", 0),
            ("[General]\n#Privacy = off\nName = \xe9\n", 1),
        ):
            with open(pend.BT_CONF, "w", encoding="latin-1") as f:
                f.write(text)
            ab, _fp, bluez = self.off()  # a new run each time
            ab.in_range(in_range(), 100.0)
            self.assertEqual(getattr(bluez, "restarts", 0), restarts, text)
            self.assertEqual(ab.attempt is None, bool(restarts))

    def test_no_restart_when_the_links_are_not_known(self):
        ab, fp, bluez = self.off()
        fp.connections = lambda _i: None
        ab.in_range(in_range(), 100.0)
        self.assertFalse(hasattr(bluez, "restarts"))
        self.assertIsNotNone(ab.attempt)

    def test_a_scan_is_not_the_pens_miss(self):
        bluez = FakeBluez([("/p", pend.addr_str(self.ab2), True, False)])
        ab, _fp, _m = self.private(cached=True, bluez=bluez)
        ab.in_range(in_range(paired=True), 100.0)
        ab.discovering.add(0)
        ab.tick(105.0)
        ab.discovering.clear()
        ab.in_range(in_range(paired=True), 110.0)
        ab.tick(115.0)  # the first real miss
        self.assertEqual(bluez.removed, [])
        self.assertIn(self.static.hex(), ab.pens)

    def test_the_bond_stays_until_a_pairing_can_follow(self):
        for irk in (True, False):
            bluez = FakeBluez([("/p", pend.addr_str(self.ab2), True, False)])
            ab, fp, _m = self.private(cached=irk, bluez=bluez)
            fp.ready = False  # the address's last seconds
            ab.in_range(in_range(paired=not irk), 100.0)
            ab.tick(105.0)
            self.assertEqual(bluez.removed, [])
            ab.tick(120.0)
            self.assertIn(self.static.hex(), ab.pens)
            self.assertIsNone(ab.chance)
            ab.in_range(in_range(paired=not irk), 130.0)
            ab.tick(135.0)
            fp.ready = True
            ab.tick(136.0)
            self.assertEqual(bluez.removed, ["/p"])
            self.assertIsNotNone(ab.attempt)

    def test_not_under_someones_headphones(self):
        ab, _fp, bluez = self.off(links=[(bytes(6), 0)])
        ab.in_range(in_range(), 100.0)
        self.assertFalse(hasattr(bluez, "restarts"))
        self.assertIsNotNone(ab.attempt)


# the Engine tests are not to run a second time with the subclass
for _name in dir(Engine):
    if _name.startswith("test_"):
        setattr(Privacy, _name, None)


class Quiet(unittest.TestCase):
    def setUp(self):
        self.old_log = pend.log
        pend.log = lambda _m: None

    def tearDown(self):
        pend.log = self.old_log


class Sockets(Quiet):
    def test_pen_link(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pen", "touchd")
            link = pend.PenLink(path, owner=os.getuid())
            link.open(0.0)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(link.send_tk(b"\x6f" + bytes(27)), "duo2-touchd is not connected")
            c = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            c.connect(path)
            link.accept()
            self.assertIsNotNone(link.conn)
            c.send(b"R" + in_range())
            c.send(b"A\x00")
            self.assertEqual(link.messages(), [(b"R", in_range()), (b"A", b"\x00")])
            report = pend.tk_report(PEN_ID, bytes(6), bytes(range(16)))
            self.assertIsNone(link.send_tk(report))
            self.assertEqual(c.recv(64), b"T" + report)
            c.close()
            self.assertEqual(link.messages(), [])
            self.assertIsNone(link.conn)
            # another user: refused
            other = pend.PenLink(os.path.join(d, "other"), owner=os.getuid() + 1)
            other.open(0.0)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            c.connect(other.path)
            other.accept()
            self.assertIsNone(other.conn)
            c.close()
            link.listener.close()
            other.listener.close()

    def test_screen(self):
        a, b = socket.socketpair()
        s = pend.Screen("/nonexistent")
        s.sock = a
        a.setblocking(False)
        b.send(b'{"id":1,"ok":{"subscribed":true,"state":{"lit":["DSI-1"],"locked":false}}}\n')
        self.assertTrue(s.readable())
        self.assertTrue(s.active)
        b.send(b'{"event":"state","changed":["locked"],"state":{"lit":["DSI-1"],"locked":true}}\n')
        b.send(b'{"event":"edge_swipe"}\n')
        self.assertTrue(s.readable())
        self.assertFalse(s.active)
        b.close()
        self.assertFalse(s.readable())
        self.assertIsNone(s.sock)


class Restart(Quiet):
    def test_a_connected_pen_stays_up_across_a_restart(self):
        # duo2-pend restarted (an upgrade) while the pen is connected: no Device Connected
        # comes for it; Get Connections says it is up, so its next approach is left alone
        static = bytes.fromhex("e85eae109606")
        ab_addr = pend.ab_address(static, HOST)
        with tempfile.TemporaryDirectory() as d:
            key_path = os.path.join(d, "autobond.key")
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.write(fd, KEY1)
            os.close(fd)
            cache = os.path.join(d, "autobond.json")
            pend.save_cache({static.hex(): {"ab": ab_addr.hex(), "identity": ab_addr.hex()}}, cache)
            old = pend.STATE_DIR, pend.STATE_FILE, pend.scan_storage, pend.AB_JUSTWORKS
            pend.STATE_DIR, pend.STATE_FILE = d, os.path.join(d, "autobond")
            pend.AB_JUSTWORKS = os.path.join(d, "no-such-file")
            pend.scan_storage = lambda _a: {(ab_addr[::-1], 2): ("Surface Slim Pen 2", True)}
            try:
                bluez = FakeBluez([("/org/bluez/hci0/dev_ab", pend.addr_str(ab_addr), True, True)])
                abond = pend.AutoBond(
                    link=FakeLink(),
                    bluez=bluez,
                    chores=pend.Chores(threaded=False),
                    cache_path=cache,
                    key_path=key_path,
                )
                abond.key_owner = os.getuid()
                mgmt = FakeMgmt(settings=0x01, links=[(ab_addr[::-1], 2), (bytes(6), 0)])
                p = pend.Pend(mgmt, abond, FakeScreen())
                p.start()
                self.assertEqual(p.connected, {(0, ab_addr[::-1])})  # LE only
                self.assertEqual(p.pens_up, {(0, ab_addr[::-1])})
                with open(pend.STATE_FILE) as f:
                    self.assertIn("pen-link up\n", f.read())
                abond.in_range(in_range(paired=True), 100.0)
                abond.tick(100.5)
                self.assertEqual(bluez.removed, [])
                self.assertIsNone(abond.attempt)
                self.assertIn(static.hex(), abond.pens)
            finally:
                pend.STATE_DIR, pend.STATE_FILE, pend.scan_storage, pend.AB_JUSTWORKS = old


class HostAddress(Quiet):
    def setUp(self):
        super().setUp()
        self.d = tempfile.TemporaryDirectory()
        self.old = pend.STATE_DIR, pend.STATE_FILE, pend.RPA_FILE, pend.time.monotonic
        pend.STATE_DIR, pend.STATE_FILE = self.d.name, os.path.join(self.d.name, "autobond")
        pend.RPA_FILE = os.path.join(self.d.name, "host-address")
        self.now = 1000.0
        pend.time.monotonic = lambda: self.now
        self.m = FakeMgmt()
        self.p = pend.Pend(self.m, pend.AutoBond(chores=pend.Chores(threaded=False)), FakeScreen())
        self.p.monitor = object()  # the HCI monitor is there
        self.p.adapters[0] = {
            "addr": HOST[::-1],
            "powered": True,
            "settings": 0x01 | pend.SETTING_PRIVACY,
        }

    def tearDown(self):
        pend.STATE_DIR, pend.STATE_FILE, pend.RPA_FILE, pend.time.monotonic = self.old
        self.d.cleanup()
        super().tearDown()

    def random(self, addr):
        self.p.saw_address(0, pend.addr_from_str(addr), self.now)

    def state(self):
        with open(pend.STATE_FILE) as f:
            return f.read()

    def test_follows_the_kernel(self):
        self.p.publish()
        self.assertIn("host ffffffffffff public\n", self.state())  # never the public address
        self.p.look_host(self.now)
        self.assertIn(pend.OP_ADD_DEVICE, self.m.ops())  # none yet: one is asked for
        self.assertIn(pend.OP_REMOVE_DEVICE, self.m.ops())
        self.now += 1
        self.random("5A:11:22:33:44:66")
        self.assertIn("host 5a1122334466 random\n", self.state())
        self.assertFalse(self.p.host_ready(self.now))  # not told yet
        self.now += pend.AB_HOST_TOLD
        self.assertTrue(self.p.host_ready(self.now))

    def test_without_the_monitor_no_address_is_asked_for(self):
        self.p.monitor = None  # it would never be seen: asked for every 3 s for nothing
        self.p.look_host(self.now)
        self.assertFalse(self.p.host_ready(self.now))
        self.assertEqual(self.m.commands, [])

    def test_an_expired_address_is_replaced_before_a_pairing(self):
        self.random("5A:11:22:33:44:66")
        self.m.commands.clear()
        self.now += pend.RPA_TIMEOUT - 5
        self.assertFalse(self.p.host_ready(self.now))  # it would run out in the attempt
        self.assertEqual(self.m.commands, [])
        self.now += 10
        self.assertFalse(self.p.host_ready(self.now))
        self.assertIn(pend.OP_ADD_DEVICE, self.m.ops())
        self.random("6B:11:22:33:44:77")
        self.now += pend.AB_HOST_TOLD
        self.assertTrue(self.p.host_ready(self.now))

    def test_a_reset_and_other_addresses(self):
        self.random("5A:11:22:33:44:66")
        self.p.saw_address(0, None, self.now)  # the controller was reset
        self.assertIn("host ffffffffffff public\n", self.state())
        self.random("3A:11:22:33:44:66")  # not a resolvable one
        self.assertIn("host ffffffffffff public\n", self.state())

    def test_a_reset_is_not_undone_by_a_restart(self):
        self.random("5A:11:22:33:44:66")
        self.p.saw_address(0, None, self.now)
        self.assertEqual(pend.load_rpas(), {})

    def test_no_answer_is_not_no_connection(self):
        self.assertEqual(self.p.connections(0), [])
        self.m.command = lambda *_a: (None, b"")
        self.assertIsNone(self.p.connections(0))
        self.p.links_now(0)

    def test_what_settings_is_told(self):
        old, pend.READY_FILE = pend.READY_FILE, os.path.join(self.d.name, "ready")
        self.addCleanup(setattr, pend, "READY_FILE", old)
        ab, a = self.p.autobond, self.p.adapters[0]
        ab.key, ab.oob, ab.pens = bytes(16), {0: True}, {}
        ab.pens["00"] = {"irk": True, "ab": "c01122334455", "identity": "c01122334466"}
        ab.pens["01"] = {"irk": False, "ab": "c01122334477", "identity": "c01122334477"}

        def told():
            self.p.tell_ready(self.now)
            with open(pend.READY_FILE) as f:
                return f.read().split()

        pid = str(os.getpid())
        back = [pid, "comes-back", "C0:11:22:33:44:55", "C0:11:22:33:44:66"]
        self.assertEqual(told(), back)  # not the pen without our identity key
        pen = ab.pens.pop("00")
        self.assertEqual(told(), [pid])
        ab.pens["00"] = pen
        a["settings"] = 0x01  # Privacy = off
        self.assertEqual(told(), [pid])
        ab.oob = {}
        self.p.tell_ready(self.now)
        self.assertFalse(os.path.exists(pend.READY_FILE))

    def test_kept_for_a_restart(self):
        self.random("5A:11:22:33:44:66")
        self.assertEqual(os.stat(pend.RPA_FILE).st_mode & 0o777, 0o600)
        self.assertEqual(pend.load_rpas(), {0: (bytes.fromhex("66443322115a"), self.now)})
        with open(pend.RPA_FILE, "w") as f:
            f.write("0 zz 1\n")
        self.assertEqual(pend.load_rpas(), {})

    def test_the_monitor(self):
        def pkt(kind, opcode, params=b""):
            body = struct.pack("<HB", opcode, len(params)) + params
            return struct.pack("<HHH", kind, 0, len(body)) + body

        m = pend.Monitor
        addr = bytes(range(6))
        self.assertEqual(m.parse(pkt(2, 0x2005, addr)), (0, addr))
        self.assertEqual(m.parse(pkt(2, 0x0C03)), (0, None))
        for other in (pkt(3, 0x2005, addr), pkt(2, 0x2006, addr), pkt(2, 0x2005), b""):
            self.assertIsNone(m.parse(other))
        # the filter itself, on a socket pair: only the two commands pass
        import ctypes

        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        prog = ctypes.create_string_buffer(m.program())
        b.setsockopt(
            socket.SOL_SOCKET, 26, struct.pack("HP", (len(prog) - 1) // 8, ctypes.addressof(prog))
        )
        b.setblocking(False)
        for p in (pkt(3, 0x2005, addr), pkt(2, 0x2005, addr), pkt(2, 0x200D), pkt(2, 0x0C03)):
            try:
                a.send(p)
            except PermissionError:
                pass  # a unix sender is told of the filter
        self.assertEqual(b.recv(64), pkt(2, 0x2005, addr))
        self.assertEqual(b.recv(64), pkt(2, 0x0C03))
        self.assertRaises(BlockingIOError, b.recv, 64)
        a.close()
        b.close()

    def test_flags(self):
        self.assertEqual(pend.flags_with_resolution(7, 0), 4)
        self.assertEqual(pend.flags_with_resolution(7, 0, True), 6)
        self.assertEqual(pend.flags_with_resolution(5, 4, True), None)
        self.assertEqual(pend.flags_with_resolution(3, 0, True), None)


class Main(Quiet):
    def test_without_the_monitor_the_rest_runs(self):
        class Over(Exception):
            pass

        seen = []

        class FakeRun:
            def __init__(self, m, _autobond, _screen, monitor):
                seen.append((m, monitor))

            def run(self, _haptics):
                raise Over

        def no_monitor():
            raise OSError(errno.EPERM, "HCI monitor")

        class M:
            def close(self):
                pass

        m = M()
        fakes = {
            "Haptics": lambda: None,
            "AutoBond": lambda: None,
            "Screen": lambda: None,
            "Monitor": no_monitor,
            "Mgmt": lambda: m,
            "Pend": FakeRun,
            "ready": lambda: None,
        }
        with unittest.mock.patch.multiple(pend, **fakes):
            with unittest.mock.patch.object(pend.time, "sleep", side_effect=Over):
                self.assertRaises(Over, pend.main)
        self.assertEqual(seen, [(m, None)])


class Notify(unittest.TestCase):
    def test_the_call(self):
        argv = pend.notify_argv("Pen paired", "body")
        self.assertEqual(argv[:4], ["busctl", "--user", "--", "call"])
        self.assertIn("org.freedesktop.Notifications", argv)
        self.assertEqual(
            argv[argv.index("susssasa{sv}i") + 4 : argv.index("susssasa{sv}i") + 6],
            ["Pen paired", "body"],
        )

    def test_no_session_no_notification(self):
        calls = []
        self.assertFalse(
            pend.desktop_notify("s", "b", session_dir="/nonexistent", run=calls.append)
        )
        self.assertEqual(calls, [])


class Publish(Quiet):
    def test_autobond_off_while_dark(self):
        with tempfile.TemporaryDirectory() as d:
            old = pend.STATE_DIR, pend.STATE_FILE
            pend.STATE_DIR, pend.STATE_FILE = d, os.path.join(d, "autobond")
            try:
                p = pend.Pend(
                    FakeMgmt(), pend.AutoBond(chores=pend.Chores(threaded=False)), FakeScreen()
                )
                p.adapters[0] = {"addr": HOST[::-1], "powered": True, "settings": 1}
                p.screen.active = False
                p.publish()
                with open(pend.STATE_FILE) as f:
                    self.assertIn("host ffffffffffff public\n", f.read())
                p.screen.active = True
                p.publish()
                with open(pend.STATE_FILE) as f:
                    self.assertIn("host %s public\n" % HOST.hex(), f.read())
            finally:
                pend.STATE_DIR, pend.STATE_FILE = old


if __name__ == "__main__":
    unittest.main()
