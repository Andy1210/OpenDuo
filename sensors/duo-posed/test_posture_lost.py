"""duo-posed tells duo-wc when its sensors are gone: python3 -m unittest discover -p 'test_*.py'"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("duo_posed", os.path.join(HERE, "duo-posed"))
spec = importlib.util.spec_from_loader("duo_posed", loader)
posed = importlib.util.module_from_spec(spec)
loader.exec_module(posed)


class PostureLost(unittest.TestCase):
    def ask(self, dry_run):
        """The requests a stand-in duo-wc got while duo-posed's sensors failed."""
        got = []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "admin.sock")
            server = socket.socket(socket.AF_UNIX)
            server.bind(path)
            server.listen()
            server.settimeout(1)

            def serve():
                try:
                    c, _ = server.accept()
                except OSError:
                    return
                with c:
                    got.append(json.loads(c.recv(4096))["request"])
                    c.sendall(b'{"id":1,"ok":{}}\n')

            t = threading.Thread(target=serve)
            t.start()

            class Broken:
                def __init__(self, *_a):
                    raise posed.ssc.SscError("the SLPI went away")

            conf = os.path.join(d, "conf")
            with open(conf, "w") as f:
                f.write("socket = %s\n" % path)
            argv = ["duo-posed", "--config", conf] + (["--dry-run"] if dry_run else [])
            with (
                mock.patch.object(posed, "Posed", Broken),
                mock.patch.object(posed.time, "sleep", side_effect=KeyboardInterrupt),
                mock.patch.object(posed, "log"),
                mock.patch.object(posed.sys, "argv", argv),
                mock.patch.object(posed.signal, "signal"),
            ):
                self.assertRaises(KeyboardInterrupt, posed.main)
            if dry_run:
                server.shutdown(socket.SHUT_RDWR)
            t.join()
            server.close()
        return got

    def test_told_when_the_sensors_fail(self):
        self.assertEqual(self.ask(False), ["posture_lost"])

    def test_not_in_a_dry_run(self):
        self.assertEqual(self.ask(True), [])

    def test_no_duo_wc_is_no_error(self):
        posed.posture_lost("/nonexistent/admin.sock", False)


if __name__ == "__main__":
    unittest.main()
