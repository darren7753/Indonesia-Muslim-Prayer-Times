from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from prayer_reminder.bot import build_picker
from prayer_reminder.messages import format_plan, format_rules
from prayer_reminder.rules_bot import toggle_days
from prayer_reminder.schedule import (
    Rule,
    days_text,
    due_entries,
    overlapping,
    parse_range,
    plan_day,
)

MON, SAT = date(2026, 12, 14), date(2026, 12, 19)
HOME, OFFICE = 1, 2
TIMES = {HOME: [("Subuh", "04:09"), ("Dzuhur", "11:50"), ("Maghrib", "18:05")],
         OFFICE: [("Subuh", "04:10"), ("Dzuhur", "11:51"), ("Maghrib", "18:06")]}
WORK = Rule(OFFICE, (1, 2, 3, 4, 5), time(8), time(17), id=1)


def times(wilayah_id, _d):
    return TIMES[wilayah_id]


def test_rule_applies_only_inside_its_days_and_hours():
    assert [w for *_, w in plan_day(MON, HOME, [WORK], times)] == [HOME, OFFICE, HOME]
    assert [w for *_, w in plan_day(SAT, HOME, [WORK], times)] == [HOME, HOME, HOME]
    assert plan_day(MON, HOME, [WORK], times)[1] == ("Dzuhur", "11:51", OFFICE)


def test_window_past_midnight_belongs_to_the_day_it_starts():
    friday_night = Rule(OFFICE, (5,), time(18), time(6))
    assert friday_night.covers(SAT, "04:10")
    assert not friday_night.covers(MON, "04:10")
    sunday_night = Rule(OFFICE, (7,), time(18), time(6))
    assert sunday_night.covers(MON, "04:10")


def test_window_includes_start_not_end():
    assert WORK.covers(MON, "08:00") and not WORK.covers(MON, "17:00")


def test_overlap():
    assert overlapping(Rule(3, (5,), time(16), time(20)), [WORK]) == WORK
    assert overlapping(Rule(3, (5,), time(17), time(20)), [WORK]) is None
    assert overlapping(Rule(3, (6,), time(0), time(0)), [WORK]) is None
    assert overlapping(Rule(3, (7,), time(22), time(9)), [WORK]) == WORK


def test_parse_range():
    assert parse_range("08:00-17:00") == (time(8), time(17))
    assert parse_range(" 8 – 17.30 ") == (time(8), time(17, 30))
    assert parse_range("18:00 to 24:00") == (time(18), time(0))
    assert parse_range("25:00-26:00") is None
    assert parse_range("morning") is None


def test_due_entries_uses_each_district_timezone():
    now = datetime(2026, 12, 14, 11, 51, 30, tzinfo=ZoneInfo("Asia/Makassar"))
    due = due_entries(MON, [("Dzuhur", "11:51", OFFICE)], {OFFICE: "Asia/Makassar"}, now,
                      timedelta(minutes=30), timedelta(minutes=5))
    assert [(e["kind"], e["ref"]) for e in due] == [("reminder_start", "2026-12-14:Dzuhur")]
    assert due_entries(MON, [("Dzuhur", "11:51", OFFICE)], {OFFICE: "Asia/Jakarta"}, now,
                       timedelta(minutes=30), timedelta(minutes=5)) == []


def test_days():
    assert days_text((1, 2, 3, 4, 5)) == "Mon–Fri"
    assert days_text((7, 6)) == "Sat, Sun"
    assert toggle_days({1}, "1") == set()
    assert toggle_days({1}, "we") == {6, 7}


def test_messages_name_the_home_district_as_fallback():
    labels = {HOME: "Home <A>", OFFICE: "Office"}
    for rules in ([], [WORK]):
        assert "At all other times I'll use your home district, <b>Home &lt;A&gt;</b>." in format_rules(
            labels[HOME], rules, labels)


def test_format_plan_groups_by_district():
    regions = {w: {"label": n, "zona_kode": "WIB"} for w, n in ((HOME, "Home"), (OFFICE, "Office"))}
    text = format_plan(MON, plan_day(MON, HOME, [WORK], times), regions)
    assert text.count("📍") == 3
    assert text.index("Office") < text.index("11:51") < text.index("18:05")


def test_rule_picker_keeps_its_prefix():
    m = build_picker([(317206, "Kelapa Gading")], "c", 3172, 0, "R")
    assert [b.callback_data for row in m.inline_keyboard for b in row] == ["RS:317206", "RL:k:31:0"]
