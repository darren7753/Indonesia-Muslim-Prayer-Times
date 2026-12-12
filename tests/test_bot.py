from datetime import date

from prayer_reminder.bot import PAGE_SIZE, build_picker, months_to_backfill


def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


def test_picker_province_buttons_point_to_regencies():
    m = build_picker([(31, "DKI Jakarta"), (32, "Jawa Barat")], "p", 0, 0)
    assert _callbacks(m) == ["L:k:31:0", "L:k:32:0"]


def test_picker_district_buttons_select_and_back_to_province():
    m = build_picker([(317206, "Kelapa Gading")], "c", 3172, 0)
    assert _callbacks(m) == ["S:317206", "L:k:31:0"]
    assert _labels(m)[-1] == "« Change regency/city"


def test_picker_paginates_51_districts():
    items = [(317200 + i, f"Kec {i:02d}") for i in range(51)]
    first = build_picker(items, "c", 3172, 0)
    second = build_picker(items, "c", 3172, 1)
    assert sum(c.startswith("S:") for c in _callbacks(first)) == PAGE_SIZE
    assert sum(c.startswith("S:") for c in _callbacks(second)) == 51 - PAGE_SIZE
    assert "L:c:3172:1" in _callbacks(first) and "L:c:3172:0" not in _callbacks(first)
    assert "L:c:3172:0" in _callbacks(second) and "L:c:3172:2" not in _callbacks(second)
    assert "Next ›" in _labels(first) and "‹ Previous" in _labels(second)


def test_picker_clamps_out_of_range_page():
    assert _labels(build_picker([(1, "a"), (2, "b")], "p", 0, 9)) == ["a", "b"]


def test_callback_data_fits_telegram_limit():
    m = build_picker([(999999, "x" * 40)], "c", 9999, 0)
    assert all(len(c.encode()) <= 64 for c in _callbacks(m))


def test_months_to_backfill():
    assert months_to_backfill(date(2026, 12, 12)) == ["2026-12"]
    assert months_to_backfill(date(2026, 12, 25)) == ["2026-12", "2027-01"]
    assert months_to_backfill(date(2026, 6, 30)) == ["2026-06", "2026-07"]
