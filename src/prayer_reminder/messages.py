"""Everything the bot says, in English. Pure functions, unit-tested."""

from __future__ import annotations

import html
from datetime import date

from prayer_reminder.schedule import Rule, days_text, window_text

REMINDER_LEAD_MINUTES = 30
NIGHTLY_SCHEDULE_HOUR = 21  # local time of the subscribed district

SOURCE = "Source: Kemenag RI (sihat.kemenag.go.id)"

HELP = (
    "I send prayer-time reminders for your district (kecamatan), based on the official "
    "schedule from Indonesia's Ministry of Religious Affairs (Kemenag).\n\n"
    f"• {REMINDER_LEAD_MINUTES} minutes before each time, and again when it starts\n"
    f"• Tomorrow's schedule every night at {NIGHTLY_SCHEDULE_HOUR}:00\n\n"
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


def format_rules(home_label: str, rules: list[Rule], labels: dict[int, str]) -> str:
    """The /schedule overview: says which district applies when."""
    lines = ["<b>Your locations</b>", "", f"🏠 Home: <b>{html.escape(home_label)}</b>"]
    for i, r in enumerate(rules, 1):
        lines += [f"{i}. <b>{html.escape(labels[r.wilayah_id])}</b>",
                  f"     {days_text(r.days)}, {window_text(r.start, r.end)}"]
    lines.append("")
    if rules:
        lines.append(f"Prayer times inside a window follow that district. {outside_rules_note(home_label)}")
    else:
        lines.append(f"Every reminder uses your home district. Add another location (e.g. your office, "
                     f"Mon–Fri 08:00–17:00) and it will be used in that window. {outside_rules_note(home_label)}")
    return "\n".join(lines)


def format_plan(d: date, plan: list[tuple[str, str, int]], regions: dict[int, dict], title: str = "") -> str:
    """A day's schedule. Consecutive prayers in the same district share a block."""
    if len({w for _, _, w in plan}) == 1:
        region = regions[plan[0][2]]
        return format_schedule(region["label"], d, region["zona_kode"], [(n, j) for n, j, _ in plan], title)
    width = max(len(display_name(n)) for n, _, _ in plan)
    blocks: list[tuple[int, list[str]]] = []
    for waktu, jam, wid in plan:
        if not blocks or blocks[-1][0] != wid:
            blocks.append((wid, []))
        blocks[-1][1].append(f"{display_name(waktu).ljust(width)}  {jam}")
    body = "\n".join(
        f"📍 <b>{html.escape(regions[w]['label'])}</b> ({regions[w]['zona_kode']})\n<pre>" + "\n".join(rows) + "</pre>"
        for w, rows in blocks
    )
    head = f"{title}\n" if title else ""
    return f"{head}{long_date(d)}\n\n{body}\n<i>{SOURCE}</i>"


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
