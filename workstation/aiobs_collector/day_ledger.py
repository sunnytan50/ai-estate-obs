"""Closed days, kept in a lane's state so that no later change to its sources moves them.

A day at least FREEZE_AFTER_DAYS old is stored once and never computed again; yesterday
and today are recomputed on every run. State is saved only after a successful push.
"""

LEDGER_VERSION = 1
FREEZE_AFTER_DAYS = 2


def load_ledger(data, fields=4) -> dict:
    """The frozen days from lane state, their rows keyed by `fields` strings. Anything
    unreadable, or another LEDGER_VERSION, starts over (a rebuild from the sources)."""
    empty = {"frozen_through": None, "days": {}}
    if not isinstance(data, dict) or data.get("version") != LEDGER_VERSION:
        return empty
    through, raw_days = data.get("frozen_through"), data.get("days")
    if not isinstance(through, str) or not isinstance(raw_days, dict):
        return empty
    days = {}
    for day, rows in raw_days.items():
        if not isinstance(day, str) or not isinstance(rows, list):
            return empty
        entry = {}
        for row in rows:
            if (not isinstance(row, list) or len(row) != fields + 1
                    or not all(isinstance(x, str) for x in row[:fields])
                    or isinstance(row[fields], bool) or not isinstance(row[fields], (int, float))):
                return empty
            entry[tuple(row[:fields])] = float(row[fields])
        days[day] = entry
    return {"frozen_through": through, "days": days}


def dump_ledger(frozen_through, days: dict) -> dict:
    return {"version": LEDGER_VERSION, "frozen_through": frozen_through,
            "days": {day: [[*key, value] for key, value in sorted(entry.items())]
                     for day, entry in sorted(days.items())}}
