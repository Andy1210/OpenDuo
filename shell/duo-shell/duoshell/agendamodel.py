"""The home screen's next event: which one, and how it is said. Pure
(tests/test_agendamodel.py); agenda.py reads the calendars.

An event is a dict: "title", "start" and "end" (seconds since the epoch) and
"all_day" (then start and end are the days' midnights here).
"""

import datetime

DAYS = 7  # how far the card looks ahead


def next_event(events, now):
    """The one to show at `now`: the next to begin, or one that began less
    than a quarter of an hour ago (it may still be the one to go to). A
    whole-day event counts for its first day, after that day's timed ones."""
    best = None
    today = datetime.datetime.fromtimestamp(now).date()
    for e in events:
        day = datetime.datetime.fromtimestamp(e["start"]).date()
        if e["all_day"]:
            if e["end"] <= now or day < today:
                continue
        elif e["end"] <= now or e["start"] < now - 15 * 60:
            continue
        if e["start"] > now + DAYS * 86400:
            continue
        rank = (day, e["all_day"], e["start"], e["title"])
        if best is None or rank < best[0]:
            best = (rank, e)
    return best[1] if best else None


def day_of(event, now):
    """ "today", "tomorrow" or "later" (its weekday says it: within DAYS)."""
    days = (
        datetime.datetime.fromtimestamp(event["start"]).date()
        - datetime.datetime.fromtimestamp(now).date()
    ).days
    return "today" if days <= 0 else "tomorrow" if days == 1 else "later"
