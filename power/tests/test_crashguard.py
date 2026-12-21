"""duo2-crashguard: python3 -m unittest discover -s tests (from power/)."""

import importlib.machinery
import importlib.util
import json
import os
import socket
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(os.path.dirname(HERE), name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


cg = load("duo2-crashguard")

OOPS = "Internal error: Oops: 0000000096000005 [#1]  SMP"


class TestParsing(unittest.TestCase):
    def test_kmsg_record(self):
        rec = "3,1234,5678901,-;ath11k_pci 0000:01:00.0: failed to power up mhi: -110\n"
        self.assertEqual(
            cg.parse_kmsg(rec),
            (0, 3, 5.678901, "ath11k_pci 0000:01:00.0: failed to power up mhi: -110"),
        )

    def test_kmsg_facility_and_dict_lines(self):
        # facility 3 (daemon) << 3 | level 6; the dictionary lines after the text
        rec = "30,1,2000000,-;hello\n SUBSYSTEM=pci\n DEVICE=+pci:0000:01:00.0\n"
        self.assertEqual(cg.parse_kmsg(rec), (3, 6, 2.0, "hello"))

    def test_kmsg_garbage(self):
        self.assertIsNone(cg.parse_kmsg("no header here"))
        self.assertIsNone(cg.parse_kmsg("x,y,z;text"))

    def test_oops_lines(self):
        for line in (
            OOPS,
            "Unable to handle kernel NULL pointer dereference at virtual address 0000000000000000",
            "kernel BUG at net/mac80211/sta_info.c:123!",
            "BUG: KASAN: use-after-free in ieee80211_restart_work",
        ):
            self.assertTrue(cg.is_oops_line(line), line)
        for line in (
            "WARNING: drivers/clk/clk.c:1257 at clk_core_disable",
            "rcu: INFO: rcu_preempt detected stalls",
        ):
            self.assertFalse(cg.is_oops_line(line), line)

    def test_wlan_lines(self):
        self.assertTrue(
            cg.is_wlan_line("ath11k_pci 0000:01:00.0: firmware crashed: MHI_CB_EE_RDDM")
        )
        self.assertTrue(
            cg.is_wlan_line("pcieport 0000:00:00.0: AER: Correctable error message received")
        )
        self.assertFalse(cg.is_wlan_line("usb 1-1: new high-speed USB device"))

    def test_wlan_failure_lines(self):
        for line in (
            "ath11k_pci 0000:01:00.0: failed to reconfigure driver on crash recovery",
            "Hardware became unavailable during restart.",
            "Hardware became unavailable upon resume. This could be a software issue prior",
            "ath11k_pci 0000:01:00.0: failed to power up mhi: -110",
            "ath11k_pci 0000:01:00.0: failed to start mhi: -110",
        ):
            self.assertTrue(cg.is_wlan_failure(line), line)
        self.assertFalse(
            cg.is_wlan_failure("ath11k_pci 0000:01:00.0: firmware crashed: MHI_CB_EE_RDDM")
        )
        self.assertFalse(cg.is_wlan_failure("Hardware became unavailable"))

    def test_die_lines(self):
        for line in (OOPS, "kernel BUG at net/mac80211/sta_info.c:123!"):
            self.assertTrue(cg.is_die_line(line), line)
        for line in (
            "BUG: workqueue lockup - pool cpus=0 node=0 flags=0x0 nice=0 stuck for 31s!",
            "BUG: scheduling while atomic: kworker/0:1/42/0x00000002",
        ):
            self.assertTrue(cg.is_oops_line(line), line)
            self.assertFalse(cg.is_die_line(line), line)

    def test_wc_state(self):
        self.assertEqual(cg.wc_state(b'{"id":1,"ok":{"state":{"lit":false}}}\n'), {"lit": False})
        self.assertEqual(
            cg.wc_state(b'junk\n{"event":"state","state":{"lit":true}}\n'), {"lit": True}
        )
        self.assertIsNone(cg.wc_state(b'{"id":1,"ok":{}}\n'))

    def test_taint(self):
        self.assertFalse(cg.tainted_die(512))  # W: the boot's known clock warnings
        self.assertTrue(cg.tainted_die(512 | 128))

    def test_calls(self):
        self.assertFalse(cg.calls_up("No calls were found\n"))
        self.assertFalse(cg.calls_up(""))
        self.assertTrue(
            cg.calls_up(
                "Found 1 calls:\n\n    /org/freedesktop/ModemManager1/Call/3 incoming (active)\n"
            )
        )
        self.assertTrue(
            cg.calls_up("    /org/freedesktop/ModemManager1/Call/4 incoming (ringing-in)\n")
        )
        self.assertFalse(
            cg.calls_up("    /org/freedesktop/ModemManager1/Call/5 outgoing (terminated)\n")
        )

    def test_cmdline(self):
        self.assertEqual(cg.cmdline_mode("quiet duo2.crashguard=off rw"), "off")
        self.assertEqual(cg.cmdline_mode("quiet duo2.crashguard=dry"), "dry")
        self.assertEqual(cg.cmdline_mode("quiet rw"), "")


class TestLimiter(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "restarts.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_three_a_day(self):
        lim = cg.Limiter(self.path, 3, 24 * 3600)
        t = 1_800_000_000
        for i in range(3):
            self.assertTrue(lim.allowed(t + i * 3600))
            lim.record(t + i * 3600, "boot%d" % i, "oops")
        self.assertFalse(lim.allowed(t + 3 * 3600))
        # a day after the first, one slot is free again
        self.assertTrue(lim.allowed(t + 24 * 3600 + 1))

    def test_bad_record_is_empty(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertTrue(cg.Limiter(self.path).allowed(1_800_000_000))

    def test_not_a_list_is_empty(self):
        os.makedirs(os.path.dirname(self.path))
        for text in ("0", "null", '{"time": 1}', '"x"'):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertEqual(cg.Limiter(self.path).load(), [], text)
            self.assertTrue(cg.Limiter(self.path).allowed(1_800_000_000))

    def test_a_clock_behind_still_counts_the_restarts(self):
        # a boot whose clock is hours behind (no RTC restore or NTP yet)
        # still sees the restarts a right clock recorded
        lim = cg.Limiter(self.path, 2, 3600)
        t = 1_800_000_000
        lim.record(t, "a", "oops")
        lim.record(t + 60, "b", "oops")
        self.assertFalse(lim.allowed(t - 5 * 3600))

    def test_four_a_day(self):
        # three in 6 h, and four in a day: not twelve a day for a chip that
        # fails at every boot
        lim = cg.Limiter(self.path)
        t = 1_800_000_000
        for i in range(4):
            now = t + i * 7 * 3600
            self.assertTrue(lim.allowed(now), i)
            lim.record(now, "boot%d" % i, "WLAN")
        self.assertIn("4 restarts in 24 h", lim.over(t + 21 * 3600 + 60))
        self.assertEqual(lim.over(t + 24 * 3600 + 1), "")
        lim = cg.Limiter(self.path + "2")
        for i in range(3):
            lim.record(t + i, "b%d" % i, "oops")
        self.assertIn("3 restarts in 6 h", lim.over(t + 10))

    def test_a_clock_far_behind_keeps_them(self):
        # further ahead than FUTURE_MAX: not counted, but never erased
        lim = cg.Limiter(self.path, 1, 3600, 4, 3600)
        t = 1_800_000_000
        lim.record(t, "right", "oops")
        stale = t - cg.FUTURE_MAX - 3600
        self.assertTrue(lim.allowed(stale))
        lim.record(stale, "stale", "oops")
        self.assertEqual([e["boot"] for e in lim.load()], ["right", "stale"])
        self.assertFalse(lim.allowed(t + 60))
        # an old record is dropped by the next write
        lim.record(t + 7200, "later", "oops")
        self.assertEqual([e["boot"] for e in lim.load()], ["later"])

    def test_record_is_private_and_bounded(self):
        lim = cg.Limiter(self.path, 100, 3600)
        for i in range(cg.RECORDS_MAX + 5):
            lim.record(1_800_000_000 + i, "b%d" % i, "oops")
        self.assertEqual(len(lim.load()), cg.RECORDS_MAX)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(self.path)).st_mode & 0o777, 0o700)

    def test_forget(self):
        lim = cg.Limiter(self.path, 1, 3600)
        lim.record(1_800_000_000, "a", "x")
        lim.record(1_800_000_010, "b", "y")
        lim.forget(1_800_000_010.5, "b")
        self.assertEqual([e["boot"] for e in lim.load()], ["a"])


class TestSystem(unittest.TestCase):
    def test_unit_states(self):
        out = (
            "Id=duo2-rtc-time.service\nActiveState=activating\nLoadState=loaded\n\n"
            "LoadState=not-found\nActiveState=inactive\nId=duo2-growfs-once.service\n"
        )
        self.assertEqual(
            cg.parse_unit_states(out),
            {
                "duo2-rtc-time.service": ("activating", "loaded"),
                "duo2-growfs-once.service": ("inactive", "not-found"),
            },
        )
        self.assertEqual(cg.parse_unit_states(""), {})

    def test_dpkg_lock(self):
        with tempfile.TemporaryDirectory() as d:
            lock = os.path.join(d, "lock")
            open(lock, "w").close()
            st = os.stat(lock)
            key = "%02x:%02x:%d" % (os.major(st.st_dev), os.minor(st.st_dev), st.st_ino)
            self.assertEqual(cg.lock_keys([lock, os.path.join(d, "missing")]), {key})
            held = "1: POSIX  ADVISORY  WRITE 1269 %s 0 EOF\n" % key
            waiting = "2: -> POSIX  ADVISORY  WRITE 1300 %s 0 EOF\n" % key
            other = "3: FLOCK  ADVISORY  WRITE 978 00:3c:75 0 EOF\n"
            self.assertTrue(cg.locks_held(other + held, {key}))
            self.assertTrue(cg.locks_held(waiting, {key}))
            self.assertFalse(cg.locks_held(other, {key}))
            self.assertFalse(cg.locks_held(held, set()))

    def test_inhibitors(self):
        reply = json.dumps(
            {
                "type": "a(ssssuu)",
                "data": [
                    [
                        ["sleep", "ModemManager", "reset devices", "delay", 0, 1482],
                        ["sleep:shutdown", "duo2-updates", "Installing", "block", 0, 7],
                        ["shutdown", "someone", "x", "delay", 0, 8],
                        ["shutdown", "weak", "x", "block-weak", 0, 9],
                    ]
                ],
            }
        )
        self.assertEqual(cg.parse_inhibitors(reply), ["duo2-updates"])
        self.assertEqual(cg.parse_inhibitors(""), [])
        self.assertEqual(cg.parse_inhibitors('{"data": 0}'), [])

    def test_wifi_loss_minimum(self):
        self.assertEqual(cg.wifi_loss_setting({}), 0)
        self.assertEqual(cg.wifi_loss_setting({"wifi_loss": "0"}), 0)
        self.assertEqual(cg.wifi_loss_setting({"wifi_loss": "1"}), cg.WIFI_LOSS_MIN)
        self.assertEqual(cg.wifi_loss_setting({"wifi_loss": "600"}), 600)

    def test_wait_for_the_kernel_line(self):
        # datagrams: one record per read, as /dev/kmsg gives them
        r, w = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        r.setblocking(False)
        w.send(b"6,10,100,-;sysrq: Emergency Sync\n")
        w.send(b"14,11,101,-;Emergency Sync complete\n")  # a process's: no
        w.send(b"6,12,102,-;Emergency Sync complete\n")
        self.assertTrue(cg.wait_kmsg(r.detach(), cg.SYNC_DONE, 5))
        w.close()
        r, w = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        w.send(b"14,11,101,-;Emergency Sync complete\n")
        self.assertFalse(cg.wait_kmsg(r.detach(), cg.SYNC_DONE, 0.2))
        w.close()


class Fake:
    """Stands in for the system: the journal, the calls, SysRq, the clock."""

    def __init__(self, journal_after=0, calls=0):
        self.keys = []
        self.journal_after = journal_after  # journal reads before the oops shows
        self.journal_reads = 0
        self.calls = calls  # call checks that still find a call
        self.synced = False
        self.clock = 0.0
        self.systemctl = []
        self.reboot_rc = 0

    def run_rc(self, cmd, timeout):
        if cmd[:2] == ["systemctl", "reboot"]:
            self.systemctl.append(cmd[1:])
            return self.reboot_rc, ""
        return 0, self.run_out(cmd, timeout)

    def run_out(self, cmd, timeout):
        if cmd[:2] == ["systemctl", "reboot"]:
            return self.run_rc(cmd, timeout)[1]
        if cmd[:2] == ["journalctl", "--sync"]:
            self.synced = True
            return ""
        if cmd[0] == "journalctl":
            self.journal_reads += 1
            if self.journal_reads <= self.journal_after:
                return json.dumps(
                    {"MESSAGE": "ath11k_pci: something", "_SOURCE_MONOTONIC_TIMESTAMP": "100"}
                )
            return "\n".join(
                [
                    json.dumps(
                        {"MESSAGE": "ath11k_pci: something", "_SOURCE_MONOTONIC_TIMESTAMP": "100"}
                    ),
                    json.dumps({"MESSAGE": OOPS, "_SOURCE_MONOTONIC_TIMESTAMP": "5000000"}),
                ]
            )
        if cmd[0] == "mmcli":
            if self.calls > 0:
                self.calls -= 1
                return "    /org/freedesktop/ModemManager1/Call/1 incoming (active)\n"
            return "No calls were found\n"
        raise AssertionError(cmd)

    def sleep(self, s):
        self.clock += s

    def monotonic(self):
        return self.clock


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = {
            n: getattr(cg, n)
            for n in (
                "run_out",
                "run_rc",
                "sysrq",
                "taint",
                "boottime",
                "wlan_up",
                "panels_dark",
                "kmsg_tail",
                "update_running",
                "growfs_running",
                "clock_pending",
                "wifi_switched_off",
                "wifi_works",
                "shutdown_blockers",
                "WLAN_HANDLED",
            )
        }
        self.saved_time = (cg.time.sleep, cg.time.monotonic)

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(cg, n, v)
        cg.time.sleep, cg.time.monotonic = self.saved_time
        self.dir.cleanup()

    def guard(self, fake, dry_run=False, limiter=None):
        cg.run_out = fake.run_out
        cg.run_rc = fake.run_rc
        cg.sysrq = fake.keys.append
        cg.kmsg_tail = lambda: None  # the blind SYSRQ_GAP between the keys
        self.update = ""
        self.growfs = ""
        self.clock = ""
        self.switched_off = False
        cg.update_running = lambda: self.update
        cg.growfs_running = lambda: self.growfs
        cg.clock_pending = lambda: self.clock
        cg.wifi_switched_off = lambda: self.switched_off
        self.blockers = []
        cg.shutdown_blockers = lambda: self.blockers
        cg.WLAN_HANDLED = os.path.join(self.dir.name, "run", "wlan-handled")
        cg.taint = lambda: 512 | 128
        cg.boottime = lambda: 42.0
        cg.time.sleep = fake.sleep
        cg.time.monotonic = fake.monotonic
        lim = limiter or cg.Limiter(os.path.join(self.dir.name, "r.json"))
        g = cg.Guard.__new__(cg.Guard)
        g.dry_run = dry_run
        g.limiter = lim
        g.boot = "0123456789abcdef"
        g.hb = None
        g.kmsg = None
        g.first_oops = (5.0, OOPS)
        g.die_at = 5.0
        g.oops_done = False
        g.oops_handled = None
        g.restarting = False
        g.lock = cg.threading.Lock()
        g.copy_from = 0
        g.user_kmsg = False
        g.wlan_failed = None
        g.wlan_last = -1.0
        g.wlan_handled = cg.read_handled()
        g.wlan_next = 0.0
        g.wlan_waiting = ""
        g.lit_only = False
        g.full_next = 0.0
        g.refusals = 0
        g.die_logged = False
        g.wifi_loss = 0
        g.wifi_ok_at = None
        g.wifi_next = 0.0
        g.wifi_lost_logged = False
        g.due_since = None
        return g


class TestOops(Base):
    def test_restart_once_the_journal_has_it(self):
        f = Fake(journal_after=2)
        g = self.guard(f)
        g.on_oops()
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertTrue(f.synced)
        self.assertEqual(f.journal_reads, 3)
        self.assertTrue(g.oops_done)
        self.assertTrue(g.restarting)
        self.assertEqual(len(g.limiter.load()), 1)

    def test_journal_never_shows_it(self):
        f = Fake(journal_after=10**6)
        g = self.guard(f)
        g.on_oops()
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertLessEqual(f.clock, cg.SETTLE + cg.JOURNAL_WAIT + cg.POLL + 2 * cg.SYSRQ_GAP)

    def test_an_older_oops_line_does_not_count(self):
        f = Fake()
        cg.run_out = f.run_out
        self.assertTrue(cg.journal_has_oops(5_000_000))
        self.assertFalse(cg.journal_has_oops(5_000_001))

    def test_a_call_holds_it_back(self):
        f = Fake(calls=3)
        g = self.guard(f)
        g.on_oops()
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertGreaterEqual(f.clock, 3 * cg.CALL_POLL)

    def test_dry_run(self):
        f = Fake()
        g = self.guard(f, dry_run=True)
        g.on_oops()
        self.assertEqual(f.keys, [])
        self.assertEqual(g.limiter.load(), [])
        self.assertTrue(g.oops_done)
        self.assertFalse(g.restarting)

    def test_limit_reached(self):
        lim = cg.Limiter(os.path.join(self.dir.name, "r.json"), 1, 24 * 3600)
        lim.record(cg.time.time(), "b", "oops")
        f = Fake()
        g = self.guard(f, limiter=lim)
        g.on_oops()
        self.assertEqual(f.keys, [])
        self.assertTrue(g.oops_done)
        self.assertFalse(g.oops_due())
        # a later oops line is checked against the limit again
        g.on_record("0,950,9000000,-;Unable to handle kernel paging request at virtual address 0\n")
        self.assertTrue(g.oops_due())

    def test_only_the_kernels_die_lines_check_the_limit_again(self):
        lim = cg.Limiter(os.path.join(self.dir.name, "r.json"), 1, 24 * 3600)
        lim.record(cg.time.time(), "b", "oops")
        f = Fake()
        g = self.guard(f, limiter=lim)
        g.on_oops()
        self.assertFalse(g.oops_due())
        # a wedged kernel's periodic report, a process writing to /dev/kmsg
        g.on_record("4,951,9500000,-;BUG: workqueue lockup - pool cpus=0 node=0 stuck for 31s!\n")
        g.on_record("12,952,9600000,-;Internal error: Oops: 0 [#2] SMP\n")
        self.assertFalse(g.oops_due())
        self.assertEqual(g.first_oops[0], 9.5)

    def test_an_unwritable_record_is_logged_and_the_oops_restart_goes_on(self):
        blocker = os.path.join(self.dir.name, "a-file")
        open(blocker, "w").close()
        f = Fake()
        g = self.guard(f, limiter=cg.Limiter(os.path.join(blocker, "r.json")))
        g.on_oops()
        self.assertEqual(f.keys, ["s", "u", "b"])

    def test_an_update_holds_it_back_for_a_while_only(self):
        f = Fake()
        g = self.guard(f)
        self.update = "dpkg's lock is held (packages are being installed)"
        g.on_oops()
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertGreaterEqual(f.clock, cg.UPDATE_WAIT_OOPS)
        self.assertLess(f.clock, cg.UPDATE_WAIT_OOPS + cg.JOURNAL_WAIT + 60)

    def test_the_clock_and_the_root_grow_first(self):
        f = Fake()
        g = self.guard(f)
        self.clock = "the wall clock is not set yet"
        self.growfs = "the root file system is still growing"
        g.on_oops()
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertGreaterEqual(f.clock, cg.GROWFS_WAIT + cg.CLOCK_WAIT)


FAIL = "6,900,7000000,-;ath11k_pci 0000:01:00.0: failed to reconfigure driver on crash recovery\n"


class TestWlan(Base):
    def wlan_guard(self, up=False, dark=True, calls=0, dry_run=False, limiter=None):
        f = Fake(calls=calls)
        g = self.guard(f, dry_run=dry_run, limiter=limiter)
        self.up = up
        self.dark = dark
        self.dark_looks = 0
        self.taint = 512
        cg.wlan_up = lambda: self.up
        cg.taint = lambda: self.taint

        def dark_now():
            self.dark_looks += 1
            return self.dark

        cg.panels_dark = dark_now
        return f, g

    def test_tainted_d_is_the_oops_watchs(self):
        f, g = self.wlan_guard()
        g.on_record(FAIL)
        self.taint = 512 | 128
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        for i in range(0, 3600, cg.POLL):
            g.wlan_step(t + i)
        self.assertEqual((f.systemctl, f.keys), ([], []))
        self.assertFalse(g.restarting)

    def test_tainted_d_right_before_the_reboot(self):
        f, g = self.wlan_guard()
        g.on_record(FAIL)
        sync = f.run_out

        def oops_during_the_sync(cmd, timeout):
            if cmd[:2] == ["journalctl", "--sync"]:
                self.taint = 512 | 128
            return sync(cmd, timeout)

        cg.run_out = oops_during_the_sync
        g.wlan_step(g.wlan_failed[0] + cg.WLAN_GRACE)
        self.assertEqual((f.systemctl, f.keys), ([], []))
        self.assertEqual(g.limiter.load(), [])  # the record taken back
        self.assertFalse(g.restarting)

    def test_resume_failure_arms_it(self):
        f, g = self.wlan_guard()
        g.on_record(
            "4,902,7100000,-;Hardware became unavailable upon resume."
            " This could be a software issue prior to suspend or a hardware issue.\n"
        )
        self.assertIsNotNone(g.wlan_failed)

    def test_dark_panels_are_caught_within_seconds(self):
        # autosleep suspends 20 s after the panels go dark
        f, g = self.wlan_guard(dark=False)
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        g.wlan_step(t)
        self.assertTrue(g.lit_only)
        looks = self.dark_looks
        g.wlan_step(t + cg.POLL)  # still lit: only the panels looked at
        self.assertEqual(self.dark_looks, looks + 1)
        self.assertEqual(f.systemctl, [])
        self.dark = True
        g.wlan_step(t + 2 * cg.POLL)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_a_restarted_service_skips_a_closed_round(self):
        f, g = self.wlan_guard(up=True)
        g.on_record(FAIL)
        g.wlan_step(g.wlan_failed[0] + cg.WLAN_GRACE)  # wlan0 came back
        self.assertIsNone(g.wlan_failed)
        # the service restarted (an update): the kernel's ring read again
        f, g = self.wlan_guard()
        self.assertEqual(g.wlan_handled, 7.0)
        g.on_record(FAIL)
        self.assertIsNone(g.wlan_failed)
        # a new failure counts
        g.on_record(FAIL.replace(",7000000,", ",8000000,"))
        self.assertIsNotNone(g.wlan_failed)

    def test_a_round_never_closed_still_counts_after_a_restart(self):
        f, g = self.wlan_guard()
        g.on_record(FAIL)
        f, g = self.wlan_guard()
        g.on_record(FAIL)
        self.assertIsNotNone(g.wlan_failed)

    def test_refused_with_nothing_blocking_then_sysrq(self):
        f, g = self.wlan_guard()
        f.reboot_rc = 1
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        for i in range(cg.REFUSED_MAX - 1):
            g.wlan_step(t + i * cg.REFUSED_CHECK)
            self.assertEqual(f.keys, [])
        g.wlan_step(t + (cg.REFUSED_MAX - 1) * cg.REFUSED_CHECK)
        self.assertEqual(len(f.systemctl), cg.REFUSED_MAX)
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertTrue(g.restarting)
        self.assertEqual(len(g.limiter.load()), 1)

    def test_refused_while_an_update_blocks_is_tried_again(self):
        f, g = self.wlan_guard()
        f.reboot_rc = 1
        self.blockers = ["duo2-updates"]
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE + cg.UPDATE_WAIT
        g.due_since = t - cg.UPDATE_WAIT  # past the update wait in ready()
        for i in range(2 * cg.REFUSED_MAX):
            g.wlan_step(t + i * cg.REFUSED_CHECK)
        self.assertEqual(len(f.systemctl), 2 * cg.REFUSED_MAX)
        self.assertEqual(f.keys, [])

    def test_an_unwritable_record_is_no_restart(self):
        blocker = os.path.join(self.dir.name, "a-file")
        open(blocker, "w").close()
        f, g = self.wlan_guard(limiter=cg.Limiter(os.path.join(blocker, "r.json")))
        g.on_record(FAIL)
        g.wlan_step(g.wlan_failed[0] + cg.WLAN_GRACE)
        self.assertEqual((f.systemctl, f.keys), ([], []))
        self.assertIsNone(g.wlan_failed)  # the round is over

    def test_a_process_cannot_fake_it(self):
        f, g = self.wlan_guard()
        g.on_record("14,901,7000001,-;ath11k_pci 0000:01:00.0: failed to power up mhi: -110\n")
        self.assertIsNone(g.wlan_failed)
        g.on_record(FAIL)
        self.assertIsNotNone(g.wlan_failed)

    def test_restart_after_the_grace_when_dark(self):
        f, g = self.wlan_guard()
        g.on_record(FAIL)
        t0 = g.wlan_failed[0]
        g.wlan_step(t0 + cg.WLAN_GRACE - 1)
        self.assertEqual(f.systemctl, [])
        g.wlan_step(t0 + cg.WLAN_GRACE)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])
        self.assertTrue(f.synced)
        # the fake clock: the shutdown never began, so SysRq after the wait
        self.assertEqual(f.keys, ["s", "u", "b"])
        self.assertTrue(g.restarting)
        self.assertEqual(len(g.limiter.load()), 1)

    def test_waits_for_the_call_then_dark_panels(self):
        f, g = self.wlan_guard(dark=False, calls=1)
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        g.wlan_step(t)  # a call is up
        self.assertEqual(f.systemctl, [])
        g.wlan_step(t + cg.WLAN_CHECK)  # the call is over, the panels lit
        self.assertEqual(f.systemctl, [])
        self.dark = True
        g.wlan_step(t + 2 * cg.WLAN_CHECK)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_lit_panels_hold_it_back_for_a_while_only(self):
        # duo-wc's idle_timeout 0: the panels never go dark by themselves
        f, g = self.wlan_guard(dark=False)
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        for i in range(0, cg.LIT_WAIT, cg.WLAN_CHECK):
            g.wlan_step(t + i)
        self.assertEqual(f.systemctl, [])
        g.wlan_step(t + cg.LIT_WAIT)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_wlan_back_up_cancels(self):
        f, g = self.wlan_guard(up=True)
        g.on_record(FAIL)
        g.wlan_step(g.wlan_failed[0] + cg.WLAN_GRACE)
        self.assertIsNone(g.wlan_failed)
        self.assertEqual(f.systemctl, [])
        self.assertFalse(g.restarting)

    def test_wlan_dry_run_and_limit(self):
        f, g = self.wlan_guard(dry_run=True)
        g.on_record(FAIL)
        g.wlan_step(g.wlan_failed[0] + cg.WLAN_GRACE)
        self.assertEqual((f.systemctl, f.keys), ([], []))
        # the round is over, the oops watch stays armed, a new failure arms it again
        self.assertIsNone(g.wlan_failed)
        self.assertFalse(g.oops_done)
        self.taint = 512 | 128
        self.assertTrue(g.oops_due())
        self.taint = 512
        g.on_record(FAIL.replace(",7000000,", ",7500000,"))
        self.assertIsNotNone(g.wlan_failed)
        lim = cg.Limiter(os.path.join(self.dir.name, "full.json"), 1, 24 * 3600)
        lim.record(cg.time.time(), "b", "oops")
        f, g = self.wlan_guard(limiter=lim)
        g.on_record(FAIL.replace(",7000000,", ",9000000,"))
        g.wlan_step(g.wlan_failed[0] + cg.WLAN_GRACE)
        self.assertEqual((f.systemctl, f.keys), ([], []))
        self.assertIsNone(g.wlan_failed)
        self.assertFalse(g.oops_done)

    def test_an_update_holds_it(self):
        f, g = self.wlan_guard()
        self.update = "the shutdown is blocked by duo2-updates"
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        for i in range(0, 2 * 3600, cg.WLAN_CHECK):
            g.wlan_step(t + i)
        self.assertEqual(f.systemctl, [])
        self.update = ""
        g.wlan_step(t + 2 * 3600)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_an_update_holds_it_for_three_hours_at_most(self):
        f, g = self.wlan_guard()
        self.update = "dpkg's lock is held (packages are being installed)"
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        g.wlan_step(t)
        g.wlan_step(t + cg.UPDATE_WAIT - 1)
        self.assertEqual(f.systemctl, [])
        g.wlan_step(t + cg.UPDATE_WAIT + cg.WLAN_CHECK)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_refused_by_systemd_is_no_sysrq(self):
        # logind refuses the reboot while something blocks the shutdown
        f, g = self.wlan_guard()
        f.reboot_rc = 1
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        g.wlan_step(t)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])
        self.assertEqual(f.keys, [])
        self.assertFalse(g.restarting)
        self.assertEqual(g.limiter.load(), [])  # the record taken back
        g.wlan_step(t + cg.WLAN_CHECK)  # not yet: tried again later
        self.assertEqual(len(f.systemctl), 1)
        f.reboot_rc = 0
        g.wlan_step(t + cg.REFUSED_CHECK)
        self.assertEqual(len(f.systemctl), 2)
        self.assertEqual(f.keys, ["s", "u", "b"])

    def test_switched_off_holds_it(self):
        f, g = self.wlan_guard()
        self.switched_off = True
        g.on_record(FAIL)
        t = g.wlan_failed[0] + cg.WLAN_GRACE
        g.wlan_step(t)
        g.wlan_step(t + 3 * cg.LIT_WAIT)
        self.assertEqual(f.systemctl, [])
        self.switched_off = False
        g.wlan_step(t + 3 * cg.LIT_WAIT + cg.WLAN_CHECK)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])


class TestWifiLoss(Base):
    def wifi_guard(self, loss=600, works=True, off=False, dark=True):
        f = Fake()
        g = self.guard(f)
        cg.taint = lambda: 512
        g.wifi_loss = loss
        self.works, self.off, self.dark = works, off, dark
        cg.wifi_works = lambda: self.works
        cg.wifi_switched_off = lambda: self.off
        cg.panels_dark = lambda: self.dark
        return f, g

    def steps(self, g, start, end):
        for t in range(start, end + 1, cg.WLAN_CHECK):
            g.wifi_step(t)

    def test_conf(self):
        with open(os.path.join(self.dir.name, "c.conf"), "w") as f:
            f.write("# comment\nwifi_loss = 600  # ten minutes\nother=x\n")
        conf = cg.read_conf(os.path.join(self.dir.name, "c.conf"))
        self.assertEqual(cg.conf_seconds(conf, "wifi_loss"), 600)
        self.assertEqual(cg.conf_seconds({"wifi_loss": "no"}, "wifi_loss"), 0)
        self.assertEqual(cg.conf_seconds({}, "wifi_loss"), 0)
        self.assertEqual(
            cg.parse_gateway("default via 192.0.2.1 dev wlan0 proto dhcp\n"), "192.0.2.1"
        )

    def test_off_by_default(self):
        f, g = self.wifi_guard(loss=0, works=False)
        self.steps(g, 0, 4000)
        self.assertEqual(f.systemctl, [])

    def test_restart_after_ten_minutes(self):
        f, g = self.wifi_guard()
        g.wifi_step(0)
        self.works = False
        self.steps(g, 60, 540)
        self.assertEqual(f.systemctl, [])
        g.wifi_step(600)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])
        self.assertTrue(g.restarting)

    def test_dry_run_counts_again(self):
        f, g = self.wifi_guard()
        g.dry_run = True
        g.wifi_step(0)
        self.works = False
        self.steps(g, 60, 600)
        self.assertIsNone(g.due_since)
        self.assertEqual(g.wifi_ok_at, 600)
        self.assertFalse(g.oops_done)

    def test_never_worked_this_boot(self):
        f, g = self.wifi_guard(works=False)
        self.steps(g, 0, 540)
        self.assertEqual(f.systemctl, [])
        g.wifi_step(600)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_switched_off_does_not_count(self):
        f, g = self.wifi_guard()
        g.wifi_step(0)
        self.works, self.off = False, True
        self.steps(g, 60, 3000)
        self.assertEqual(f.systemctl, [])
        self.off = False
        self.steps(g, 3060, 3540)
        self.assertEqual(f.systemctl, [])
        g.wifi_step(3600)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])

    def test_tainted_d_is_the_oops_watchs(self):
        f, g = self.wifi_guard(works=False)
        cg.taint = lambda: 512 | 128
        self.steps(g, 0, 4000)
        self.assertEqual(f.systemctl, [])

    def test_lit_panels_hold_it(self):
        f, g = self.wifi_guard(dark=False)
        g.wifi_step(0)
        self.works = False
        self.steps(g, 60, 600 + cg.LIT_WAIT - 60)
        self.assertEqual(f.systemctl, [])
        g.wifi_step(600 + cg.LIT_WAIT)
        self.assertEqual(f.systemctl, [["reboot", "--no-block"]])


class TestHeartbeat(Base):
    def test_no_thermal_read_after_an_oops(self):
        hb = cg.Heartbeat(path=os.path.join(self.dir.name, "no-such-dir", "pmsg"))
        reads = []
        hb.zones = ["/zone"]
        hb.thermal = lambda now: reads.append(now)
        cg.boottime = lambda: 42.0
        cg.taint = lambda: 512
        hb.beat("0123456789abcdef")
        self.assertEqual(len(reads), 1)
        cg.taint = lambda: 512 | 128
        hb.beat("0123456789abcdef")
        self.assertEqual(len(reads), 1)
        self.assertEqual(hb.tmax, "-")


class TestAtStop(Base):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.dir.name, "panic_on_oops")
        with open(self.path, "w") as f:
            f.write("0\n")

    def value(self):
        with open(self.path) as f:
            return f.read().strip()

    def test_only_while_the_system_shuts_down(self):
        cg.run_out = lambda cmd, timeout: "running\n"
        cg.at_stop("", self.path)
        self.assertEqual(self.value(), "0")
        cg.run_out = lambda cmd, timeout: "stopping\n"
        cg.at_stop("dry", self.path)
        self.assertEqual(self.value(), "0")
        cg.at_stop("", self.path)
        self.assertEqual(self.value(), "1")
