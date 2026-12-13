"""Which district applies to which prayer time. Pure functions, unit-tested.

A chat has a home district plus optional rules ("Gambir, Mon-Fri,
08:00-17:00"). A rule applies to a prayer when that prayer's local time in the
rule's district falls inside the window; otherwise the home district is used.
So every prayer resolves to exactly one district.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WEEK = 7 * 24 * 60


@dataclass(frozen=True)
class Rule:
    wilayah_id: int
    days: tuple[int, ...]  # ISO weekdays the window starts on
    start: time
    end: time
    id: int = 0

    def minutes(self) -> set[int]:
        """Minutes of the week covered (Monday 00:00 = 0). Start is included,
        end is not."""
        start, end = _minute(self.start), _minute(self.end)
        length = (end - start) % (24 * 60) or 24 * 60
        return {((d - 1) * 24 * 60 + start + i) % WEEK for d in self.days for i in range(length)}

    def covers(self, d: date, jam: str) -> bool:
        return (d.isoweekday() - 1) * 24 * 60 + _minute(time.fromisoformat(jam)) in self.minutes()


def _minute(t: time) -> int:
    return t.hour * 60 + t.minute


def overlapping(new: Rule, rules: list[Rule]) -> Rule | None:
    covered = new.minutes()
    return next((r for r in rules if covered & r.minutes()), None)


def parse_range(text: str) -> tuple[time, time] | None:
    """'08:00-17:00', '8-17', '22.00 – 06.00' -> (start, end)."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.](\d\d))?\s*(?:-|–|—|to)\s*(\d{1,2})(?:[:.](\d\d))?\s*", text)
    if not m:
        return None
    h1, m1, h2, m2 = (int(x or 0) for x in m.groups())
    if h2 == 24 and m2 == 0:
        h2 = 0
    try:
        return time(h1, m1), time(h2, m2)
    except ValueError:
        return None


def days_text(days: tuple[int, ...]) -> str:
    d = tuple(sorted(days))
    if len(d) == 7:
        return "Every day"
    if len(d) > 2 and d == tuple(range(d[0], d[-1] + 1)):
        return f"{DAY_NAMES[d[0] - 1]}–{DAY_NAMES[d[-1] - 1]}"
    return ", ".join(DAY_NAMES[x - 1] for x in d)


def window_text(start: time, end: time) -> str:
    if start == end == time(0):
        return "all day"
    return f"{start:%H:%M}–{end:%H:%M}"


def plan_day(d: date, home: int, rules: list[Rule],
             times_for: Callable[[int, date], list[tuple[str, str]]]) -> list[tuple[str, str, int]]:
    """(waktu, HH:MM, wilayah_id) for each prayer of the day, in order."""
    plan = []
    for waktu, jam in times_for(home, d):
        chosen = (waktu, jam, home)
        for rule in sorted(rules, key=lambda r: r.id):
            there = dict(times_for(rule.wilayah_id, d)).get(waktu)
            if there and rule.covers(d, there):
                chosen = (waktu, there, rule.wilayah_id)
                break
        plan.append(chosen)
    return plan


def due_entries(d: date, plan: list[tuple[str, str, int]], timezones: dict[int, str], now: datetime,
                lead: timedelta, grace: timedelta) -> list[dict]:
    """Reminders whose send time is in (now - grace, now]: two per prayer,
    `lead` before it and at the time."""
    due = []
    for waktu, jam, wilayah_id in plan:
        at = datetime.combine(d, time.fromisoformat(jam), ZoneInfo(timezones[wilayah_id]))
        for kind, before in (("reminder_before", lead), ("reminder_start", timedelta(0))):
            if now - grace < at - before <= now:
                due.append({"kind": kind, "waktu": waktu, "jam": jam, "wilayah_id": wilayah_id,
                            "ref": f"{d.isoformat()}:{waktu}", "scheduled_for": at - before})
    return due
