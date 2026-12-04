"""Opening-hours and holiday checks."""
from __future__ import annotations

import datetime as dt

from .config import HoursRule


def is_open(hours: list[HoursRule], holidays: frozenset[str], now: dt.datetime) -> bool:
    if now.date().isoformat() in holidays:
        return False
    minute = now.hour * 60 + now.minute
    weekday = now.weekday()
    return any(weekday in rule.days and rule.start <= minute < rule.end for rule in hours)
