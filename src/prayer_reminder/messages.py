"""Everything the bot says, in English. Pure functions, unit-tested."""

from __future__ import annotations

import html
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from prayer_reminder.schedule import (
    AnyRule,
    LocationChange,
    OneTime,
    days_text,
    end_parts,
    rule_text,
    window_text,
)

REMINDER_LEAD_MINUTES = 30
NIGHTLY_SCHEDULE_HOUR = 21  # local time of the subscribed district

SOURCE = "Source: Kemenag RI (sihat.kemenag.go.id)"

HELP = (
    "I send prayer-time reminders for your district (kecamatan), based on the official "
    "schedule from Indonesia's Ministry of Religious Affairs (Kemenag).\n\n"
    f"• {REMINDER_LEAD_MINUTES} minutes before each time, and again when it starts\n"
    f"• Tomorrow's schedule every night at {NIGHTLY_SCHEDULE_HOUR}:00\n\n"
    "Tap Dashboard, next to the message box, for a live clock and countdown.\n\n"
    "/location – choose or change your home district\n"
    "/schedule – use other districts on certain days and times\n"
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


def outside_rules_note(home_label: str) -> str:
    return f"At all other times I'll use your home district, <b>{html.escape(home_label)}</b>."


def format_rules(home_label: str, rules: list[AnyRule], labels: dict[int, str]) -> str:
    """The /schedule overview: says which district applies when."""
    lines = ["<b>Your locations</b>", "", f"🏠 Home: <b>{html.escape(home_label)}</b>"]
    for i, r in enumerate(rules, 1):
        lines += [f"{i}. <b>{html.escape(labels[r.wilayah_id])}</b>",
                  f"     {rule_text(r)}"]
    lines.append("")
    if rules:
        first = "A one-time location comes first. " if any(isinstance(r, OneTime) for r in rules) else ""
        lines.append(f"Prayer times inside a window follow that district. {first}{outside_rules_note(home_label)}")
    else:
        lines.append(f"Every reminder uses your home district. Add another location, recurring "
                     f"(e.g. your office, Mon–Fri 08:00–17:00) or one-time (e.g. a sleepover), and it will be "
                     f"used in that window. {outside_rules_note(home_label)}")
    return "\n".join(lines)


def format_day(d: date, locations: list[tuple[int, list[AnyRule]]], times: dict[int, list[tuple[str, str]]],
               regions: dict[int, dict], title: str = "") -> str:
    """A day's full schedule for each location, home first."""
    if len(locations) == 1 and not locations[0][1]:
        region = regions[locations[0][0]]
        return format_schedule(region["label"], d, region["zona_kode"], times[locations[0][0]], title)
    blocks = []
    for wid, rules in locations:
        if not times[wid]:
            continue
        rows = [(display_name(w), j) for w, j in times[wid]]
        width = max(len(w) for w, _ in rows)
        windows = "".join(f"{rule_text(r)}\n" for r in rules)
        blocks.append(f"{'📍' if rules else '🏠'} <b>{html.escape(regions[wid]['label'])}</b> "
                      f"({regions[wid]['zona_kode']})\n{windows}"
                      "<pre>" + "\n".join(f"{w.ljust(width)}  {j}" for w, j in rows) + "</pre>")
    head = f"{title}\n" if title else ""
    return f"{head}{long_date(d)}\n\n" + "\n".join(blocks) + f"\n<i>{SOURCE}</i>"


def location_change_text(change: LocationChange, upcoming: tuple[str, str, int] | None,
                         regions: dict[int, dict]) -> str:
    region = regions[change.wilayah_id]
    label = html.escape(region["label"])
    if change.rule:
        lines = [f"📍 Your location is now <b>{label}</b>", ""]
        if change.until:
            until = change.until.astimezone(ZoneInfo(region["timezone"]))
            if isinstance(change.rule, OneTime):
                last, at = end_parts(until)
                when = f"{last:%A}, {last.day} {last:%B}, {at}"
            else:
                when = f"{until:%A} {until:%H:%M}" if change.until - change.at > timedelta(days=1) else f"{until:%H:%M}"
            lines.append(f"Prayer times follow this district until {when} {region['zona_kode']}.")
    elif isinstance(change.ended, OneTime):
        lines = [f"🏠 You're back to your home district, <b>{label}</b>", "",
                 f"Your one-time location, {html.escape(regions[change.ended.wilayah_id]['label'])}, has ended."]
    else:
        ended = change.ended
        window = window_text(ended.start, ended.end)
        if ended.start == ended.end:
            window = f"{days_text(ended.days)}, {window}"
        lines = [f"🏠 You're back to your home district, <b>{label}</b>", "",
                 f"Your {html.escape(regions[ended.wilayah_id]['label'])} hours ({window}) have ended."]
    if upcoming:
        waktu, jam, wid = upcoming
        lines.append(f"Next: <b>{display_name(waktu)}</b> at {jam} {regions[wid]['zona_kode']}.")
    return "\n".join(lines)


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
    return f"{body}\n\n<i>{html.escape(place)}</i>"
