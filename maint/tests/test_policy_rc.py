"""maint/policy-rc.d (which services a package may restart) and
install-policy-rc.sh (what it may replace): python3 -m unittest discover -s
tests (from maint/)."""

import os
import shutil
import subprocess
import tempfile
import unittest

MAINT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
POLICY = os.path.join(MAINT, "policy-rc.d")
INSTALL = os.path.join(MAINT, "install-policy-rc.sh")
# /usr/sbin/policy-rc.d of debian:trixie, byte for byte
DOCKER = """#!/bin/sh

# For most Docker users, "apt-get install" only happens during "docker build",
# where starting services doesn't work and often fails in humorous ways. This
# prevents those failures by stopping the services from attempting to start.

exit 101
"""


def read(path):
    with open(path) as f:
        return f.read()


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)


class Policy(Temp):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.d, "systemd", "system"))
        # a systemctl that says every unit is active, except the "idle" list
        self.bin = os.path.join(self.d, "bin")
        os.mkdir(self.bin)
        with open(os.path.join(self.bin, "systemctl"), "w") as f:
            f.write('#!/bin/sh\ncase "$3" in waydroid-container*) exit 3 ;; esac\nexit 0\n')
        os.chmod(os.path.join(self.bin, "systemctl"), 0o755)

    def ask(self, *args, run=None, package="somepkg"):
        env = dict(
            os.environ,
            DUO2_RUNDIR=run or self.d,
            PATH=self.bin + os.pathsep + os.environ["PATH"],
            DPKG_MAINTSCRIPT_PACKAGE=package,
        )
        return subprocess.run(["sh", POLICY, *args], env=env, check=False).returncode

    def marked(self):
        path = os.path.join(self.d, "reboot-required.pkgs")
        return read(path).split() if os.path.exists(path) else []

    def test_held_back(self):
        for unit in (
            "seatd.service",
            "ModemManager.service",
            "rmtfs.service",
            "qrtr-ns.service",
            "bluetooth.service",
            "wpa_supplicant@wlan0.service",
            "hexagonrpcd.service",
        ):
            self.assertEqual(self.ask(unit, "restart"), 101, unit)
        # invoke-rc.d's form: an option, the name without its suffix, a runlevel
        self.assertEqual(self.ask("--quiet", "bluetooth", "force-reload", "5"), 101)

    def test_others_restart(self):
        for unit in ("upower.service", "ssh.service", "systemd-resolved.service"):
            self.assertEqual(self.ask(unit, "restart"), 0, unit)
        self.assertEqual(self.marked(), [])

    def test_start_stop_reload_allowed(self):
        for action in ("start", "stop", "reload"):
            self.assertEqual(self.ask("ModemManager.service", action), 0, action)

    def test_reboot_asked_only_for_a_running_unit(self):
        self.ask("waydroid-container.service", "restart", package="waydroid")
        self.assertEqual(self.marked(), [])
        self.ask("ModemManager.service", "restart", package="modemmanager")
        self.assertEqual(self.marked(), ["modemmanager"])
        self.assertTrue(os.path.exists(os.path.join(self.d, "reboot-required")))

    def test_nothing_without_systemd(self):
        self.assertEqual(self.ask("upower.service", "start", run=self.d + "/none"), 101)


class Install(Temp):
    def install(self, before=None, link=None):
        target = os.path.join(self.d, "policy-rc.d")
        if before is not None:
            with open(target, "w") as f:
                f.write(before)
        if link:
            os.symlink(link, target)
        subprocess.run(["sh", INSTALL, target], check=True, capture_output=True)
        return target

    def test_replaces_the_docker_file(self):
        target = self.install(DOCKER)
        self.assertEqual(read(target), read(POLICY))
        self.assertTrue(os.access(target, os.X_OK))

    def test_installs_where_there_is_none(self):
        self.assertEqual(read(self.install()), read(POLICY))

    def test_updates_its_own(self):
        old = "#!/bin/sh\n# openduo-policy-rc.d\nexit 0\n"
        self.assertEqual(read(self.install(old)), read(POLICY))

    def test_keeps_an_administrators(self):
        for text in ("#!/bin/sh\nexit 101\n", DOCKER + "# mine\n"):
            self.assertEqual(read(self.install(text)), text)

    def test_keeps_a_link(self):
        self.assertTrue(os.path.islink(self.install(link="/nonexistent")))


if __name__ == "__main__":
    unittest.main()
