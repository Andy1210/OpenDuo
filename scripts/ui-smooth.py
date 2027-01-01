#!/usr/bin/python3 -I
"""How smooth the desktop is, measured from outside: nothing installed is changed.

Runs on the phone as root, from scripts/duo2-ui-smooth (which copies it there
with compositor/duo-wc/tools/touch.py): about 90 seconds, unattended, the
screen on, unlocked, and a panel with no window on it.

    ui-smooth.py [--panel DSI-1|DSI-2] [--json FILE]

What it does: opens, scrolls and closes the quick menu (with eight silent
notifications of its own in it, taken back afterwards), swipes the home
screen, opens, scrolls and closes the app grid, starts Settings twice (cold:
not running; again: its files read a moment ago), brings it forward, opens
pages, scrolls some. Never a tap: a drag cannot press a button, and it
switches nothing. At the end the menu is closed, the Settings it started is
ended, the idle timeout and the screen are as they were. It stops at 40 C.

What it reads, every 3 ms:
- duo-wc's count of pictures presented on the panel (get_outputs). A frame's
  time is therefore known to about 3 ms, a refresh is 11 (90 Hz): a frame is
  LATE when more than 1.5 refreshes passed since the one before it, while a
  finger or an animation should keep the picture moving.
- where the main thread of duo-shell and of Settings waits
  (/proc/PID/syscall). A GTK program with nothing to do waits in ppoll at one
  place of its stack; anything else is work or a blocking call. A STALL is a
  stretch of that of 16 ms or more: no input is taken, no frame drawn.
- in a stall, the Python functions the thread is in, read from its memory
  with the offsets Python 3.13 publishes for this (_Py_DebugOffsets). Without
  them (another Python) the system call alone is told.
- each process's CPU time (schedstat) around the action.

The reading costs duo-wc a little; the "nothing" row is that cost alone.
"""

import argparse
import collections
import json
import os
import pwd
import signal
import socket
import struct
import subprocess
import sys
import time

ADMIN_SOCKET = "/run/duo-wc/admin.sock"
SESSION_ENV = "/run/duo-wc/session.env"
BATTERY_TEMP = "/sys/class/power_supply/qcom-battmgr-bat/temp"
SETTINGS = "/usr/local/bin/duo-settings"
MAX_TEMP_C = 40.0
DEADLINE_S = 150
TICK_S = 0.003
LATE = 1.5  # refresh periods
STALL_MS = 16.0
PANELS = {"DSI-1": "left", "DSI-2": "right"}
NOTIFICATIONS = 8
NICE = 5  # this program runs that much ahead, to sample in time

# Drags start 23 px from the panel's edge: past duo-wc's edge strip (20 px),
# beside every slider and switch of a page (its rows' padding).
SIDE_X = 0.043

# Pages that only show something: no search, no scan, no question.
PAGES = ("display", "sound", "battery", "notifications", "wallpaper", "datetime", "region", "about")
SCROLLED = ("battery", "region")

SYSCALLS = {
    "aarch64": {
        22: "epoll_pwait",
        29: "ioctl",
        56: "openat",
        63: "read",
        64: "write",
        73: "ppoll",
        95: "waitid",
        98: "futex",
        206: "sendto",
        207: "recvfrom",
        211: "sendmsg",
        212: "recvmsg",
        260: "wait4",
    },
    "x86_64": {
        0: "read",
        1: "write",
        7: "poll",
        16: "ioctl",
        61: "wait4",
        202: "futex",
        271: "ppoll",
    },
}


# -- what the samples say (pure: tests/test_ui_smooth.py) --------------------------------


def frame_times(samples, period):
    """[(time, count)] -> the times of the frames. Two between samples: the
    earlier one is put a refresh before the later."""
    out = []
    for (_t0, c0), (t1, c1) in zip(samples, samples[1:]):
        new = c1 - c0
        out.extend(t1 - (new - 1 - k) * period for k in range(new))
    return out


def judge(frames, start, moving_until, period):
    """What a person saw: `start` is the finger or the command,
    `moving_until` the end of the movement (None: a start, where nothing says
    how long the picture should move: no late frames then). A gap counts while
    the movement lasts, or when it began before its end and closed soon after."""
    shown = [t for t in frames if t >= start]
    out = {"first_ms": None, "frames": len(shown), "late": None, "gap_ms": None}
    if not shown:
        return out
    out["first_ms"] = (shown[0] - start) * 1000
    if moving_until is None:
        return out
    gaps = [
        b - a for a, b in zip(shown, shown[1:]) if a < moving_until and b <= moving_until + 0.25
    ]
    out["late"] = sum(1 for g in gaps if g > LATE * period)
    out["gap_ms"] = max(gaps, default=0) * 1000
    return out


def idle_place(calls, poll):
    """The stack pointer of the main loop's own wait: where most polls were."""
    places = collections.Counter(sp for nr, sp in calls if nr in poll)
    return places.most_common(1)[0][0] if places else None


def stalls(samples, poll, least_ms=STALL_MS):
    """[(time, call number or None when running, stack pointer, where)] ->
    [(start, ms, where)], the busy stretches of `least_ms` or more. A
    stretch is measured between its first and last busy sample: never more
    than it was."""
    home = idle_place([(nr, sp) for _t, nr, sp, _w in samples], poll)
    out = []
    run = []
    for s in [*samples, None]:
        if s is not None and not (s[1] in poll and s[2] == home):
            run.append(s)
            continue
        if run:
            ms = (run[-1][0] - run[0][0]) * 1000
            if ms >= least_ms:
                places = collections.Counter(w for _t, _n, _sp, w in run if w)
                where = "; ".join(
                    "%s (%d %%)" % (w, 100 * n / places.total()) for w, n in places.most_common(3)
                )
                out.append((run[0][0], ms, where))
        run = []
    return out


def first_work(samples, poll, after, least_ms=4.0):
    """When the main loop first did something after `after`."""
    for start, _ms, _where in stalls(samples, poll, least_ms):
        if start >= after:
            return start
    return None


def cpu_ms(before, after):
    """{pid: (name, ns)} twice -> [(name, ms)], the most first; a process
    that came meanwhile counts whole."""
    total = collections.Counter()
    for pid, (name, ns) in after.items():
        total[name] += ns - before.get(pid, (name, 0))[1]
    return [(n, ns / 1e6) for n, ns in total.most_common() if ns >= 1e6]


def refusal(state, outputs, temp):
    """Why it does not start, or None."""
    if temp is not None and temp >= MAX_TEMP_C:
        return "the battery is at %.1f C (the limit is %.0f)" % (temp, MAX_TEMP_C)
    if state.get("locked"):
        return "the phone is locked: unlock it first"
    if (state.get("laptop") or {}).get("on"):
        return "laptop mode is on"
    if state.get("ring") not in (None, "off", "none"):
        return "a call rings"
    if state.get("overview"):
        return "the overview is open"
    if not any(o["name"] in PANELS for o in outputs):
        return "duo-wc has no panel"
    return None


def pick_panel(state, outputs, wanted=None):
    """(panel, why not): an upright, lit panel, one without a window first."""
    free, taken, why = [], [], "no panel is lit"
    for o in outputs:
        name = o["name"]
        if name not in PANELS or (wanted and name != wanted) or not o.get("crtc_active"):
            continue
        if str(o.get("rotation")) != "0":
            why = "%s is turned: put the phone upright, or lock the rotation" % name
            continue
        x0, x1 = o["x"], o["x"] + o["w"]
        y0, y1 = o["y"], o["y"] + o["h"]
        covered = any(
            not w.get("minimized")
            and None not in (w.get("x"), w.get("y"), w.get("w"), w.get("h"))
            and w["x"] < x1
            and w["x"] + w["w"] > x0
            and w["y"] < y1
            and w["y"] + w["h"] > y0
            for w in state.get("windows", [])
        )
        (taken if covered else free).append(name)
    if free:
        return free[0], None
    if taken:
        return None, "%s has a window on it: go home there first" % ", ".join(taken)
    return None, why


def label(stack):
    """The innermost of a stack's functions that is the program's own."""
    own = [
        (f, n)
        for f, n in stack
        if "/python3" not in f and "/dist-packages/" not in f and f[:1] != "<"
    ]
    names = ["%s:%s" % (os.path.basename(f), n) for f, n in own[:2]]
    return " < ".join(names)


# -- a Python program's stack, from outside ----------------------------------------------

# _Py_DebugOffsets of Python 3.13 (Include/internal/pycore_runtime.h), as
# indices of its 64-bit numbers after the 8 letters of the cookie.
INTERPRETERS_HEAD, THREADS_HEAD = 4, 8
THREAD_NEXT, CURRENT_FRAME, NATIVE_ID = 20, 22, 24
FRAME_PREVIOUS, FRAME_CODE = 28, 29
CODE_FILE, CODE_NAME = 34, 35
STR_STATE, STR_LENGTH, STR_DATA = 67, 68, 69


class PyStack:
    """The main thread's Python functions, innermost first. None of it is
    written to, nothing is stopped: a torn reading gives an empty stack."""

    def __init__(self, pid):
        self.pid = pid
        self.names = {}
        self.mem = os.open("/proc/%d/mem" % pid, os.O_RDONLY)
        base = self._runtime()
        if self._read(base, 8) != b"xdebugpy":
            raise ValueError("no debug offsets")
        self.o = struct.unpack("<90Q", self._read(base + 8, 720))
        if self.o[0] >> 16 != 0x030D:
            raise ValueError("not Python 3.13")
        self.runtime = base

    def close(self):
        os.close(self.mem)

    def _runtime(self):
        """The address of the program's (or libpython's) .PyRuntime section."""
        with open("/proc/%d/maps" % self.pid) as f:
            maps = [line.split() for line in f]
        for m in maps:
            if len(m) < 6 or int(m[2], 16) != 0 or "python3" not in os.path.basename(m[5]):
                continue
            with open(m[5], "rb") as f:
                at = section(f.read(), b".PyRuntime")
            if at is not None:
                return int(m[0].split("-")[0], 16) + at
        raise ValueError("no Python runtime")

    def _read(self, at, size):
        data = os.pread(self.mem, size, at)
        if len(data) != size:
            raise OSError("short read")
        return data

    def _ptr(self, at):
        return struct.unpack("<Q", self._read(at, 8))[0]

    def _str(self, at):
        o = self.o
        length = min(self._ptr(at + o[STR_LENGTH]), 300)
        return self._read(at + o[STR_DATA], length).decode("ascii", "replace")

    def _thread(self):
        o = self.o
        interpreter = self._ptr(self.runtime + o[INTERPRETERS_HEAD])
        thread = self._ptr(interpreter + o[THREADS_HEAD])
        for _ in range(200):
            if not thread:
                break
            if self._ptr(thread + o[NATIVE_ID]) == self.pid:
                return thread
            thread = self._ptr(thread + o[THREAD_NEXT])
        raise ValueError("no main thread")

    def read(self):
        out = []
        o = self.o
        try:
            frame = self._ptr(self._thread() + o[CURRENT_FRAME])
            for _ in range(60):  # a torn reading may go in circles
                if not frame:
                    break
                code = self._ptr(frame + o[FRAME_CODE])
                if code not in self.names:
                    try:
                        named = (self._str(self._ptr(code + o[CODE_FILE])),)
                        named += (self._str(self._ptr(code + o[CODE_NAME])),)
                    except (OSError, OverflowError):
                        named = None  # the frame of the C code between
                    self.names[code] = named
                if self.names[code] and self.names[code][1]:  # C's own has no name
                    out.append(self.names[code])
                frame = self._ptr(frame + o[FRAME_PREVIOUS])
        except (OSError, ValueError, OverflowError, struct.error):
            return []
        return out


def section(elf, name):
    """A section's address relative to where the file's start is mapped."""
    if elf[:5] != b"\x7fELF\x02":
        return None
    phoff, shoff = struct.unpack_from("<QQ", elf, 32)
    phsize, phnum, shsize, shnum, strings = struct.unpack_from("<5H", elf, 54)
    first = None
    for i in range(phnum):
        kind, _flags, offset, vaddr = struct.unpack_from("<IIQQ", elf, phoff + i * phsize)
        if kind == 1 and first is None:
            first = vaddr - offset
    names = struct.unpack_from("<Q", elf, shoff + strings * shsize + 24)[0]
    for i in range(shnum):
        at, _kind, _flags, addr = struct.unpack_from("<IIQQ", elf, shoff + i * shsize)
        if elf[names + at : names + at + len(name) + 1] == name + b"\0":
            return addr - (first or 0)
    return None


# -- the phone ---------------------------------------------------------------------------


class DuoWc:
    def __init__(self, path=ADMIN_SOCKET):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(5)
        self.sock.connect(path)
        self.buf = b""
        self.n = 0

    def ask(self, request, **args):
        self.n += 1
        line = json.dumps({"id": self.n, "request": request, **args}) + "\n"
        self.sock.sendall(line.encode())
        while b"\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("duo-wc closed the connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        reply = json.loads(line)
        if "ok" not in reply:
            raise RuntimeError("%s: %s" % (request, reply.get("error")))
        return reply["ok"]

    def outputs(self):
        return self.ask("get_outputs")["outputs"]


def battery_temp():
    try:
        with open(BATTERY_TEMP) as f:
            return int(f.read()) / 10
    except (OSError, ValueError):
        return None


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def processes():
    """{pid: (name, ns on a CPU)}, every program of the desktop and the rest."""
    out = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        cmd = read("/proc/%s/cmdline" % pid).split("\0")
        if not cmd[0]:
            continue  # a kernel thread
        name = os.path.basename(cmd[0])
        if name.startswith("python3") or name in ("sh", "sudo"):
            script = next((c for c in cmd[1:] if not c.startswith("-")), "")
            name = os.path.basename(script) or name
        ns = 0
        try:
            for tid in os.listdir("/proc/%s/task" % pid):
                ns += int((read("/proc/%s/task/%s/schedstat" % (pid, tid)) or "0").split()[0])
        except (OSError, ValueError, IndexError):
            continue
        out[pid] = (name if int(pid) != os.getpid() else "(this measurement)", ns)
    return out


class Watch:
    """One program's main thread."""

    def __init__(self, name, pid):
        self.name, self.pid = name, pid
        self.samples = []
        self.poll = {n for n, s in SYSCALLS.get(os.uname().machine, {}).items() if "poll" in s}
        self.names = SYSCALLS.get(os.uname().machine, {})
        self.places = collections.Counter()
        self.busy_since = None
        self.stack = None
        self.looked = 0.0
        self.alive = True

    def look(self, now):
        text = read("/proc/%d/syscall" % self.pid).split()
        if not text:
            self.alive = os.path.exists("/proc/%d" % self.pid)
            return
        nr = sp = None
        if text[0] != "running":
            nr = int(text[0])
            sp = int(text[-2], 16)
        if nr in self.poll:
            self.places[sp] += 1
            # The loop's own wait, once it was seen often enough to be known.
            if self.places[sp] >= 20 and sp == self.places.most_common(1)[0][0]:
                self.busy_since = None
                self.samples.append((now, nr, sp, ""))
                return
        if self.busy_since is None:
            self.busy_since = now
        where = ""
        if now - self.busy_since > 0.008 and now - self.looked > 0.005:
            self.looked = now
            call = "" if nr is None or nr < 0 else self.names.get(nr, "call %d" % nr)
            where = ", ".join(x for x in (self._functions(), call and "in " + call) if x)
        self.samples.append((now, nr, sp, where))

    def find_stack(self):
        try:
            self.stack = PyStack(self.pid)
        except (OSError, ValueError, struct.error):
            # A program just started is not Python yet; later it is no use.
            if self.samples and time.monotonic() - self.samples[0][0] > 3:
                self.stack = False

    def _functions(self):
        if self.stack is None:
            self.find_stack()
        return label(self.stack.read()) if self.stack else ""

    def fresh(self):
        self.samples = []


class Bench:
    def __init__(self, args):
        import touch  # beside this file on the phone

        self.touch = touch
        self.began = time.monotonic()
        self.wc = DuoWc()
        self.state = self.wc.ask("get_state")
        self.rows = []
        self.notes = []
        self.undo = []  # called last first
        self.shell = None
        self.args = args
        self.gui = pwd.getpwuid(os.stat(SESSION_ENV).st_uid)
        self.notified = []

    # -- preparing and putting back

    def prepare(self):
        outputs = self.wc.outputs()
        why = refusal(self.state, outputs, battery_temp())
        if why:
            raise SystemExit("ui-smooth: " + why)
        idle = self.state.get("idle_timeout") or 0
        if 0 < idle < DEADLINE_S + 60:
            # never 0: were this killed outright the screen would stay on
            self.undo.append(lambda: self.wc.ask("set_idle_timeout", seconds=idle))
            self.wc.ask("set_idle_timeout", seconds=DEADLINE_S + 60)
        if self.state.get("blanked"):
            self.undo.append(lambda: self.wc.ask("set_power", output="all", power="off"))
            self.wc.ask("set_power", output="all", power="on")
            time.sleep(2.5)
            self.state = self.wc.ask("get_state")
            outputs = self.wc.outputs()
            why = refusal(self.state, outputs, battery_temp())
            if why:
                raise SystemExit("ui-smooth: " + why)
        self.panel, why = pick_panel(self.state, outputs, self.args.panel)
        if self.panel is None:
            raise SystemExit("ui-smooth: " + why)
        out = next(o for o in outputs if o["name"] == self.panel)
        self.period = 1000.0 / out["mode"]["refresh"]
        self.hz = out["mode"]["refresh"] / 1000.0
        shells = [int(p) for p, (name, _ns) in processes().items() if name == "duo-shell"]
        if not shells:
            raise SystemExit("ui-smooth: duo-shell does not run")
        self.shell = Watch("duo-shell", shells[0])
        self.shell.find_stack()
        clone = self.touch.clone_device(PANELS[self.panel])
        proc, self.node, self.max_x, self.max_y, desc = clone

        def drop():
            proc.terminate()
            proc.wait()
            os.unlink(desc)

        self.undo.append(drop)
        time.sleep(1.2)  # udev and libinput take the clone

    def put_back(self):
        """Every undo, whatever one of them does."""
        for fn in reversed(self.undo):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                print("ui-smooth: putting back: %r" % e, file=sys.stderr)
        self.undo = []

    def check(self):
        temp = battery_temp()
        if temp is not None and temp >= MAX_TEMP_C:
            raise Stop("stopped: the battery is at %.1f C" % temp)
        if time.monotonic() - self.began > DEADLINE_S:
            raise Stop("stopped: %d s are over" % DEADLINE_S)

    # -- one action

    def count(self):
        for o in self.wc.outputs():
            if o["name"] == self.panel:
                return o["frames_presented"]
        raise Stop("stopped: %s is gone" % self.panel)

    def rest(self, most=2.5):
        """Until the picture stood still for 0.3 s."""
        end = time.monotonic() + most
        last, since = self.count(), time.monotonic()
        while time.monotonic() < end:
            time.sleep(0.02)
            now = self.count()
            if now != last:
                last, since = now, time.monotonic()
            elif time.monotonic() - since > 0.3:
                return True
        return False

    def measure(self, name, act, seconds, watch=(), moving=None, start=None):
        """`act()` begins the action and returns (its start, its end): the
        finger down and up. `moving`: seconds the picture moves after the
        finger is up, or ("first", s) after the first picture. `start`
        "work": counted from the first watched program's first work."""
        self.check()
        still = self.rest()
        for w in watch:
            w.fresh()
        before = processes()
        frames = [(time.monotonic(), self.count())]
        began, ended = act()
        watch = [w for w in watch if w is not None]
        unsure = 0
        while time.monotonic() < began + seconds:
            now = time.monotonic()
            frames.append((now, self.count()))
            if now - frames[-2][0] > self.period * 1.2:
                unsure += 1
            for w in watch:
                w.look(time.monotonic())
            pause = now + TICK_S - time.monotonic()
            if pause > 0:
                time.sleep(pause)
        after = processes()
        if start == "work":
            began = first_work(watch[0].samples, watch[0].poll, began) or began
        times = frame_times(frames, self.period)
        until = None
        if isinstance(moving, tuple):
            first = next((t for t in times if t >= began), None)
            until = first + moving[1] if first is not None else None
        elif moving is not None:
            until = ended + moving
        row = {"action": name, **judge(times, began, until, self.period)}
        row["stalls"] = [
            {"program": w.name, "at_ms": (t - began) * 1000, "ms": ms, "where": where}
            for w in watch
            for t, ms, where in stalls(w.samples, w.poll)
        ]
        row["cpu_ms"] = cpu_ms(before, after)
        row["still_before"] = still
        row["unsure"] = unsure
        row["seconds"] = seconds
        self.rows.append(row)
        print(line(row), flush=True)

    # -- what a finger and a command do

    def drag(self, x0, y0, x1, y1, ms, rest_ms=0):
        """A finger's drag, a point every 4 ms (more often than any refresh:
        a frame without a new point would look late). `rest_ms`: still at the
        end, so no fling follows."""

        def act():
            rec = self.touch.Recording(self.max_x, self.max_y)
            steps = max(8, int(ms / 4))
            rec.down(x0, y0, 4)
            for i in range(1, steps + 1):
                k = i / steps
                rec.move(x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, 4)
            rec.t += rest_ms / 1000.0
            up = rec.t
            rec.up(20)
            r, w = os.pipe()
            pid = os.fork()
            if pid == 0:  # the finger, beside the measuring
                try:
                    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # a finger lifts first
                    os.write(w, struct.pack("d", time.monotonic()))
                    self.touch.play(self.node, rec.lines)
                finally:
                    os._exit(0)
            os.close(w)
            self.finger = pid
            down = struct.unpack("d", os.read(r, 8))[0]
            os.close(r)
            return down, down + up

        return act

    def finger_up(self):
        if getattr(self, "finger", None):
            os.waitpid(self.finger, 0)
            self.finger = None

    def as_user(self, argv, session=False):
        """The command line that runs argv as the GUI user."""
        env = [
            "HOME=" + self.gui.pw_dir,
            "USER=" + self.gui.pw_name,
            "LOGNAME=" + self.gui.pw_name,
            "PATH=/usr/local/bin:/usr/bin:/bin",
            "XDG_RUNTIME_DIR=/run/user/%d" % self.gui.pw_uid,
            "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%d/bus" % self.gui.pw_uid,
        ]
        ids = [
            "setpriv",
            "--reuid=%d" % self.gui.pw_uid,
            "--regid=%d" % self.gui.pw_gid,
            "--init-groups",
        ]
        if session:
            argv = ["sh", "-c", '. %s; exec "$@"' % SESSION_ENV, "sh", *argv]
        return ["env", "-i", *env, *ids, *argv]

    def spawn(self, argv, session=False):
        return subprocess.Popen(
            self.as_user(argv, session),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd="/",
            start_new_session=True,
            preexec_fn=lambda: os.nice(NICE),  # this program's own, given back
        )

    def command(self, make):
        def act():
            t = time.monotonic()
            make()
            return t, t

        return act

    # -- the tour

    def notify(self):
        """Eight notifications of our own: no sound, no vibration, low
        urgency; closed by their numbers at the end."""
        bus = ["busctl", "--user", "call", "org.freedesktop.Notifications"]
        bus += ["/org/freedesktop/Notifications", "org.freedesktop.Notifications"]
        self.undo.append(lambda: self.take_back(bus))
        for i in range(NOTIFICATIONS):
            # fmt: off
            said = subprocess.run(
                self.as_user([*bus, "Notify", "susssasa{sv}i", "UI measurement", "0", "",
                              "Test message %d" % (i + 1),
                              "Only for a measurement; it goes by itself in a moment.",
                              "0", "2", "suppress-sound", "b", "true", "urgency", "y", "0",
                              "1500"]),
                capture_output=True, text=True, timeout=5, check=False,
            ).stdout.split()
            # fmt: on
            if len(said) == 2 and said[1].isdigit():
                self.notified.append(said[1])
        time.sleep(2.5)  # the last banner goes

    def take_back(self, bus):
        for nid in self.notified:
            subprocess.run(
                self.as_user([*bus, "CloseNotification", "u", nid]),
                capture_output=True,
                timeout=5,
                check=False,
            )
        self.notified = []

    def close_quick(self):
        subprocess.run(
            # fmt: off
            [
                "busctl",
                "--system",
                "call",
                "org.duo2os.Shell",
                "/org/duo2os/Shell",
                "org.duo2os.Shell",
                "CloseQuickMenu",
            ],
            # fmt: on
            capture_output=True,
            timeout=5,
            check=False,
        )

    def tour_quick(self):
        shell = [self.shell]
        opened = self.drag(0.5, 0.003, 0.5, 0.3, 160)
        self.undo.append(self.close_quick)
        for name in ("quick menu: open (first time)", "quick menu: open again"):
            self.measure(name, opened, 1.2, shell, ("first", 0.28))
            self.finger_up()
            if name.endswith("again"):
                for what, y0, y1 in (("down", 0.85, 0.35), ("up", 0.35, 0.85)):
                    self.measure(
                        "quick menu: scroll " + what,
                        self.drag(SIDE_X, y0, SIDE_X, y1, 400, 60),
                        0.9,
                        shell,
                        0.0,
                    )
                    self.finger_up()
            self.measure(
                "quick menu: close",
                self.command(self.close_quick),
                0.8,
                shell,
                ("first", 0.15),
                "work",
            )

    def tour_home(self):
        shell = [self.shell]
        for what, x0, x1 in (("next", 0.8, 0.2), ("back", 0.2, 0.8)):
            self.measure(
                "home: swipe to the %s page" % what,
                self.drag(x0, 0.6, x1, 0.6, 200),
                1.0,
                shell,
                0.1,
            )
            self.finger_up()
        away = self.drag(0.003, 0.5, 0.35, 0.5, 160)
        for name in ("app grid: open (first time)", "app grid: open again"):
            self.undo.append(lambda: (away(), self.finger_up()))
            self.measure(name, self.drag(0.5, 0.998, 0.5, 0.45, 220), 1.4, shell, ("first", 0.2))
            self.finger_up()
            if name.endswith("again"):
                for what, y0, y1 in (("down", 0.8, 0.3), ("up", 0.3, 0.8)):
                    self.measure(
                        "app grid: scroll " + what,
                        self.drag(0.5, y0, 0.5, y1, 400, 60),
                        0.9,
                        shell,
                        0.0,
                    )
                    self.finger_up()
            self.measure("app grid: close", away, 0.9, shell, ("first", 0.14))
            self.finger_up()
            self.undo.pop()

    def tour_settings(self):
        running = [p for p, (name, _ns) in processes().items() if name == "duo-settings"]
        if running or not os.path.exists(SETTINGS):
            self.notes.append("Settings runs already (or is not installed): left alone")
            return
        for name in ("Settings: start (cold)", "Settings: start again"):
            watch = Watch("duo-settings", 0)

            def start(w=watch):
                w.proc = self.spawn([SETTINGS], session=True)
                w.pid = w.proc.pid  # env, setpriv and sh become it

            self.wc.ask("expect_window", output=self.panel, timeout_ms=15000)
            self.undo.append(lambda w=watch: self.end(w))
            self.measure(name, self.command(start), 5.0, [watch])
            if name.endswith("cold)"):
                self.end(watch)
                self.undo.pop()
                time.sleep(1.0)
        for page in PAGES:
            self.measure(
                "Settings: page " + page,
                self.command(lambda p=page: self.turn_to(p)),
                2.2,
                [watch],
                ("first", 0.2),
                "work",
            )
            self.client.wait(timeout=10)
            if page in SCROLLED:
                for what, y0, y1 in (("down", 0.85, 0.3), ("up", 0.3, 0.85)):
                    self.measure(
                        "Settings: scroll %s %s" % (page, what),
                        self.drag(SIDE_X, y0, SIDE_X, y1, 400, 60),
                        0.8,
                        [watch],
                        0.0,
                    )
                    self.finger_up()
        self.renderer(watch.pid, "duo-settings")
        self.end(watch)
        self.undo.pop()

    def turn_to(self, page):
        self.client = self.spawn([SETTINGS, page], session=True)

    def end(self, watch):
        proc = getattr(watch, "proc", None)
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def renderer(self, pid, name):
        """Which of GTK's renderers a program can be drawing with."""
        maps = read("/proc/%d/maps" % pid)
        has = [
            w for w in ("libvulkan_freedreno", "libGLESv2", "libEGL", "swrast", "lvp") if w in maps
        ]
        env = read("/proc/%d/environ" % pid).split("\0")
        env = [v for v in env if v.startswith("GSK_")]
        self.notes.append("%s has loaded: %s %s" % (name, ", ".join(has) or "none", " ".join(env)))

    def tour(self):
        self.measure("nothing (the measuring alone)", self.command(lambda: None), 1.5, [self.shell])
        self.renderer(self.shell.pid, "duo-shell")
        self.notify()
        self.tour_quick()
        self.tour_home()
        self.tour_settings()


class Stop(Exception):
    pass


def num(v):
    return "-" if v is None else "%.0f" % v


def line(row):
    worst = sorted(row["stalls"], key=lambda s: -s["ms"])
    text = "%-34s %6s %6d %5s %6s  %2d %6s" % (
        row["action"],
        num(row["first_ms"]),
        row["frames"],
        num(row["late"]),
        num(row["gap_ms"]),
        len(worst),
        num(sum(s["ms"] for s in worst)),
    )
    text += "  " + ", ".join("%s %.0f" % (n, ms) for n, ms in row["cpu_ms"][:4])
    marks = [] if row["still_before"] else ["the picture was not still before"]
    if row["unsure"]:
        marks.append("%d samples came late: gaps less certain" % row["unsure"])
    if marks:
        text += "  (%s)" % "; ".join(marks)
    for s in worst[:3]:
        text += "\n%38s %s %.0f ms at %.0f ms: %s" % (
            "",
            s["program"],
            s["ms"],
            s["at_ms"],
            s["where"],
        )
    return text


LEGEND = """first: ms from the finger (or the command; from the program's first work where the
command is another program's) to the first new picture; late: frames more than 1.5
refreshes after the one before while the picture should move, gap: the longest wait
then, ms; stalls: how often and how many ms in all a main loop did not run
(16 ms or more each), the three worst below with what the thread was in"""

HEAD = "%-34s %6s %6s %5s %6s  %9s  %s" % (
    "action",
    "first",
    "frames",
    "late",
    "gap",
    "stalls",
    "CPU ms (the first four)",
)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--panel", choices=sorted(PANELS))
    ap.add_argument("--json", help="write everything here too")
    args = ap.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("ui-smooth: run it as root")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    def ended(_sig, _frame):
        raise Stop("stopped by a signal")

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, ended)
    bench = Bench(args)
    stopped = None
    try:
        bench.prepare()
        print("%s, %.1f Hz, battery %s C" % (bench.panel, bench.hz, battery_temp()))
        print(LEGEND)
        print(HEAD, flush=True)
        os.nice(-NICE)
        bench.tour()
    except Stop as e:
        stopped = str(e)
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        bench.finger_up()
        bench.put_back()
    for note in bench.notes + ([stopped] if stopped else []):
        print(note)
    print("battery %s C, %.0f s" % (battery_temp(), time.monotonic() - bench.began))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(
                {"hz": bench.hz, "rows": bench.rows, "notes": bench.notes, "stopped": stopped}, f
            )
        os.chmod(args.json, 0o644)
    return 3 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
