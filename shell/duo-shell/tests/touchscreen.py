"""A finger for the widget tests: a viewer of the broadway display that runs
in the test's own process (a thread), acknowledges the frames as a browser
does and sends real touches, so GTK's own gestures decide what a touch is.

    screen = Screen()              # before the first window
    screen.down(window, x, y); spin(700); screen.up()

The protocol is broadway.js's (gtk4-broadwayd serves it).
"""

import base64
import os
import socket
import struct
import threading
import time

NEW, SHOW, HIDE, RAISE, LOWER, DESTROY, MOVE_RESIZE = 2, 3, 4, 5, 6, 7, 8
GRAB, UNGRAB, TRANSIENT, GONE, UPDATE, KEYBOARD = 0, 1, 9, 10, 11, 12
UPLOAD, RELEASE, NODES, ROUNDTRIP = 13, 14, 15, 16
ENTER, TOUCH, CONFIGURE, SCREEN_SIZE, ROUNDTRIP_DONE = 0, 5, 11, 12, 14


class Screen:
    def __init__(self, port=8085, size=(1200, 900)):
        self.sock = socket.create_connection(("127.0.0.1", port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (
                "GET /socket HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\n"
                "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nOrigin: http://127.0.0.1:%d\r\n"
                "Sec-WebSocket-Protocol: broadway\r\nSec-WebSocket-Version: 13\r\n\r\n"
                % (port, key, port)
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(1)
        assert b" 101 " in head, head
        self.lock = threading.Lock()
        self.serial = 0
        self.surfaces = {}  # id -> [x, y, w, h, visible]
        self.size = size
        self.touch = None
        self.frames = 0
        threading.Thread(target=self._read, daemon=True).start()

    # -- the wire -----------------------------------------------------------------------

    def _exactly(self, n):
        data = b""
        while len(data) < n:
            more = self.sock.recv(n - len(data))
            if not more:
                raise EOFError
            data += more
        return data

    def _message(self):
        whole = b""
        while True:
            first, second = self._exactly(2)
            n = second & 127
            if n == 126:
                n = struct.unpack(">H", self._exactly(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exactly(8))[0]
            whole += self._exactly(n)
            if first & 128:
                return whole

    def _read(self):
        started = False
        try:
            while True:
                data = self._message()
                if not started:
                    started = True
                    self._send(SCREEN_SIZE, *self.size, 1)
                self._commands(data)
        except (EOFError, OSError):
            pass

    def _send(self, kind, *args):
        body = struct.pack(">%di" % (3 + len(args)), kind, self.serial, 0, *map(int, args))
        mask = os.urandom(4)
        with self.lock:
            self.sock.sendall(
                bytes((0x82, 0x80 | len(body)))
                + mask
                + bytes(b ^ mask[i % 4] for i, b in enumerate(body))
            )

    def _commands(self, data):
        at = 0

        def take(form):
            nonlocal at
            values = struct.unpack_from("<" + form, data, at)
            at += struct.calcsize("<" + form)
            return values

        while at < len(data):
            op, self.serial = take("BI")
            if op == NEW:
                name, *rect = take("HhhHH")
                self.surfaces[name] = [*rect, False]
                self._send(CONFIGURE, name, *rect)
            elif op in (SHOW, HIDE):
                (name,) = take("H")
                self.surfaces[name][4] = op == SHOW
            elif op in (RAISE, LOWER, KEYBOARD):
                take("H")
            elif op == DESTROY:
                self.surfaces.pop(take("H")[0], None)
            elif op == TRANSIENT:
                take("HH")
            elif op == ROUNDTRIP:
                self._send(ROUNDTRIP_DONE, *take("HI"))
            elif op == MOVE_RESIZE:
                name, flags = take("HB")
                rect = self.surfaces[name]
                if flags & 1:
                    rect[0:2] = take("hh")
                if flags & 2:
                    rect[2:4] = take("HH")
                self._send(CONFIGURE, name, *rect[:4])
            elif op == UPLOAD:
                _texture, n = take("II")
                at += n
            elif op == RELEASE:
                take("I")
            elif op == NODES:
                _name, n = take("HI")
                at += 4 * n
                self.frames += 1
            elif op == GRAB:
                take("HB")
            elif op in (UNGRAB, GONE, UPDATE):
                pass
            else:
                raise ValueError("broadway op %d" % op)

    # -- the finger ---------------------------------------------------------------------

    def surface(self, window):
        """The id of a window's surface: the shown one of its size, the
        newest when there are several."""
        want = [window.get_width(), window.get_height()]
        found = [
            k
            for k, (_x, _y, w, h, shown) in list(self.surfaces.items())
            if shown and 0 <= w - want[0] <= 2 and 0 <= h - want[1] <= 2  # its border
        ]
        assert found, "no surface of %s in %s" % (want, self.surfaces)
        return max(found)

    def _touch(self, stage, x, y):
        name = self.touch
        left, top = self.surfaces.get(name, (0, 0))[:2]
        self._send(TOUCH, stage, name, 1, 1, left + x, top + y, x, y, 0)

    def down(self, window, x, y):
        self.touch, self.at = self.surface(window), (x, y)
        left, top = self.surfaces[self.touch][:2]
        self._send(ENTER, self.touch, self.touch, left + x, top + y, x, y, 0, 0)
        self._touch(0, x, y)

    def move(self, dx, dy, steps=6, ms=60, spin=None):
        """The finger goes on by (dx, dy), in steps."""
        x, y = self.at
        for i in range(1, steps + 1):
            self._touch(1, x + dx * i / steps, y + dy * i / steps)
            (spin or (lambda t: time.sleep(t / 1000.0)))(ms / steps)
        self.at = (x + dx, y + dy)

    def up(self):
        self._touch(2, *self.at)


def middle(widget):
    """The middle of a widget, in its window."""
    ok, r = widget.compute_bounds(widget.get_root())
    assert ok, "not laid out"
    return r.get_x() + r.get_width() / 2, r.get_y() + r.get_height() / 2
