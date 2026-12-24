from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from prayer_reminder.bot import build_picker
from prayer_reminder.messages import (
    format_day,
    format_rules,
    location_change_text,
)
from prayer_reminder.rules_bot import date_keyboard, hour_keyboard, toggle_days
from prayer_reminder.schedule import (
    OneTime,
    Rule,
    days_text,
    due_change,
    due_entries,
    locations_for_day,
    next_entry,
    overlapping,
    parse_end,
    parse_range,
    parse_time,
    plan_day,
    rule_text,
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


REGIONS = {w: {"label": f"{n}, Kota <X>", "zona_kode": "WIB", "timezone": "Asia/Jakarta"}
           for w, n in ((HOME, "Home"), (OFFICE, "Office"), (3, "Third"))}
ZONES = {w: "Asia/Jakarta" for w in REGIONS}
GRACE = timedelta(minutes=5)


def at(d, h, m=0, s=0):
    return datetime(d.year, d.month, d.day, h, m, s, tzinfo=ZoneInfo("Asia/Jakarta"))


def day_text(d, rules):
    locations = locations_for_day(d, HOME, rules)
    return format_day(d, locations, {w: TIMES[w] for w, _ in locations}, REGIONS)


def test_format_day_lists_every_time_for_each_location():
    text = day_text(MON, [WORK])
    home, office = text.split("📍")
    assert "🏠" in home and "Mon–Fri, 08:00–17:00" in office
    assert all(j in home for _, j in TIMES[HOME]) and all(j in office for _, j in TIMES[OFFICE])
    assert "Office" not in day_text(SAT, [WORK])


def test_locations_for_day_counts_windows_past_midnight():
    friday_night = Rule(OFFICE, (5,), time(18), time(6))
    assert [w for w, _ in locations_for_day(SAT, HOME, [friday_night])] == [HOME, OFFICE]


def test_location_change_start_and_end():
    start = due_change(HOME, [WORK], ZONES, at(MON, 8, 2, 30), GRACE)
    assert (start.at, start.until, start.rule) == (at(MON, 8), at(MON, 17), WORK)
    plans = {MON: plan_day(MON, HOME, [WORK], times)}
    assert location_change_text(start, next_entry(start.at, plans, ZONES), REGIONS) == (
        "📍 Your location is now <b>Office, Kota &lt;X&gt;</b>\n\n"
        "Prayer times follow this district until 17:00 WIB.\nNext: <b>Dzuhur</b> at 11:51 WIB.")
    end = due_change(HOME, [WORK], ZONES, at(MON, 17), GRACE)
    assert location_change_text(end, next_entry(end.at, plans, ZONES), REGIONS) == (
        "🏠 You're back to your home district, <b>Home, Kota &lt;X&gt;</b>\n\n"
        "Your Office, Kota &lt;X&gt; hours (08:00–17:00) have ended.\nNext: <b>Maghrib</b> at 18:05 WIB.")


def test_no_location_change_outside_the_edges():
    for now in (at(MON, 7, 59, 59), at(MON, 8, 5), at(MON, 12), at(SAT, 8)):
        assert due_change(HOME, [WORK], ZONES, now, GRACE) is None
    assert due_change(HOME, [Rule(HOME, (1,), time(8), time(17))], ZONES, at(MON, 8), GRACE) is None


def test_back_to_back_locations_make_one_change():
    third = Rule(3, (1,), time(17), time(20), id=2)
    c = due_change(HOME, [WORK, third], ZONES, at(MON, 17), GRACE)
    assert (c.wilayah_id, c.until) == (3, at(MON, 20))


def test_all_day_window_changes_only_at_its_first_and_last_day():
    all_day = Rule(OFFICE, (1, 2, 3, 4, 5), time(0), time(0))
    tue = MON + timedelta(days=1)
    assert due_change(HOME, [all_day], ZONES, at(tue, 0), GRACE) is None
    start = due_change(HOME, [all_day], ZONES, at(MON, 0), GRACE)
    assert "until Saturday 00:00 WIB" in location_change_text(start, None, REGIONS)
    end = due_change(HOME, [all_day], ZONES, at(SAT, 0), GRACE)
    assert "hours (Mon–Fri, all day) have ended" in location_change_text(end, None, REGIONS)


def test_rule_saved_after_the_edge_is_not_announced():
    late = Rule(OFFICE, (1,), time(8), time(17), created_at=at(MON, 8, 1))
    assert due_change(HOME, [late], ZONES, at(MON, 8, 2), GRACE) is None
    assert due_change(HOME, [late], ZONES, at(MON, 17), GRACE) is not None


def test_location_change_uses_the_rule_districts_timezone():
    zones = {HOME: "Asia/Jakarta", OFFICE: "Asia/Makassar"}
    assert due_change(HOME, [WORK], zones, at(MON, 7), GRACE).at == at(MON, 7)
    assert due_change(HOME, [WORK], zones, at(MON, 8), GRACE) is None


def test_rule_picker_keeps_its_prefix():
    m = build_picker([(317206, "Kelapa Gading")], "c", 3172, 0, "R")
    assert [b.callback_data for row in m.inline_keyboard for b in row] == ["RS:317206", "RL:k:31:0"]


def test_quick_window_check_matches_the_full_list_of_minutes():
    for rule in (Rule(1, (1, 5), time(8), time(17)), Rule(1, (7,), time(22), time(6)), Rule(1, (3,), time(0), time(0))):
        assert {m for m in range(7 * 24 * 60) if rule._covers(m)} == rule.minutes()


# ---------------- one-time locations ----------------

THIRD = 3
TIMES[THIRD] = [("Subuh", "04:11"), ("Dzuhur", "11:52"), ("Maghrib", "18:07")]
TUE, SUN = MON + timedelta(days=1), SAT + timedelta(days=1)


def dt(d, h, m=0):
    return datetime(d.year, d.month, d.day, h, m)


STAY = OneTime(THIRD, dt(MON, 10), dt(TUE, 9), id=2)  # during WORK's hours


def test_one_time_comes_before_recurring_and_home_and_ends_by_itself():
    def districts(d):
        return [w for *_, w in plan_day(d, HOME, [WORK, STAY], times)]
    assert districts(MON) == [HOME, THIRD, THIRD]
    assert districts(TUE) == [THIRD, OFFICE, HOME]
    assert districts(MON + timedelta(days=7)) == [HOME, OFFICE, HOME]


def test_one_time_overlaps_only_other_one_time_locations():
    assert overlapping(STAY, [WORK]) is None and overlapping(WORK, [STAY]) is None
    assert overlapping(OneTime(OFFICE, dt(TUE, 8), dt(TUE, 12)), [WORK, STAY]) == STAY
    assert overlapping(OneTime(OFFICE, dt(TUE, 9), dt(TUE, 12)), [STAY]) is None


def test_one_time_changes():
    rules, tz = [WORK, STAY], ZoneInfo("Asia/Jakarta")
    start = due_change(HOME, rules, ZONES, at(MON, 10), GRACE)
    assert (start.rule, start.ended, start.until) == (STAY, WORK, STAY.end.replace(tzinfo=tz))
    assert "until Tuesday, 15 December, 09:00 WIB." in location_change_text(start, None, REGIONS)
    assert due_change(HOME, rules, ZONES, at(MON, 17), GRACE) is None  # the office hours end unnoticed
    back = due_change(HOME, rules, ZONES, at(TUE, 9), GRACE)
    assert (back.rule, back.until) == (WORK, at(TUE, 17))
    home = due_change(HOME, [STAY], ZONES, at(TUE, 9), GRACE)
    assert location_change_text(home, None, REGIONS) == (
        "🏠 You're back to your home district, <b>Home, Kota &lt;X&gt;</b>\n\n"
        "Your one-time location, Third, Kota &lt;X&gt;, has ended.")


def test_a_recurring_window_ends_early_when_a_one_time_location_starts():
    assert due_change(HOME, [WORK, STAY], ZONES, at(MON, 8), GRACE).until == at(MON, 10)


def test_one_time_can_last_longer_than_a_week():
    long = OneTime(THIRD, dt(MON, 0), dt(MON + timedelta(days=21), 0))
    change = due_change(HOME, [WORK, long], ZONES, at(MON, 0), GRACE)
    assert change.until == at(MON + timedelta(days=21), 0)
    assert "until Sunday, 3 January, 24:00 WIB." in location_change_text(change, None, REGIONS)


def test_day_lists_only_the_locations_that_apply():
    def listed(d, rules):
        return [w for w, _ in locations_for_day(d, HOME, rules)]
    long = OneTime(THIRD, dt(MON, 10), dt(MON + timedelta(days=2), 9), id=2)
    assert listed(MON, [WORK, long]) == [HOME, OFFICE, THIRD]
    assert listed(TUE, [WORK, long]) == [THIRD]  # away the whole day
    assert listed(SUN, [WORK, long]) == [HOME]
    text = day_text(TUE, [WORK, long])
    assert text.count("<pre>") == 1 and "📍 <b>Third" in text and "One-time: Mon 14 Dec 10:00 – Wed 16 Dec 09:00" in text
    at_home = OneTime(HOME, dt(MON, 0), dt(TUE, 0), id=2)  # a day off, instead of the office
    assert listed(MON, [WORK, at_home]) == [HOME]


def test_one_time_text():
    assert rule_text(OneTime(1, dt(SAT, 18), dt(SUN, 10))) == "One-time: Sat 19 Dec 18:00 – Sun 20 Dec 10:00"
    assert rule_text(OneTime(1, dt(SAT, 18), dt(SUN, 0))) == "One-time: Sat 19 Dec 18:00 – 24:00"
    assert "A one-time location comes first." in format_rules("H", [STAY], {THIRD: "T"})


def test_parse_time_and_end():
    assert [parse_time(x) for x in ("18:30", " 6 ", "18.05", "24:00", "x")] == [time(18, 30), time(6), time(18, 5), None, None]
    assert parse_end(SAT, "24:00") == parse_end(SAT, "24") == dt(SUN, 0)
    assert parse_end(SAT, "10:15") == dt(SAT, 10, 15) and parse_end(SAT, "25:00") is None


def test_day_and_time_pickers():
    thursday = date(2026, 12, 24)
    rows = [[(b.text, b.callback_data) for b in row] for row in date_keyboard("CS", thursday).inline_keyboard]
    assert rows[0] == [("▶️ Now", "CS:now")] and [len(r) for r in rows[1:6]] == [7] * 5
    assert rows[2][2:4] == [(" ", "CS:x"), ("24", "CS:20261224")] and rows[3][4] == ("1 Jan", "CS:20270101")
    assert [b.text for b in date_keyboard("CE", thursday, 1).inline_keyboard[-1]] == ["‹ Earlier", "Later ›"]
    hours = [b.text for row in hour_keyboard("HS", thursday, dt(thursday, 18)).inline_keyboard for b in row]
    assert hours == ["20:00", "22:00", "✏️ Type a time"]
