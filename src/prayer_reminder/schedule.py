"""Which district applies to which prayer time. Pure functions, unit-tested.

A chat has a home district plus optional rules ("Serpong, Mon-Fri,
08:00-17:00"). A rule applies to a prayer when that prayer's local time in the
rule's district falls inside the window; otherwise the home district is used.
So every prayer resolves to exactly one district.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DAY = 24 * 60
WEEK = 7 * DAY


@dataclass(frozen=True)
class Rule:
    wilayah_id: int
    days: tuple[int, ...]  # ISO weekdays the window starts on
    start: time
    end: time
    id: int = 0
    created_at: datetime | None = field(default=None, compare=False)

    def minutes(self) -> frozenset[int]:
        """Minutes of the week covered (Monday 00:00 = 0). Start is included,
        end is not."""
        start = _minute(self.start)
        return frozenset(((d - 1) * DAY + start + i) % WEEK for d in self.days for i in range(self._length()))

    def _length(self) -> int:
        return (_minute(self.end) - _minute(self.start)) % DAY or DAY

    def _covers(self, minute: int) -> bool:
        """`minute` of the week, without building minutes()."""
        start, length = _minute(self.start), self._length()
        return any((minute - (d - 1) * DAY - start) % WEEK < length for d in self.days)

    def covers_at(self, at: datetime, timezone: str) -> bool:
        local = at.astimezone(ZoneInfo(timezone))
        return self._covers((local.isoweekday() - 1) * DAY + _minute(local.time()))

    def applies_on(self, d: date) -> bool:
        midnight = (d.isoweekday() - 1) * DAY
        return not self.minutes().isdisjoint(range(midnight, midnight + DAY))

    def covers(self, d: date, jam: str) -> bool:
        return self._covers((d.isoweekday() - 1) * DAY + _minute(time.fromisoformat(jam)))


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


def locations_for_day(d: date, home: int, rules: list[Rule]) -> list[tuple[int, list[Rule]]]:
    """Home first, then every other district with a window on that day."""
    found: dict[int, list[Rule]] = {home: []}
    for rule in sorted(rules, key=lambda r: r.id):
        if rule.wilayah_id != home and rule.applies_on(d):
            found.setdefault(rule.wilayah_id, []).append(rule)
    return list(found.items())


@dataclass(frozen=True)
class LocationChange:
    at: datetime
    wilayah_id: int         # the district that applies from `at`
    rule: Rule | None       # its rule; None = back to the home district
    ended: Rule | None      # the rule that applied just before
    until: datetime | None  # the next change


def _rule_at(at: datetime, rules: list[Rule], timezones: dict[int, str]) -> Rule | None:
    return next((r for r in sorted(rules, key=lambda r: r.id) if r.covers_at(at, timezones[r.wilayah_id])), None)


def due_change(home: int, rules: list[Rule], timezones: dict[int, str], now: datetime,
               grace: timedelta) -> LocationChange | None:
    """The latest change of district in (now - grace, now], if any. Moving
    between two windows of the same district is not a change."""
    def district(rule: Rule | None) -> int:
        return rule.wilayah_id if rule else home

    minute = timedelta(minutes=1)
    at = now.astimezone(UTC).replace(second=0, microsecond=0)
    while at > now - grace:
        before, after = _rule_at(at - minute, rules, timezones), _rule_at(at, rules, timezones)
        if district(before) != district(after):
            # A rule saved after its window's edge: the user was just told.
            if any(r and r.created_at and r.created_at > at for r in (before, after)):
                return None
            until = next((t for i in range(1, WEEK + 1)
                          if district(_rule_at(t := at + i * minute, rules, timezones)) != district(after)), None)
            return LocationChange(at, district(after), after, before, until)
        at -= minute
    return None


def next_entry(at: datetime, plans: dict[date, list[tuple[str, str, int]]],
               timezones: dict[int, str]) -> tuple[str, str, int] | None:
    """The first prayer time after `at`."""
    entries = [(datetime.combine(d, time.fromisoformat(jam), ZoneInfo(timezones[w])), (waktu, jam, w))
               for d, plan in plans.items() for waktu, jam, w in plan]
    return min((e for e in entries if e[0] > at), default=(None, None), key=lambda e: e[0])[1]
