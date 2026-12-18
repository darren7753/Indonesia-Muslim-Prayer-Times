from datetime import date

from prayer_reminder.messages import (
    format_schedule,
    long_date,
    reminder_text,
    short_name,
)


def test_short_name():
    assert short_name("Kabupaten Bogor") == "Kab. Bogor"
    assert short_name("Kota Administrasi Jakarta Utara") == "Kota Adm. Jakarta Utara"
    assert short_name("Kabupaten Administrasi Kepulauan Seribu") == "Kab. Adm. Kepulauan Seribu"
    assert short_name("Daerah Khusus Ibukota Jakarta") == "DKI Jakarta"
    assert short_name("Kelapa Gading") == "Kelapa Gading"


def test_long_date_is_english():
    assert long_date(date(2026, 12, 13)) == "Sunday, 13 December 2026"


def test_format_schedule_escapes_aligns_and_renames_terbit():
    text = format_schedule("A & B", date(2026, 12, 13), "WIB",
                           [("Subuh", "04:09"), ("Terbit", "05:29"), ("Isya", "19:19")])
    assert "<b>A &amp; B</b>" in text
    assert "Subuh    04:09\nSunrise  05:29\nIsya     19:19" in text
    assert "Terbit" not in text


def test_format_schedule_title():
    text = format_schedule("X", date(2026, 12, 13), "WIB", [("Subuh", "04:09")], title="🌙 Tomorrow")
    assert text.startswith("🌙 Tomorrow\n<b>X</b>")


def test_reminder_before():
    assert reminder_text("reminder_before", "Maghrib", "18:04", "WIB", "Kelapa Gading") == (
        "⏰ <b>Maghrib</b> in 30 minutes, at 18:04 WIB.\n\n<i>Kelapa Gading</i>"
    )
    assert "Pray Subuh before then" in reminder_text("reminder_before", "Terbit", "05:29", "WIB", "x")


def test_reminder_start():
    assert reminder_text("reminder_start", "Dzuhur", "11:50", "WITA", "Makassar") == (
        "🕌 It's time for <b>Dzuhur</b> prayer – 11:50 WITA.\n\n<i>Makassar</i>"
    )
    assert "Stop eating" in reminder_text("reminder_start", "Imsak", "03:59", "WIB", "x")
    assert "Subuh time has ended" in reminder_text("reminder_start", "Terbit", "05:29", "WIB", "x")
    assert "<i>A &amp; B</i>" in reminder_text("reminder_start", "Isya", "19:19", "WIB", "A & B")
