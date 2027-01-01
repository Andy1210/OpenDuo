"""The next event of the user's calendars, for the home screen's card
(agendamodel.py picks it).

evolution-data-server has GNOME Calendar's events; its GI (gir1.2-ecal-2.0)
expands the repeating ones. Read on a thread of its own, when the screen
comes on, when a home screen shows and every quarter of an hour, never more
than once a minute. Without the GI, a calendar or an event the card shows the
battery instead (home.py).
"""

import threading
import time

from gi.repository import GLib

from . import agendamodel

EVERY_S = 15 * 60
AT_MOST_S = 60
FIRST_S = 12  # after the start: the session has more urgent work


def log(*a):
    print("duo-shell:", *a, flush=True)


def read(begin, end):
    """Every occurrence between two times (blocking)."""
    import gi

    gi.require_version("EDataServer", "1.2")
    gi.require_version("ECal", "2.0")
    from gi.repository import ECal, EDataServer

    found = []
    registry = EDataServer.SourceRegistry.new_sync(None)
    for source in registry.list_enabled(EDataServer.SOURCE_EXTENSION_CALENDAR):
        calendar = source.get_extension(EDataServer.SOURCE_EXTENSION_CALENDAR)
        if not calendar.get_selected():
            continue  # hidden in the calendar app too
        try:
            client = ECal.Client.connect_sync(source, ECal.ClientSourceType.EVENTS, 5, None)

            def add(component, start, finish, *_rest):
                found.append(
                    {
                        "title": (component.get_summary() or "").strip(),
                        "start": _seconds(start),
                        "end": _seconds(finish),
                        "all_day": start.is_date(),
                    }
                )
                return True

            client.generate_instances_sync(int(begin), int(end), None, add)
        except GLib.Error as e:
            log("agenda: a calendar cannot be read: %s" % e.message)
    return found


def _seconds(when):
    """An ICalTime as seconds; a whole day's date is this place's midnight."""
    if when.is_date():
        year, month, day = when.get_date()
        return time.mktime((year, month, day, 0, 0, 0, 0, 0, -1))
    zone = when.get_timezone()
    if zone is None and not when.is_utc():
        # Written without a zone: the time on the clock wherever one is.
        (year, month, day), (hour, minute, second) = when.get_date(), when.get_time()
        return time.mktime((year, month, day, hour, minute, second, 0, 0, -1))
    return when.as_timet_with_zone(zone)


class Agenda:
    """`event` is the next one or None; `changed()` is told of another one."""

    def __init__(self, changed):
        self.changed = changed
        self.events = []
        self.event = None
        self.asked = None
        self.busy = False
        self.broken = False
        GLib.timeout_add_seconds(FIRST_S, self.refresh)

    def refresh(self, at_least_s=AT_MOST_S):
        """Read again, unless that was just done."""
        now = time.monotonic()
        if self.busy or self.broken or (self.asked is not None and now - self.asked < at_least_s):
            return False
        self.asked, self.busy = now, True
        threading.Thread(target=self._read, name="agenda", daemon=True).start()
        return False

    def tick(self):
        """Every minute, from the shell's clock."""
        self._pick()
        if self.asked is not None:
            self.refresh(EVERY_S)

    def _read(self):
        events = None
        try:
            now = time.time()
            events = read(now - 86400, now + (agendamodel.DAYS + 1) * 86400)
        except (ImportError, ValueError) as e:
            log("no calendar for the home screen (%s)" % e)
            self.broken = True
        except GLib.Error as e:
            log("agenda: %s" % e.message)
        finally:
            GLib.idle_add(self._done, events)

    def _done(self, events):
        self.busy = False
        if events is not None:
            self.events = events
            self._pick()
        return False

    def _pick(self):
        event = agendamodel.next_event(self.events, time.time())
        if event != self.event:
            self.event = event
            self.changed()
