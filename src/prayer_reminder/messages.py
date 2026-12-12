"""Everything the bot says, in English. Pure functions, unit-tested."""

from __future__ import annotations

import html
from datetime import date

REMINDER_LEAD_MINUTES = 30
NIGHTLY_SCHEDULE_HOUR = 21  # local time of the subscribed district

SOURCE = "Source: Kemenag RI (sihat.kemenag.go.id)"

HELP = (
    "I send prayer-time reminders for your district (kecamatan), based on the official "
    "schedule from Indonesia's Ministry of Religious Affairs (Kemenag).\n\n"
    f"• {REMINDER_LEAD_MINUTES} minutes before each time, and again when it starts\n"
    f"• Tomorrow's schedule every night at {NIGHTLY_SCHEDULE_HOUR}:00\n\n"
    "/location – choose or change your district\n"
    "/today – today's schedule\n"
    "/tomorrow – tomorrow's schedule\n"
    "/stop – stop reminders\n"
    "/help – show this message"
)

# Kemenag's names, except Terbit, which isn't a prayer.
DISPLAY_NAME = {"Terbit": "Sunrise"}


def display_name(waktu: str) -> str:
    return DISPLAY_NAME.get(waktu, waktu)


def short_name(nama: str) -> str:
    """Shorter button labels: 'Kabupaten Bogor' -> 'Kab. Bogor'."""
    for long, short in (("Kota Administrasi ", "Kota Adm. "), ("Kabupaten Administrasi ", "Kab. Adm. "),
                        ("Kabupaten ", "Kab. "), ("Daerah Khusus Ibukota ", "DKI "),
                        ("Daerah Istimewa ", "DI ")):
        if nama.startswith(long):
            return short + nama[len(long):]
    return nama


def long_date(d: date) -> str:
    return f"{d:%A}, {d.day} {d:%B %Y}"


def format_schedule(label: str, d: date, zona: str, times: list[tuple[str, str]], title: str = "") -> str:
    rows = [(display_name(w), j) for w, j in times]
    width = max(len(w) for w, _ in rows)
    lines = "\n".join(f"{w.ljust(width)}  {j}" for w, j in rows)
    head = f"{title}\n" if title else ""
    return (
        f"{head}<b>{html.escape(label)}</b>\n"
        f"{long_date(d)} ({zona})\n\n"
        f"<pre>{lines}</pre>\n"
        f"<i>{SOURCE}</i>"
    )


def reminder_text(kind: str, waktu: str, jam: str, zona: str, place: str) -> str:
    name = display_name(waktu)
    at = f"{jam} {zona}"
    if kind == "reminder_before":
        extra = {"Terbit": " Pray Subuh before then if you haven't yet."}.get(waktu, "")
        body = f"⏰ <b>{name}</b> in {REMINDER_LEAD_MINUTES} minutes, at {at}.{extra}"
    else:
        body = {
            "Imsak": f"🌙 <b>Imsak</b> – {at}. Stop eating and drinking if you're fasting.",
            "Terbit": f"🌅 <b>Sunrise</b> – {at}. Subuh time has ended.",
            "Duha": f"☀️ <b>Duha</b> time has started – {at}.",
        }.get(waktu, f"🕌 It's time for <b>{name}</b> prayer – {at}.")
    return f"{body}\n<i>{html.escape(place)}</i>"
