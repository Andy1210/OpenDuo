"""Screenshots and screen recordings, from the quick menu's tiles, the
screenshot keys (the power key and volume down) and the pen's button.

- `Screenshots.take(output)`: duo-wc's `screenshot` on the session's trusted
  connection, a PNG in ~/Pictures/Screenshots; where a window spans both
  panels, both of them side by side in one picture. A notification with the
  picture opens or deletes it.
- `Recording`: duo-screencast's recorder (docs/SCREENCAST.md), which asks on
  the panel what to record; an MP4 in ~/Videos/Screen recordings. While it
  runs the status bar shows the time, and a tap on that, the tile or the
  screen going off ends it.

The rules are in shotsmodel.py. Names of files are logged, nothing else.
"""

import os
import threading

from gi.repository import GdkPixbuf, Gio, GLib

from . import shotsmodel as model
from . import wc
from .i18n import _

RECORDER = "/usr/local/lib/duo-screencast/record"
ICON = "applets-screenshooter-symbolic"
RECORD_ICON = "media-record-symbolic"
CLEAR_MS = 120  # until what the shell took away is off the panel


def log(*args):
    print("duo-shell: shots:", *args, flush=True)


def saved(shell, path, title, icon, hints=None):
    """The notification of a new file: a tap opens it, a button deletes it
    (to the wastebasket)."""
    file = Gio.File.new_for_path(path)

    def acted(key):
        try:
            if key == "delete":
                file.trash(None)
            else:
                Gio.AppInfo.launch_default_for_uri(file.get_uri(), None)
        except GLib.Error as e:
            log("%s: %s" % (key, e.message))
            if key == "delete":
                shell.notifications.post(_("Not deleted"), e.message, icon=icon)

    shell.notifications.post(
        title,
        model.place(path),
        actions=("default", _("Open"), "delete", _("Delete")),
        on_action=acted,
        icon=icon,
        hints=hints,
    )


class Screenshots:
    def __init__(self, shell):
        self.shell = shell
        self.busy = False

    def take(self, output, after_ms=0):
        """`after_ms`: what covers the panel goes first."""
        if self.busy:
            return
        self.busy = True
        for banner in self.shell.notifications.banners.values():
            if banner.get_visible():
                banner.hide_banner()
                after_ms = max(after_ms, CLEAR_MS)
        if after_ms:
            GLib.timeout_add(after_ms, lambda: self._take(output) and False)
        else:
            self._take(output)

    def _take(self, output):
        state = self.shell.wc_state or {}
        if state.get("locked") or not self.shell.lit:
            self.busy = False
            return
        directory = model.screenshot_dir()
        socks = []
        outputs, beside = model.outputs(state, output, self.shell.panel_layout)
        try:
            os.makedirs(directory, exist_ok=True)
            # The trusted connections are made here, on the main thread (the
            # session's trust factory is one socket), one for each panel's
            # picture (a request closes its own); the wait is the thread's.
            for _name in outputs:
                socks.append(wc.connect(20.0))
        except OSError as e:
            for sock in socks:
                sock.close()
            self._done(None, str(e))
            return
        path = model.screenshot_path(directory)
        haptics = getattr(self.shell, "haptics", None)
        if haptics is not None:
            haptics.tick()

        def work():
            # duo-wc reads the panel back on its loop and writes the PNG in a
            # thread of its own; the answer comes when the file is there.
            parts = [path] if len(outputs) == 1 else ["%s.%d" % (path, i) for i in (1, 2)]
            try:
                for name, part, sock in zip(outputs, parts, socks):
                    wc.request("screenshot", sock=sock, output=name, path=part)
                if len(parts) > 1:
                    _join(parts, path, beside)
                err = None
            except (OSError, RuntimeError, ValueError, GLib.Error) as e:
                err = getattr(e, "message", None) or str(e)
            finally:
                for sock in socks:
                    sock.close()
                for part in parts:
                    if part != path:
                        try:
                            os.unlink(part)
                        except OSError:
                            pass
            GLib.idle_add(self._done, path, err)

        threading.Thread(target=work, name="screenshot", daemon=True).start()

    def _done(self, path, err):
        self.busy = False
        if err is not None:
            log("screenshot failed: %s" % err)
            self.shell.notifications.post(_("Screenshot failed"), err, icon=ICON)
            return False
        log("screenshot: %s" % os.path.basename(path))
        hints = {"image-path": path}
        saved(self.shell, path, _("Screenshot saved"), ICON, hints)
        return False


def _join(parts, path, beside):
    """The two panels' pictures in one, as they lie."""
    # duo-wc's have an alpha channel: copy_area() copies nothing, and says so
    # only in the log, into a picture without one.
    pictures = [GdkPixbuf.Pixbuf.new_from_file(p).add_alpha(False, 0, 0, 0) for p in parts]
    sizes = [(p.get_width(), p.get_height()) for p in pictures]
    (w, h), places = model.joined(sizes, beside)
    whole = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, w, h)
    whole.fill(0x000000FF)
    for picture, (x, y) in zip(pictures, places):
        picture.copy_area(0, 0, picture.get_width(), picture.get_height(), whole, x, y)
    whole.savev(path, "png", [], [])


class Recording:
    """`state`: None, "asking" (the chooser is up), "on", "ending"."""

    def __init__(self, shell, command=RECORDER):
        self.shell = shell
        self.command = command
        self.state = None
        self.since = None
        self.proc = None
        self.path = None
        self.timer = None

    def available(self):
        return os.access(self.command, os.X_OK)

    def seconds(self):
        if self.state != "on":
            return None
        return int((GLib.get_monotonic_time() - self.since) / 1e6)

    def toggle(self):
        if self.state is None:
            self.start()
        else:
            self.stop()

    def start(self):
        if self.state is not None or not self.available():
            return
        directory = model.recording_dir()
        try:
            os.makedirs(directory, exist_ok=True)
            self.path = model.recording_path(directory)
            self.proc = Gio.Subprocess.new(
                [self.command, self.path],
                Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE,
            )
        except (OSError, GLib.Error) as e:
            self._failed(getattr(e, "message", None) or str(e))
            return
        self._is("asking")
        self.lines = Gio.DataInputStream.new(self.proc.get_stdout_pipe())
        self.said = None
        self.dropped = False  # ended before it began
        # Another app's question may be up (a call that shares the screen).
        self.others = set(model.questions(self.shell.wc_state))
        self._next()

    def stop(self):
        """Its file is finished, then it says so; not begun yet: nothing."""
        if self.proc is not None and self.state != "ending":
            self.dropped = self.state == "asking"
            if self.dropped:
                # The question would stay, with nobody to hear the answer.
                for window in model.questions(self.shell.wc_state):
                    if window not in self.others:
                        self.shell.ask_wc("close_window", window=window)
            self.proc.send_signal(2)
            self._is("ending")

    def _is(self, state):
        self.state = state
        if state == "on":
            self.since = GLib.get_monotonic_time()
            self.timer = GLib.timeout_add_seconds(1, self._tick)
        elif self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        self._tell()

    def _tick(self):
        self._tell()
        return True

    def _tell(self):
        self.shell.recording_changed()

    def _next(self):
        self.lines.read_line_async(GLib.PRIORITY_DEFAULT, None, self._line)

    def _line(self, lines, result):
        try:
            line, _length = lines.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        if line is None:
            self._ended()
            return
        if line == "recording":
            if self.state == "asking":
                log("recording %s" % os.path.basename(self.path))
                self._is("on")
        elif line:
            self.said = line
        self._next()

    def _ended(self):
        self.proc = None
        said, reason = model.verdict(self.said, self.dropped)
        log("recording: %s" % said)
        self._is(None)
        if said == "saved":
            saved(self.shell, self.path, _("Recording saved"), RECORD_ICON)
        elif said == "failed":
            self._failed(reason)

    def _failed(self, reason):
        log("recording failed: %s" % reason)
        self.shell.notifications.post(_("Recording failed"), reason, icon=RECORD_ICON)
