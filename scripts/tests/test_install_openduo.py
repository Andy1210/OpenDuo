"""scripts/install-openduo.sh against a pretend phone (tests/fakephone.py as
adb and fastboot): python3 -m unittest discover -s tests (from scripts/).

The whole install runs when the WOA Project's files are on this machine
(OPENDUO_TEST_WOA, or firmware/woa-tools + firmware/uefi/2611.01 of the main
checkout): their pinned sha256 cannot be faked; --dual-boot also needs the FD
zip for making a dual-boot image. The dry run and the refusals need none of
them."""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_dualboot_image as dbt  # noqa: E402  (made-up kernels, boot images, GPTs)

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "install-openduo.sh")
SERIAL = "FAKE0DUO2X42"
OTHER = "OTHERPHONE77"
PROTECTED = ("modemst1", "modemst2", "fsg", "fsc", "persist", "sfpd")
FD_ZIP = (
    "Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.FD.for.making.your.own.Dual.Boot.Image.zip"
)
OTHER_PARTS = (
    "devinfo",
    "misc",
    "boot_a",
    "boot_b",
    "modem_a",
    "dsp_a",
    "vendor_boot_a",
    "super",
    "rawdump",
)


def woa_dir():
    d = os.environ.get("OPENDUO_TEST_WOA")
    if d:
        return d
    try:
        common = subprocess.run(
            ["git", "-C", HERE, "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
        ).stdout.strip()
    except OSError:
        return None
    root = os.path.dirname(common) if common else None
    if not root:
        return None
    files = {
        "parted": os.path.join(root, "firmware/woa-tools/parted"),
        "surfaceduo2-headless.img": os.path.join(
            root, "firmware/woa-tools/surfaceduo2-headless.img"
        ),
        "Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.Fast.Boot.zip": os.path.join(
            root,
            "firmware/uefi/2611.01/Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.Fast.Boot.zip",
        ),
    }
    if not all(os.path.isfile(p) for p in files.values()):
        return None
    fd = os.path.join(root, "firmware/uefi/2611.01", FD_ZIP)
    if os.path.isfile(fd):  # only --dual-boot needs it
        files[FD_ZIP] = fd
    return files


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class Installer(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)
        self.phone = os.path.join(self.t, "phone")
        os.makedirs(os.path.join(self.phone, "blk"))
        for i, p in enumerate(PROTECTED + OTHER_PARTS):
            with open(os.path.join(self.phone, "blk", p), "wb") as f:
                f.write(bytes([i + 1]) * (4096 * (i + 1)))
        self.state = {
            "mode": "android",
            "serial": SERIAL,
            "unlocked": "yes",
            "product": "surfaceduo2",
            "others": [OTHER],
            "sda_sectors": 58191872,
            "sda": [
                {"num": 1, "name": "ssd", "start": 6, "end": 7},
                {"num": 2, "name": "persist", "start": 8, "end": 8199, "fs": "ext4"},
                {"num": 7, "name": "vm-data", "start": 89480, "end": 97835},
                {"num": 8, "name": "userdata", "start": 98048, "end": 58191866},
            ],
        }
        # persist lives on sda in the table and as a file under its name
        self.write_state()
        self.bin = os.path.join(self.t, "bin")
        os.makedirs(self.bin)
        for tool in ("adb", "fastboot"):
            os.symlink(os.path.join(HERE, "fakephone.py"), os.path.join(self.bin, tool))
        self.images = os.path.join(self.t, "release")
        os.makedirs(self.images)
        self.rootfs = os.path.join(self.images, "openduo-0.1.0-surface-duo2-rootfs.img")
        self.esp = os.path.join(self.images, "openduo-0.1.0-surface-duo2-esp.img")
        with open(self.rootfs, "wb") as f:
            f.write(b"ext4" * 50000)
        with open(self.esp, "wb") as f:
            f.write(b"FAT" * 30000)
        with open(os.path.join(self.images, "SHA256SUMS"), "w") as f:
            for p in (self.rootfs, self.esp):
                f.write("%s  %s\n" % (sha(p), os.path.basename(p)))
        self.backup = os.path.join(self.t, "backup")
        self.woa = os.path.join(self.t, "woa")
        os.makedirs(self.woa)

    def write_state(self):
        with open(os.path.join(self.phone, "state.json"), "w") as f:
            json.dump(self.state, f)

    def read_state(self):
        with open(os.path.join(self.phone, "state.json")) as f:
            return json.load(f)

    def log(self):
        p = os.path.join(self.phone, "log")
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return f.read().splitlines()

    def run_installer(self, *args, env=None):
        env = dict(
            os.environ,
            FAKEPHONE=self.phone,
            ADB=os.path.join(self.bin, "adb"),
            FASTBOOT=os.path.join(self.bin, "fastboot"),
            XDG_CACHE_HOME=os.path.join(self.t, "cache"),
            **(env or {}),
        )
        cmd = [SCRIPT, "--backup", self.backup, "--images", self.images, "--woa", self.woa, *args]
        return subprocess.run(
            cmd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300
        )

    def use_woa(self, dual=False):
        files = woa_dir()
        if not files:
            self.skipTest("the WOA Project's files are not on this machine (OPENDUO_TEST_WOA)")
        if isinstance(files, str):
            files = {n: os.path.join(files, n) for n in os.listdir(files)}
        if dual and FD_ZIP not in files:
            self.skipTest("the WOA Project's FD zip is not on this machine (OPENDUO_TEST_WOA)")
        for name, path in files.items():
            os.symlink(path, os.path.join(self.woa, name))

    def assert_never_other(self):
        for line in self.log():
            self.assertNotIn(OTHER, line)
            self.assertNotIn("kill-server", line)
            self.assertNotIn("start-server", line)

    # --- the dry run -----------------------------------------------------------

    def test_dry_run_runs_only_the_device_lists(self):
        r = self.run_installer("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        ran = {" ".join(line.split()[:2]) for line in self.log()}
        self.assertLessEqual(
            ran, {"adb devices", "adb version", "fastboot devices", "fastboot --version"}, ran
        )
        out = r.stdout
        for want in (
            "reboot bootloader",
            "getvar unlocked",
            "surfaceduo2-headless.img",
            "parted -m -s /dev/block/sda unit s print",
            "mkpart esp fat32",
            "mkpart linux ext4",
            "set ESPN esp on",
            "exec-in",
            "boot_a",
            "boot_b",
            "reboot",
            "curl",
        ):
            self.assertIn(want, out)
        self.assertNotIn(SERIAL, out + r.stderr)
        self.assertIn(SERIAL[:2] + "…" + SERIAL[-2:], out)
        self.assertFalse(os.path.exists(self.backup))
        self.assertEqual(self.read_state()["mode"], "android")
        self.assert_never_other()

    def test_dry_run_without_a_phone(self):
        self.state["mode"] = "off"
        self.write_state()
        r = self.run_installer("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no Surface Duo 2 connected", r.stdout)
        self.assert_never_other()

    # --- refusals --------------------------------------------------------------

    def test_no_phone(self):
        self.state["mode"] = "off"
        self.write_state()
        self.use_woa()
        r = self.run_installer("--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no Surface Duo 2 found", r.stderr)
        self.assert_never_other()

    def test_locked_bootloader_stops_before_anything(self):
        self.state["unlocked"] = "no"
        self.write_state()
        self.use_woa()
        r = self.run_installer("--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bootloader is locked", r.stderr)
        self.assertFalse([x for x in self.log() if " boot " in x or "exec-in" in x])
        self.assert_never_other()

    def test_installed_phone_needs_reinstall(self):
        self.state["sda"][-1:] = [
            {
                "num": 8,
                "name": "esp",
                "start": 98048,
                "end": 360191,
                "fs": "fat32",
                "flags": "boot, esp",
            },
            {"num": 9, "name": "linux", "start": 360192, "end": 58191866, "fs": "ext4"},
        ]
        self.write_state()
        self.use_woa()
        r = self.run_installer("--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--reinstall", r.stderr)
        self.assertFalse([x for x in self.log() if "exec-in" in x])

    def test_a_product_that_is_not_a_duo2_is_left_alone(self):
        self.state["mode"] = "fastboot"
        self.state["product"] = "dreamlte"
        self.write_state()
        self.use_woa()
        r = self.run_installer("--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no Surface Duo 2 found", r.stderr)
        self.assertFalse([x for x in self.log() if " boot " in x])

    # --- USB permissions (Linux: no udev rule for the phone) --------------------

    def assert_udev_advice(self, text):
        self.assertIn("no permissions", text)
        self.assertIn("sudo sh " + os.path.join(os.path.dirname(SCRIPT), "udev-rules.sh"), text)
        self.assertIn("unplug the phone", text)
        self.assertIn("adb kill-server", text)
        # short lines: a long pasted line breaks in some terminals
        lines = text.splitlines()
        start = [i for i, x in enumerate(lines) if "lists the phone" in x][0]
        end = [i for i, x in enumerate(lines) if "kill-server" in x][0]
        for line in lines[start : end + 1]:
            if "udev-rules.sh" not in line:
                self.assertLessEqual(len(line), 76, line)

    def test_no_permission_in_fastboot(self):
        self.state["mode"] = "fastboot"
        self.state["noperm"] = ["fastboot"]
        self.write_state()
        self.use_woa()
        r = self.run_installer("--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assert_udev_advice(r.stderr)
        # never `fastboot -s no ...`: it would wait for ever
        self.assertEqual([x for x in self.log() if x.startswith("fastboot -s")], [])
        self.assert_never_other()

    def test_no_permission_in_the_recovery(self):
        self.state["mode"] = "fastboot"
        self.state["noperm"] = ["recovery"]
        self.write_state()
        self.use_woa()
        r = self.run_installer("--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("adb lists the phone", r.stderr)
        self.assert_udev_advice(r.stderr)
        self.assertEqual(self.read_state()["mode"], "recovery")
        self.assertFalse([x for x in self.log() if " shell " in x or "exec-" in x])
        self.assert_never_other()

    def test_dry_run_names_the_udev_fix(self):
        self.state["mode"] = "fastboot"
        self.state["noperm"] = ["fastboot"]
        self.write_state()
        r = self.run_installer("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_udev_advice(r.stdout)

    # --- steps, times and progress -------------------------------------------------

    def test_progress_of_the_big_copies(self):
        """A 32 MiB root image (from its .xz) and a 32 MiB partition, copied
        slowly: both in the background, with progress lines."""
        self.use_woa()
        big = bytes(range(256)) * (32 * 4096)
        with open(self.rootfs, "wb") as f:
            f.write(big)
        rootfs_sha = sha(self.rootfs)
        subprocess.run(["xz", "-0", "-T1", self.rootfs], check=True)
        with open(os.path.join(self.images, "SHA256SUMS"), "w") as f:
            f.write("%s  %s\n" % (rootfs_sha, os.path.basename(self.rootfs)))
            f.write("%s  %s\n" % (sha(self.rootfs + ".xz"), os.path.basename(self.rootfs) + ".xz"))
            f.write("%s  %s\n" % (sha(self.esp), os.path.basename(self.esp)))
        with open(os.path.join(self.phone, "blk", "modem_a"), "wb") as f:
            f.write(b"M" * (32 << 20))
        self.state["slow"] = 0.08
        self.write_state()
        r = self.run_installer("--yes", env={"OPENDUO_PROGRESS_EVERY": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        out = r.stdout
        for n in range(1, 7):
            self.assertIn("[%d/6] " % n, out)
        self.assertIn("(step 4 took ", out)
        self.assertIn("unpacking " + os.path.basename(self.rootfs), out)
        self.assertIn("copying modem_a (32 MiB)", out)
        self.assertRegex(out, r"ok   modem_a \(32 MiB in \d+ s, \d+ MB/s\)")
        self.assertRegex(out, r"written \(32 MiB in \d+ s, \d+ MB/s\)")
        self.assertRegex(out, r"\d+ (KiB|MiB) of 32 MiB \(\d+ %\), \d+ MB/s")
        self.assertIn("Done on this computer in ", out)
        st = self.read_state()
        linux = [p for p in st["sda"] if p["name"] == "linux"][0]
        self.assertEqual(sha(os.path.join(self.phone, "blk", "sda%d" % linux["num"])), rootfs_sha)
        with open(os.path.join(self.backup, "modem_a.img"), "rb") as f:
            self.assertEqual(f.read(), b"M" * (32 << 20))

    def test_ctrl_c_stops_a_copy_in_the_background(self):
        """A background copy ignores the terminal's Ctrl-C; the installer
        stops it, so nothing goes on reading or writing the phone."""
        self.use_woa()
        with open(os.path.join(self.phone, "blk", "modem_a"), "wb") as f:
            f.write(b"M" * (32 << 20))
        self.state["slow"] = 0.2
        self.write_state()
        env = dict(
            os.environ,
            FAKEPHONE=self.phone,
            ADB=os.path.join(self.bin, "adb"),
            FASTBOOT=os.path.join(self.bin, "fastboot"),
            XDG_CACHE_HOME=os.path.join(self.t, "cache"),
        )
        cmd = [SCRIPT, "--backup", self.backup, "--images", self.images, "--woa", self.woa, "--yes"]
        p = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        part = os.path.join(self.backup, "modem_a.img.part")
        for _ in range(300):
            if os.path.exists(part) and os.path.getsize(part) > 0:
                break
            time.sleep(0.1)
        os.killpg(p.pid, signal.SIGINT)  # what the terminal sends to its foreground group
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 130, err)
        self.assertIn("stopped", err)
        size = os.path.getsize(part)
        time.sleep(1.5)
        self.assertEqual(os.path.getsize(part), size, "the copy went on after Ctrl-C")
        self.assertLess(size, 32 << 20)
        self.assertFalse([x for x in self.log() if "exec-in" in x])

    # --- the whole install -----------------------------------------------------

    def test_install_from_android(self):
        self.use_woa()
        before = {p: sha(os.path.join(self.phone, "blk", p)) for p in PROTECTED}
        r = self.run_installer("--yes")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        st = self.read_state()
        self.assertEqual(st["mode"], "off")
        parts = {p["name"]: p for p in st["sda"]}
        self.assertNotIn("userdata", parts)
        self.assertEqual((parts["esp"]["start"], parts["esp"]["end"]), (98048, 98048 + 262144 - 1))
        self.assertEqual(
            (parts["linux"]["start"], parts["linux"]["end"]), (98048 + 262144, 58191866)
        )
        self.assertIn("esp", parts["esp"].get("flags", ""))
        blk = os.path.join(self.phone, "blk")
        self.assertEqual(sha(os.path.join(blk, "sda%d" % parts["esp"]["num"])), sha(self.esp))
        self.assertEqual(sha(os.path.join(blk, "sda%d" % parts["linux"]["num"])), sha(self.rootfs))
        uefi = os.path.join(self.woa, "uefi_nosb.img")
        for s in ("a", "b"):
            self.assertEqual(sha(os.path.join(blk, "boot_" + s)), sha(uefi))
        for p in PROTECTED:
            self.assertEqual(sha(os.path.join(blk, p)), before[p], p)
        # the backup: every partition but userdata and super, checked
        with open(os.path.join(self.backup, "SHA256SUMS")) as f:
            sums = f.read()
        for p in PROTECTED + ("devinfo", "misc", "boot_a", "boot_b"):
            self.assertIn("  %s.img\n" % p, sums)
            self.assertEqual(
                sha(os.path.join(self.backup, p + ".img")),
                before.get(p) or sha(os.path.join(self.backup, p + ".img")),
            )
        self.assertNotIn("super.img", sums)
        self.assertTrue(os.path.exists(os.path.join(self.backup, "parted-sda.txt")))
        self.assertEqual(os.stat(self.backup).st_mode & 0o777, 0o700)
        self.assertNotIn(SERIAL, r.stdout + r.stderr)
        self.assert_never_other()
        for n in range(1, 7):
            self.assertIn("[%d/6] " % n, r.stdout)
        self.assertIn("Done on this computer in ", r.stdout)
        self.assertIn("Touch does not work before that restart", r.stdout)

    def test_files_given_as_links(self):
        """The release files and the WOA files may be symbolic links (put there
        by hand): sizes and checks follow them."""
        self.use_woa()
        uefi = os.path.join(self.t, "uefi_nosb.img")
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys, zipfile; open(sys.argv[3], 'wb').write("
                "zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))",
                os.path.join(
                    self.woa, "Surface.Duo.2.UEFI-v2611.01.Secure.Boot.Disabled.Fast.Boot.zip"
                ),
                "Surface Duo 2 UEFI (Secure Boot Disabled) (Fast Boot)/uefi_nosb.img",
                uefi,
            ],
            check=True,
        )
        link = os.path.join(self.woa, "uefi_nosb.img")
        if os.path.lexists(link):  # OPENDUO_TEST_WOA may bring one
            os.remove(link)
        os.symlink(uefi, link)
        links = os.path.join(self.t, "links")
        os.makedirs(links)
        for name in os.listdir(self.images):
            os.symlink(os.path.join(self.images, name), os.path.join(links, name))
        self.images = links
        r = self.run_installer("--yes")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        st = self.read_state()
        blk = os.path.join(self.phone, "blk")
        linux = [p for p in st["sda"] if p["name"] == "linux"][0]
        self.assertEqual(sha(os.path.join(blk, "sda%d" % linux["num"])), sha(self.rootfs))
        for s in ("a", "b"):
            self.assertEqual(sha(os.path.join(blk, "boot_" + s)), sha(uefi))

    def test_a_second_run_resumes_the_backup(self):
        self.use_woa()
        self.state["unlocked"] = "yes"
        self.write_state()
        sda = os.path.join(self.phone, "blk", "sda")  # its GPT, as dd reads it
        with open(sda, "wb") as f:
            f.write(b"stock GPT" * 3000)
        first = self.run_installer("--yes")
        self.assertEqual(first.returncode, 0, first.stderr)
        with open(sda, "wb") as f:
            f.write(b"OpenDuo's GPT" * 2000)
        self.state = self.read_state()
        self.state["mode"] = "recovery"
        self.write_state()
        again = self.run_installer("--yes", "--reinstall")
        self.assertEqual(again.returncode, 0, again.stderr + again.stdout[-2000:])
        self.assertIn("(saved before)", again.stdout)
        # the first run's tables are kept; today's are beside them
        b = self.backup
        with open(os.path.join(b, "gpt-sda-head.bin"), "rb") as f:
            self.assertEqual(f.read(), (b"stock GPT" * 3000)[: 6 * 4096])
        with open(os.path.join(b, "gpt-sda-head.now.bin"), "rb") as f:
            self.assertEqual(f.read(), (b"OpenDuo's GPT" * 2000)[: 6 * 4096])
        with open(os.path.join(b, "parted-sda.m.txt")) as f:
            self.assertIn(":userdata:", f.read())
        with open(os.path.join(b, "parted-sda.now.m.txt")) as f:
            now = f.read()
        self.assertIn(":esp:", now)
        self.assertNotIn(":userdata:", now)
        self.assertTrue(os.path.exists(os.path.join(b, "parted-sda.txt")))
        self.assertTrue(os.path.exists(os.path.join(b, "parted-sda.now.txt")))
        # the Android boot images saved by the first run are still there
        self.assertIn("boot_a (the earlier backup is kept", again.stdout)
        with open(os.path.join(self.backup, "boot_a.img"), "rb") as f:
            self.assertEqual(
                f.read(),
                bytes([PROTECTED.__len__() + OTHER_PARTS.index("boot_a") + 1])
                * (4096 * (len(PROTECTED) + OTHER_PARTS.index("boot_a") + 1)),
            )

    # --- dual boot ---------------------------------------------------------------

    DUAL_LINUX_END = 49803007  # 32 GiB before sector 58191866, from a 1 MiB boundary

    def dual_phone(self, active="b"):
        """Android's boot images in boot_a and boot_b (other kernels, so the
        slot used shows; 8 MiB partitions), and sde's GPT, which holds them."""
        blk = os.path.join(self.phone, "blk")
        self.boot = {}
        for i, s in enumerate("ab"):
            img = dbt.boot_image(dbt.kernel(1, size=0x3000 + i * 0x1000))
            with open(os.path.join(blk, "boot_" + s), "wb") as f:
                f.write(img + bytes((8 << 20) - len(img)))
            self.boot[s] = img
        attrs = {s: dbt.ACTIVE if s == active else dbt.INACTIVE for s in "ab"}
        if active == "both":
            attrs = {"a": dbt.ACTIVE, "b": dbt.ACTIVE}
        with open(os.path.join(blk, "sde"), "wb") as f:
            f.write(dbt.gpt_head(attrs))
        self.state["disks"] = {
            "sde": [
                {"num": 1, "name": "xbl_a", "start": 10, "end": 109},
                {"num": 2, "name": "boot_a", "start": 110, "end": 209},
                {"num": 3, "name": "boot_b", "start": 210, "end": 309},
            ]
        }
        self.write_state()

    def expected_hybrid(self, slot, select="menu", open_boots=None, **menu):
        fd, _ = dbt.dbi.read_fd(os.path.join(self.woa, FD_ZIP))
        settings = dbt.dbi.menu_settings(**menu) if select == "menu" else None
        return dbt.dbi.build(self.boot[slot], fd, select, open_boots, settings)

    def assert_boot_slots_hold(self, image):
        for s in ("a", "b"):
            with open(os.path.join(self.phone, "blk", "boot_" + s), "rb") as f:
                self.assertEqual(f.read(len(image)), image, "boot_" + s)

    def assert_nothing_written(self):
        self.assertFalse(
            [
                x
                for x in self.log()
                if "exec-in" in x or "mkpart" in x or " rm " in x or "openduo-write" in x
            ]
        )

    def boot_writes(self, since=0):
        """The boot slots in the order they were written."""
        return re.findall(r"of=/dev/block/by-name/(boot_[ab]) ", "\n".join(self.log()[since:]))

    def android_update(self, slot):
        """What an Android system update does: Android's new boot image in a
        slot (another kernel, a later patch level), which becomes the active
        one."""
        img = dbt.boot_image(dbt.kernel(1, size=0x5000), osv=0x1600018B)
        blk = os.path.join(self.phone, "blk")
        with open(os.path.join(blk, "boot_" + slot), "wb") as f:
            f.write(img + bytes((8 << 20) - len(img)))
        with open(os.path.join(blk, "sde"), "wb") as f:
            f.write(dbt.gpt_head({s: dbt.ACTIVE if s == slot else dbt.INACTIVE for s in "ab"}))
        self.state = self.read_state()
        self.state["mode"] = "android"
        self.write_state()
        return img

    def test_dual_boot_dry_run(self):
        r = self.run_installer("--dry-run", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        ran = {" ".join(line.split()[:2]) for line in self.log()}
        self.assertLessEqual(
            ran, {"adb devices", "adb version", "fastboot devices", "fastboot --version"}, ran
        )
        out = r.stdout
        for want in (
            FD_ZIP,
            "--active-slot",
            "duo2-dualboot-image --boot",
            " --menu-default openduo --menu-timeout 3 --out",
            "bs=4096 count=6",
            "gpt-sdX-head.now.bin",
            "dd if=/dev/block/by-name/boot_a bs=4096 count=17",
            "duo2-dualboot-image --kind HEAD",
            "It stops here when Android on the phone is not the backup's",
            "mkpart esp fat32",
            "mkpart linux ext4 LSTARTs LENDs",
            "mkpart userdata USTARTs ENDs",
            "dd if=/dev/zero of=/dev/block/sdaUN",
            "in boot_a and boot_b, the slot Android does not start from first, then the other",
            "the last 32.0 GiB",
            "after the bootloader's unlocked warning: OpenDuo's boot menu (OpenDuo,",
            "no key OpenDuo starts after 3 s (a volume key stops the countdown)",
            "factory reset",
            "reboot",
        ):
            self.assertIn(want, out)
        # the slot Android does not start from first: the dry run cannot know which
        img = os.path.join(self.backup, "openduo-dualboot.img")
        writes = re.findall(r"dd of=/dev/block/by-name/(boot_\w+) bs=4194304' '<' (\S+)", out)
        self.assertEqual(writes, [("boot_OTHER", img), ("boot_SLOT", img)])
        self.assertNotIn("the UEFI into boot_", out)
        self.assertNotIn(SERIAL, out + r.stderr)
        self.assertNotIn("--select", out)
        self.assertFalse(os.path.exists(self.backup))
        r = self.run_installer(
            "--dry-run", "--dual-boot", "--menu-default", "android", "--menu-timeout", "07"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(" --menu-default android --menu-timeout 7 --out", r.stdout)
        self.assertIn("no key Android starts after 7 s", r.stdout)
        r = self.run_installer("--dry-run", "--dual-boot", "--android-boot", "/x/boot.img")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--boot /x/boot.img", r.stdout)
        self.assertNotIn("It stops here when Android on the phone", r.stdout)
        self.assertNotIn("--kind", r.stdout)

    def test_dual_boot_options_are_checked_first(self):
        for args, want in (
            (("--android-size", "40G"), "go with --dual-boot"),
            (("--android-boot", "boot.img"), "go with --dual-boot"),
            (("--menu-timeout", "5"), "go with --dual-boot"),
            (("--menu-default", "android"), "go with --dual-boot"),
            (("--dual-boot", "--select", "hinge"), "unknown option --select"),
            (("--dual-boot", "--open-boots", "android"), "unknown option --open-boots"),
            (("--dual-boot", "--menu-default", "windows"), "--menu-default is openduo or android"),
            (("--dual-boot", "--menu-timeout", "0"), "1 to 60"),
            (("--dual-boot", "--menu-timeout", "61"), "1 to 60"),
            (("--dual-boot", "--menu-timeout", "3s"), "1 to 60"),
            (("--update-boot", "--reinstall"), "not with --reinstall or --android-size"),
            (("--update-boot", "--android-size", "40G"), "not with --reinstall or --android-size"),
            (("--dual-boot", "--android-size", "4G"), "at least 8G"),
            (("--dual-boot", "--android-size", "lots"), "a size like 32G"),
        ):
            r = self.run_installer("--dry-run", *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn(want, r.stderr, args)
            self.assertEqual(self.log(), [], args)

    def test_dual_boot_install_from_android(self):
        self.use_woa(dual=True)
        self.dual_phone(active="b")
        before = {p: sha(os.path.join(self.phone, "blk", p)) for p in PROTECTED}
        r = self.run_installer("--yes", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        out = r.stdout
        st = self.read_state()
        self.assertEqual(st["mode"], "off")
        parts = {p["name"]: p for p in st["sda"]}
        self.assertEqual((parts["esp"]["start"], parts["esp"]["end"]), (98048, 360191))
        self.assertEqual(
            (parts["linux"]["start"], parts["linux"]["end"]), (360192, self.DUAL_LINUX_END)
        )
        u = parts["userdata"]
        self.assertEqual((u["start"], u["end"]), (self.DUAL_LINUX_END + 1, 58191866))
        self.assertEqual(u["start"] % 256, 0)  # a 1 MiB boundary
        self.assertGreaterEqual((u["end"] - u["start"] + 1) * 4096, 32 << 30)
        self.assertLess((u["end"] - u["start"] + 1) * 4096, (32 << 30) + (1 << 20))
        self.assertIn("esp", parts["esp"].get("flags", ""))
        blk = os.path.join(self.phone, "blk")
        self.assertEqual(sha(os.path.join(blk, "sda%d" % parts["esp"]["num"])), sha(self.esp))
        self.assertEqual(sha(os.path.join(blk, "sda%d" % parts["linux"]["num"])), sha(self.rootfs))
        with open(os.path.join(blk, "sda%d" % u["num"]), "rb") as f:
            self.assertEqual(f.read(), bytes(4 << 20))
        # the dual-boot image from the ACTIVE slot (b), into both slots
        hybrid = self.expected_hybrid("b")
        self.assert_boot_slots_hold(hybrid)
        with open(os.path.join(self.backup, "openduo-dualboot.img"), "rb") as f:
            self.assertEqual(f.read(), hybrid)
        # the backup has Android's own boot images, as they were
        with open(os.path.join(self.backup, "boot_b.img"), "rb") as f:
            self.assertEqual(f.read(len(self.boot["b"])), self.boot["b"])
        for p in PROTECTED:
            self.assertEqual(sha(os.path.join(blk, p)), before[p], p)
        for want in (
            "Android starts from slot b",
            "note: boot_a and boot_b held different boot images",
            "boot_b: active, successful",
            "userdata sectors %d-58191866 (32.0 GiB, Android's data, new and empty)"
            % (self.DUAL_LINUX_END + 1),
            "after the bootloader's unlocked warning: OpenDuo's boot menu (OpenDuo,",
            "the choice: the boot menu after the bootloader's warning (OpenDuo, Android, Android recovery",
            "no key -> OpenDuo after 3 s",
            "the start of Android's userdata cleared",
            "ok   the dual-boot image into boot_a",
            "ok   the dual-boot image into boot_b",
            "factory reset",
            "Dual boot: after the bootloader's warning OpenDuo's boot menu shows",
            "Leave the keys alone until the home screen is up",
            "Do not hold Volume Up while the Microsoft logo shows",
            "in boot_a, then boot_b (the one Android starts from)",
        ):
            self.assertIn(want, out)
        self.assertNotIn("Not tested", out)
        # the slot Android does not start from first
        self.assertEqual(self.boot_writes(), ["boot_a", "boot_b"])
        self.assertNotIn(SERIAL, out + r.stderr)
        self.assert_never_other()

    def test_dual_boot_menu_settings_and_another_size(self):
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        r = self.run_installer(
            "--yes", "--dual-boot", "--menu-default", "android", "--menu-timeout", "5",
            "--android-size", "40960M",
        )  # fmt: skip
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.assert_boot_slots_hold(self.expected_hybrid("a", default="android", timeout=5))
        self.assertEqual(self.boot_writes(), ["boot_b", "boot_a"])
        u = [p for p in self.read_state()["sda"] if p["name"] == "userdata"][0]
        self.assertGreaterEqual((u["end"] - u["start"] + 1) * 4096, 40 << 30)
        self.assertIn("no key Android starts after 5 s", r.stdout)
        self.assertIn("OpenDuo's first start comes only when you choose it", r.stdout)
        self.assertIn("Do not hold Volume Up while the Microsoft logo shows", r.stdout)
        self.assertIn("in boot_b, then boot_a (the one Android starts from)", r.stdout)

    def test_dual_boot_leaves_linux_at_least_16_gib(self):
        self.use_woa(dual=True)
        self.dual_phone()
        r = self.run_installer("--yes", "--dual-boot", "--android-size", "210G")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("it needs at least 16.0 GiB: a smaller --android-size", r.stderr)
        self.assert_nothing_written()

    def test_dual_boot_needs_one_active_slot(self):
        self.use_woa(dual=True)
        self.dual_phone(active="both")
        r = self.run_installer("--yes", "--dual-boot")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("both of boot_a and boot_b is marked active", r.stderr)
        self.assert_nothing_written()

    def test_dual_boot_refuses_a_backup_that_holds_the_uefi(self):
        """A backup made after OpenDuo was installed holds the UEFI in
        boot_a/boot_b: no image from it; --android-boot names Android's."""
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        uefi = bytearray(dbt.kernel(1, size=0x3000))
        uefi[0x1098:0x109C] = b"_FVH"
        with open(os.path.join(self.phone, "blk", "boot_a"), "wb") as f:
            f.write(dbt.boot_image(bytes(uefi)) + bytes(8 << 20))
        r = self.run_installer("--yes", "--dual-boot")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("holds a UEFI", r.stderr)
        self.assertIn("--android-boot FILE", r.stderr)
        self.assert_nothing_written()
        given = os.path.join(self.t, "android-boot.img")
        with open(given, "wb") as f:
            f.write(self.boot["b"])
        self.state = self.read_state()
        self.state["mode"] = "recovery"
        self.write_state()
        r = self.run_installer("--yes", "--dual-boot", "--android-boot", given)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.assert_boot_slots_hold(self.expected_hybrid("b"))

    def openduo_layout(self, with_android=False):
        self.state["sda"][-1:] = [
            {
                "num": 8,
                "name": "esp",
                "start": 98048,
                "end": 360191,
                "fs": "fat32",
                "flags": "boot, esp",
            },
            {"num": 9, "name": "linux", "start": 360192, "end": 58191866, "fs": "ext4"},
        ]
        for n in (8, 9):  # OpenDuo's, as the earlier install left them
            with open(os.path.join(self.phone, "blk", "sda%d" % n), "wb") as f:
                f.write(b"OpenDuo" * 1000)
        if with_android:
            self.state["sda"][-1]["end"] = self.DUAL_LINUX_END
            self.state["sda"].append(
                {"num": 10, "name": "userdata", "start": self.DUAL_LINUX_END + 1, "end": 58191866}
            )
            with open(os.path.join(self.phone, "blk", "sda10"), "wb") as f:
                f.write(b"Android's own data" * 1000)
        self.write_state()

    def test_dual_boot_from_openduo_alone(self):
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        self.openduo_layout()
        r = self.run_installer("--yes", "--dual-boot")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--reinstall", r.stderr)
        self.assert_nothing_written()
        self.state = self.read_state()
        self.state["mode"] = "recovery"
        self.write_state()
        r = self.run_installer("--yes", "--reinstall", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.assertIn("OpenDuo and everything stored in it is erased", r.stdout)
        parts = {p["name"]: p for p in self.read_state()["sda"]}
        self.assertEqual(
            (parts["esp"]["num"], parts["esp"]["start"], parts["esp"]["end"]), (8, 98048, 360191)
        )
        self.assertEqual(
            (parts["linux"]["start"], parts["linux"]["end"]), (360192, self.DUAL_LINUX_END)
        )
        self.assertEqual(
            (parts["userdata"]["start"], parts["userdata"]["end"]),
            (self.DUAL_LINUX_END + 1, 58191866),
        )
        blk = os.path.join(self.phone, "blk")
        self.assertEqual(sha(os.path.join(blk, "sda%d" % parts["linux"]["num"])), sha(self.rootfs))
        self.assert_boot_slots_hold(self.expected_hybrid("a"))

    def test_dual_boot_reinstall_keeps_android(self):
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        self.openduo_layout(with_android=True)
        android = sha(os.path.join(self.phone, "blk", "sda10"))
        table = self.read_state()["sda"]
        # --reinstall alone would put the UEFI alone into boot_a/boot_b
        r = self.run_installer("--yes", "--reinstall")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--reinstall --dual-boot", r.stderr)
        self.assert_nothing_written()
        # another size would erase Android's data
        self.state = self.read_state()
        self.state["mode"] = "recovery"
        self.write_state()
        r = self.run_installer("--yes", "--reinstall", "--dual-boot", "--android-size", "40G")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("would erase Android's data", r.stderr)
        self.assert_nothing_written()
        r = self.run_installer("--yes", "--reinstall", "--dual-boot", "--android-size", "32G")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.assertIn("Android's userdata and its data are kept", r.stdout)
        self.assertNotIn("factory reset", r.stdout)
        self.assertEqual(self.read_state()["sda"], table)
        self.assertEqual(sha(os.path.join(self.phone, "blk", "sda10")), android)
        self.assertEqual(sha(os.path.join(self.phone, "blk", "sda9")), sha(self.rootfs))
        self.assert_boot_slots_hold(self.expected_hybrid("a"))

    def test_dual_boot_reinstall_after_a_stop_still_asks_for_the_reset(self):
        """A --dual-boot run that stopped after the partitions (its advice:
        run again with --reinstall --dual-boot) left Android's new userdata
        with its first 4 MiB cleared: Android never formatted it, so the
        factory reset is still needed."""
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        self.openduo_layout(with_android=True)
        sda10 = os.path.join(self.phone, "blk", "sda10")
        with open(sda10, "wb") as f:
            f.write(bytes(4 << 20) + b"what was there before" * 1000)
        before = sha(sda10)
        r = self.run_installer("--yes", "--reinstall", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        out = r.stdout
        for want in (
            "still empty, its first 4 MiB zeros (Android has not set it up yet)",
            "Android's userdata is kept, still empty",
            "Android's userdata is still empty: Android needs a factory reset",
            "Android's data is empty: before Android's first start, do the factory reset",
        ):
            self.assertIn(want, out)
        for never in ("Android keeps its data", "its data are kept", "Android's data) is kept"):
            self.assertNotIn(never, out)
        self.assertEqual(sha(sda10), before)  # read, never written
        self.assertFalse([x for x in self.log() if "of=/dev/block/sda10" in x])
        self.assert_boot_slots_hold(self.expected_hybrid("a"))

    # --- --update-boot -------------------------------------------------------------

    def partitions(self):
        """sha256 of every partition the pretend phone has, but boot_a/boot_b."""
        blk = os.path.join(self.phone, "blk")
        return {
            p: sha(os.path.join(blk, p)) for p in os.listdir(blk) if p not in ("boot_a", "boot_b")
        }

    def test_update_boot_dry_run(self):
        r = self.run_installer("--dry-run", "--update-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        ran = {" ".join(line.split()[:2]) for line in self.log()}
        self.assertLessEqual(
            ran, {"adb devices", "adb version", "fastboot devices", "fastboot --version"}, ran
        )
        out = r.stdout
        for want in (
            "release images: not needed",
            " --menu-default openduo --menu-timeout 3 --out",
            "head -c SIZE /dev/block/by-name/boot_a | sha256sum",
            "dd of=/dev/block/by-name/boot_OTHER bs=4194304",
            "dd of=/dev/block/by-name/boot_SLOT bs=4194304",
            "written into boot_a and boot_b, the slot Android does not start from first",
            "Nothing else is written: esp, linux and Android's userdata stay as they are.",
            "reboot",
        ):
            self.assertIn(want, out)
        for never in ("mkpart", " rm ", "sdaUN", "rootfs", "the ESP image", "Fast.Boot.zip"):
            self.assertNotIn(never, out)

    def test_update_boot_writes_boot_a_and_boot_b_only(self):
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        r = self.run_installer("--yes", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.assert_boot_slots_hold(self.expected_hybrid("a"))
        table = self.read_state()["sda"]
        before = self.partitions()
        already = "the dual-boot image to write, already"
        other = "another image (a dual-boot image with other settings"
        android = "Android's own boot image"
        for menu, now_a, now_b in (
            ({}, already, already),
            ({"timeout": 9}, other, other),
            ({"timeout": 9}, already, already),
            ({"default": "android"}, other, other),
            # Android's own boot image back in boot_a, as the backup has it
            ({"default": "android"}, android, already),
        ):
            self.state = self.read_state()
            self.state["mode"] = "android"
            self.write_state()
            if now_a == android:
                with open(os.path.join(self.backup, "boot_a.img"), "rb") as f:
                    saved = f.read()
                with open(os.path.join(self.phone, "blk", "boot_a"), "wb") as f:
                    f.write(saved)
            log = len(self.log())
            args = []
            if "timeout" in menu:
                args += ["--menu-timeout", str(menu["timeout"])]
            if "default" in menu:
                args += ["--menu-default", menu["default"]]
            r = self.run_installer("--yes", "--update-boot", *args)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
            out = r.stdout
            self.assertIn("release images: not needed", out)
            self.assertIn("boot_a now: " + now_a, out)
            self.assertIn("boot_b now: " + now_b, out)
            self.assert_boot_slots_hold(self.expected_hybrid("a", **menu))
            self.assertEqual(self.read_state()["sda"], table)
            self.assertEqual(self.partitions(), before)
            self.assertEqual(self.read_state()["mode"], "off")  # restarted
            if now_a == now_b == already:
                self.assertIn("nothing: boot_a and boot_b hold this dual-boot image already", out)
                self.assertEqual(self.boot_writes(log), [])
            else:
                self.assertIn("ok   the dual-boot image into boot_a", out)
                self.assertIn("ok   the dual-boot image into boot_b", out)
                self.assertEqual(self.boot_writes(log), ["boot_b", "boot_a"])
            self.assertNotIn("factory reset", out)
            self.assertNotIn("Not tested", out)
            self.assertNotIn(SERIAL, out + r.stderr)
        self.assert_never_other()

    def test_an_android_update_is_not_undone(self):
        """After an Android system update a slot holds Android's new boot
        image: a dual-boot image from the backup's older one is refused, the
        new one named with --android-boot is used."""
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        r = self.run_installer("--yes", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        new = self.android_update("b")
        table = self.read_state()["sda"]
        before = self.partitions()
        for args in (("--update-boot",), ("--reinstall", "--dual-boot")):
            log = len(self.log())
            r = self.run_installer("--yes", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(
                "boot_b holds Android's own boot image, but not the one in the backup", r.stderr
            )
            self.assertIn("Android was updated since the backup was made", r.stderr)
            self.assertIn(
                '--android-boot FILE (docs/INSTALL.md, "Android system updates")', r.stderr
            )
            self.assertNotIn(SERIAL, r.stdout + r.stderr)
            self.assertFalse(
                [x for x in self.log()[log:] if "exec-in" in x or "openduo-write" in x]
            )
            self.assertEqual(self.read_state()["sda"], table)
            self.assertEqual(self.partitions(), before)
            self.state = self.read_state()
            self.state["mode"] = "recovery"
            self.write_state()
        # the backup keeps the first run's GPT of boot_a's disk; today's beside it
        with open(os.path.join(self.backup, "gpt-sde-head.bin"), "rb") as f:
            self.assertEqual(f.read(), dbt.gpt_head({"a": dbt.ACTIVE, "b": dbt.INACTIVE}))
        with open(os.path.join(self.backup, "gpt-sde-head.now.bin"), "rb") as f:
            self.assertEqual(f.read(), dbt.gpt_head({"a": dbt.INACTIVE, "b": dbt.ACTIVE}))
        given = os.path.join(self.t, "boot_b-new.img")
        with open(os.path.join(self.phone, "blk", "boot_b"), "rb") as src:
            with open(given, "wb") as f:
                f.write(src.read())  # the whole partition, as dd reads it
        r = self.run_installer("--yes", "--update-boot", "--android-boot", given)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.assertIn("boot_b now: Android's own boot image", r.stdout)
        self.assertIn("boot_a now: another image", r.stdout)
        fd, _ = dbt.dbi.read_fd(os.path.join(self.woa, FD_ZIP))
        self.assert_boot_slots_hold(dbt.dbi.build(new, fd))
        self.assertEqual(self.read_state()["sda"], table)
        self.assertEqual(self.partitions(), before)
        # Both slots hold dual-boot images made from the new boot image now. A
        # run without --android-boot would build from the backup's older one
        # and put the older kernel back under the newer Android: refused.
        for args in (("--update-boot",), ("--update-boot", "--menu-timeout", "9")):
            self.state = self.read_state()
            self.state["mode"] = "recovery"
            self.write_state()
            log = len(self.log())
            r = self.run_installer("--yes", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(
                "boot_a holds a dual-boot image made from another Android boot image than "
                + os.path.join(self.backup, "boot_b.img"),
                r.stderr,
            )
            self.assertIn("Android on the phone is not the one in the backup", r.stderr)
            self.assertIn(
                '--android-boot FILE (docs/INSTALL.md, "Android system updates")', r.stderr
            )
            self.assertNotIn(SERIAL, r.stdout + r.stderr)
            self.assertEqual(self.boot_writes(log), [])
            self.assert_boot_slots_hold(dbt.dbi.build(new, fd))
        # the boot image Android runs with, named again: accepted and written
        r = self.run_installer(
            "--yes", "--update-boot", "--android-boot", given, "--menu-timeout", "9"
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        settings = dbt.dbi.menu_settings(timeout=9)
        self.assert_boot_slots_hold(dbt.dbi.build(new, fd, "menu", None, settings))
        self.assertEqual(self.read_state()["sda"], table)
        self.assertEqual(self.partitions(), before)

    def test_a_short_read_of_a_slot_stops_the_run(self):
        """The start of a slot that cannot be read whole never passes for a
        slot without Android."""
        self.use_woa(dual=True)
        self.dual_phone(active="a")
        r = self.run_installer("--yes", "--dual-boot")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout[-3000:])
        self.state = self.read_state()
        self.state["mode"] = "recovery"
        self.write_state()
        blk = os.path.join(self.phone, "blk", "boot_b")
        with open(blk, "rb") as f:
            whole = f.read()
        with open(blk, "wb") as f:
            f.write(whole[: 4096 * 16])  # dd reads 16 of the 17 blocks
        log = len(self.log())
        r = self.run_installer("--yes", "--update-boot", "--menu-timeout", "9")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not read the start of boot_b: stopped before anything", r.stderr)
        self.assertEqual(self.boot_writes(log), [])

    def test_update_boot_needs_openduo_beside_android(self):
        self.use_woa(dual=True)
        self.dual_phone(active="b")
        r = self.run_installer("--yes", "--update-boot")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("this phone has no OpenDuo", r.stderr)
        self.assert_nothing_written()
        self.openduo_layout()
        self.state["mode"] = "recovery"
        self.write_state()
        r = self.run_installer("--yes", "--update-boot")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("this phone has OpenDuo alone", r.stderr)
        self.assert_nothing_written()


class UdevRules(unittest.TestCase):
    """scripts/udev-rules.sh with stand-ins for id, getent and udevadm."""

    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)
        self.bin = os.path.join(self.t, "bin")
        os.makedirs(self.bin)
        self.rules = os.path.join(self.t, "rules.d", "51-surface-duo.rules")
        self.calls = os.path.join(self.t, "calls")

    def tool(self, name, body):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)

    def run_helper(self, *args, uid=0, plugdev=True):
        self.tool("id", "echo %d" % uid)
        self.tool("getent", "exit %d" % (0 if plugdev else 2))
        self.tool("udevadm", 'echo "udevadm $*" >> %s' % self.calls)
        env = dict(
            os.environ, PATH=self.bin + ":" + os.environ["PATH"], OPENDUO_UDEV_RULES=self.rules
        )
        helper = os.path.join(os.path.dirname(SCRIPT), "udev-rules.sh")
        return subprocess.run(["sh", helper, *args], env=env, capture_output=True, text=True)

    def test_writes_both_vendors_and_reloads(self):
        r = self.run_helper()
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.rules) as f:
            rules = [x for x in f.read().splitlines() if not x.startswith("#")]
        self.assertEqual(
            rules,
            [
                'SUBSYSTEM=="usb", ATTR{idVendor}=="%s", MODE="0660", GROUP="plugdev", '
                'TAG+="uaccess"' % v
                for v in ("045e", "18d1")
            ],
        )
        self.assertEqual(os.stat(self.rules).st_mode & 0o777, 0o644)
        with open(self.calls) as f:
            self.assertEqual(
                f.read().splitlines(),
                ["udevadm control --reload", "udevadm trigger --subsystem-match=usb"],
            )
        self.assertIn("unplug the phone", r.stdout)

    def test_no_plugdev_group(self):
        r = self.run_helper(plugdev=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.rules) as f:
            text = f.read()
        self.assertNotIn("GROUP", text)
        self.assertIn('MODE="0660", TAG+="uaccess"', text)

    def test_remove(self):
        self.run_helper()
        r = self.run_helper("--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.rules))

    def test_needs_root(self):
        r = self.run_helper(uid=1000)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sudo sh", r.stderr)
        self.assertFalse(os.path.exists(self.rules))


if __name__ == "__main__":
    unittest.main()
