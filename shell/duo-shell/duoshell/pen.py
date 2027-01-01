"""The Surface Pen's top button and battery in the shell (the rules:
penmodel.py).

- `PenButton.pressed(message)`: duo-wc's `pen_button` event -> what Duo
  Settings > Pen set for that press (pen.conf): the note app on the press's
  panel (a running one brought forward), a screenshot of that panel
  (shots.py), or the quick menu.
- `PenBattery.update(pens)`: the paired pens' battery (penmodel.pens, from
  dbus.Bluetooth) -> "Pen battery low" once at or below penmodel.LOW per cent;
  what was said is kept in ~/.cache/duo-shell/pen-battery (hashed keys), so a
  restarted shell does not say it again.
"""

import json
import os

from gi.repository import Gdk, Gio

from . import penmodel, wc


def log(*args):
    print("duo-shell: pen:", *args, flush=True)


class PenButton:
    def __init__(self, shell):
        self.shell = shell

    def pressed(self, message):
        decided = penmodel.decide(message, penmodel.load())
        if decided is None:
            log(
                "%s: nothing (output %s, locked %s)"
                % (message.get("press"), message.get("output"), bool(message.get("locked")))
            )
            return
        action, output = decided
        log("%s on %s: %s" % (message.get("press"), output, action))
        if action == "notes":
            self.open_notes(output)
        elif action == "screenshot":
            self.shell.screenshots.take(output)
        elif action == "quick_menu":
            self.shell.open_quick(output)

    # -- the note app -------------------------------------------------------------
    def open_notes(self, output):
        installed = {i.get_id() for i in Gio.AppInfo.get_all() if i.get_id()}
        desktop_id = penmodel.notes_app(installed)
        if desktop_id is None:
            self.shell.notifications.post(
                "No note app", "Install Rnote from Software.", icon="document-edit-symbolic"
            )
            return
        window = penmodel.running_window((self.shell.wc_state or {}).get("windows"), desktop_id)
        if window is not None:
            try:
                wc.request("activate_window", window=window)
                return
            except (OSError, RuntimeError, ValueError) as e:
                log("activate_window: %s" % e)
        info = Gio.DesktopAppInfo.new(desktop_id)
        if info is None:
            return
        self.shell.desk_launch(output, info, Gdk.Display.get_default())


class PenBattery:
    def __init__(self, shell, path=None):
        self.shell = shell
        self.path = path or os.path.join(
            os.path.expanduser("~"), ".cache", "duo-shell", "pen-battery"
        )
        self.notice = penmodel.BatteryNotice(self._load())
        self.nids = {}

    def _load(self):
        try:
            with open(self.path) as f:
                return json.load(f).get("told", [])
        except (OSError, ValueError, AttributeError):
            return []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w") as f:
                json.dump({"told": sorted(self.notice.told)}, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError as e:
            log("battery state: %s" % e)

    def update(self, pens):
        before = set(self.notice.told)
        for pen in pens:
            key = penmodel.key_of(pen["path"])
            if self.notice.update(key, pen["battery"]):
                summary, body = penmodel.battery_text(pen["name"], pen["battery"])
                log("battery low (%d %%)" % pen["battery"])
                self.nids[key] = self.shell.notifications.post(
                    summary,
                    body,
                    icon="battery-caution-symbolic",
                    replaces_id=self.nids.get(key, 0),
                )
        if self.notice.told != before:
            self._save()
