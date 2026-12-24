"""Draw the phone pictures in the README (docs/media/).

    uv run --with playwright --with pillow python tools/make_readme_media.py

Runs the bot's real code (sender.py, bot.py, rules_bot.py) for a demo user, with
the database, the clock and Telegram replaced by stubs, and records every message
and button it would send. Only the Telegram-style frame around them is drawn here,
with the installed Google Chrome; the /location screen leaves out the "Share my
location" button that replaces the keyboard. Nothing touches the real database or Telegram.
"""

from __future__ import annotations

import asyncio
import html
import io
import re
import tempfile
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

from PIL import Image
from playwright.async_api import async_playwright

from prayer_reminder import bot, db, rules_bot, sender
from prayer_reminder.schedule import Rule, overlapping

OUT = Path(__file__).resolve().parent.parent / "docs" / "media"
BOT_NAME = "Darren's Prayer Times"
CHAT = 1

# ---------------- demo data: real names and Kemenag times ----------------

WIB = ZoneInfo("Asia/Jakarta")
TODAY = date(2026, 12, 21)  # a Monday
JAKARTA = "Daerah Khusus Ibukota Jakarta"
HOME, OFFICE = 317206, 367401
REGIONS = {
    None: [(11, "Aceh"), (51, "Bali"), (36, "Banten"), (17, "Bengkulu"), (34, "Daerah Istimewa Yogyakarta"),
           (31, JAKARTA), (75, "Gorontalo"), (15, "Jambi"), (32, "Jawa Barat"), (33, "Jawa Tengah"),
           (35, "Jawa Timur"), (61, "Kalimantan Barat"), (63, "Kalimantan Selatan"), (62, "Kalimantan Tengah"),
           (64, "Kalimantan Timur"), (65, "Kalimantan Utara"), (19, "Kepulauan Bangka Belitung"),
           (21, "Kepulauan Riau"), (18, "Lampung"), (81, "Maluku"), (82, "Maluku Utara"),
           (52, "Nusa Tenggara Barat"), (53, "Nusa Tenggara Timur"), (91, "Papua"), (92, "Papua Barat"),
           (96, "Papua Barat Daya"), (95, "Papua Pegunungan"), (93, "Papua Selatan"), (94, "Papua Tengah"),
           (14, "Riau"), (76, "Sulawesi Barat"), (73, "Sulawesi Selatan"), (72, "Sulawesi Tengah"),
           (74, "Sulawesi Tenggara"), (71, "Sulawesi Utara"), (13, "Sumatera Barat"), (16, "Sumatera Selatan"),
           (12, "Sumatera Utara")],
    31: [(3101, "Kabupaten Administrasi Kepulauan Seribu"), (3173, "Kota Administrasi Jakarta Barat"),
         (3171, "Kota Administrasi Jakarta Pusat"), (3174, "Kota Administrasi Jakarta Selatan"),
         (3175, "Kota Administrasi Jakarta Timur"), (3172, "Kota Administrasi Jakarta Utara")],
    3172: [(317204, "Cilincing"), (317206, "Kelapa Gading"), (317203, "Koja"), (317205, "Pademangan"),
           (317201, "Penjaringan"), (317202, "Tanjung Priok")],
    36: [(3602, "Kabupaten Lebak"), (3601, "Kabupaten Pandeglang"), (3604, "Kabupaten Serang"),
         (3603, "Kabupaten Tangerang"), (3672, "Kota Cilegon"), (3673, "Kota Serang"), (3671, "Kota Tangerang"),
         (3674, "Kota Tangerang Selatan")],
    3674: [(367404, "Ciputat"), (367405, "Ciputat Timur"), (367406, "Pamulang"), (367403, "Pondok Aren"),
           (367401, "Serpong"), (367402, "Serpong Utara"), (367407, "Setu")],
}
NAMES = {wid: name for items in REGIONS.values() for wid, name in items}
WAKTU = ("Imsak", "Subuh", "Terbit", "Duha", "Dzuhur", "Ashar", "Maghrib", "Isya")
TIMES = {
    (HOME, 21): "04:03 04:13 05:33 06:02 11:54 15:20 18:08 19:24",
    (HOME, 22): "04:03 04:13 05:33 06:02 11:54 15:21 18:09 19:24",
    (OFFICE, 21): "04:03 04:13 05:33 06:02 11:55 15:21 18:09 19:25",
    (OFFICE, 22): "04:04 04:14 05:34 06:03 11:55 15:22 18:10 19:25",
}
OFFICE_RULE = Rule(OFFICE, (1, 2, 3, 4, 5), time(8), time(17), id=1)


# ---------------- stubs ----------------


class Clock(datetime):
    current = datetime(2026, 12, 21, tzinfo=WIB)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz)


class Demo:
    """One demo user: their subscription, and everything in their chat."""

    def __init__(self, home: int | None, rules: list[Rule]) -> None:
        self.home, self.rules, self.sent, self.chat, self.frames = home, list(rules), set(), [], []
        pool = NS(connection=lambda: nullcontext(None))
        self.ctx = NS(chat_data={}, bot=self, bot_data={
            "pool": pool, "sender_pool": pool, "sender_data": sender.SenderData(), "ensure_schedule": bot._ensure_schedule})
        stubs = {
            "active_subscriptions": lambda _c: [(CHAT, self.home)],
            "list_rules": lambda _c, _chat: list(self.rules),
            "get_subscription": lambda _c, _chat: (self.home, True) if self.home else None,
            "get_region": self.region,
            "get_regions": lambda c, wids: {w: self.region(c, w) for w in wids},
            "subscribers_version": lambda _c: (self.home, tuple(self.rules)),
            "all_rules": lambda _c: {CHAT: list(self.rules)},
            "list_regions": lambda _c, _level, parent=None: REGIONS[parent],
            "times_for_day": self.times,
            "times_for_days": lambda c, wids, days: {(w, d): t for w in wids for d in days if (t := self.times(c, w, d))},
            "handled_since": lambda _c, _since: {(CHAT, *key) for key in self.sent},
            "due_nightly": self.due_nightly,
            "claim_deliveries": self.claim,
            "finish_deliveries": lambda *_a: None,
            "has_monthly": lambda *_a: True,
            "add_rule": self.add_rule,
            "subscribe": self.subscribe,
        }
        for name, fn in stubs.items():
            setattr(db, name, fn)

    # database
    def region(self, _c, wid):
        level = {2: "provinsi", 4: "kabupaten", 6: "kecamatan"}[len(str(wid))]
        parents = [NAMES[int(str(wid)[:n])] for n in (6, 4, 2) if n <= len(str(wid))]
        return {"wilayah_id": wid, "level": level, "nama": NAMES[wid], "label": ", ".join(parents),
                "zona_kode": "WIB", "timezone": "Asia/Jakarta"}

    def times(self, _c, wid, d):
        found = TIMES.get((wid, d.day)) if (d.year, d.month) == (2026, 12) else None
        return list(zip(WAKTU, found.split())) if found else []

    def due_nightly(self, _c, hour, _limit):
        now = Clock.current
        if now.hour < hour:
            return []
        return [{"chat_id": CHAT, "wilayah_id": self.home, "besok": now.date() + timedelta(days=1),
                 "scheduled_for": now}]

    def claim(self, _c, messages):
        new = {(CHAT, m["kind"], m["ref"]): 1 for m in messages if (m["kind"], m["ref"]) not in self.sent}
        self.sent |= {(kind, ref) for _chat, kind, ref in new}
        return new

    def add_rule(self, _c, _chat, rule):
        clash = overlapping(rule, self.rules)
        if clash is None:
            self.rules.append(rule)
        return clash

    def subscribe(self, _c, _chat, wid, _via):
        self.home = wid
        return "subscribe"

    # Telegram
    def add(self, text, parse_mode=None, reply_markup=None, who="in"):
        body = text if parse_mode == "HTML" else html.escape(text)
        message = {"who": who, "body": body, "text": text, "rows": rows_of(reply_markup), "at": Clock.current}
        self.chat.append(message)
        return message

    async def send_message(self, _chat, text, parse_mode=None, **_kw):
        self.add(text, parse_mode)

    def update(self, data=None):
        async def reply_text(text, parse_mode=None, reply_markup=None):
            self.add(text, parse_mode, reply_markup)

        async def reply_html(text, reply_markup=None):
            self.add(text, "HTML", reply_markup)

        async def edit_text(text, parse_mode=None, reply_markup=None):
            self.chat[-1] = {**self.add(text, parse_mode, reply_markup), "at": self.chat[-2]["at"]}
            del self.chat[-2]

        async def edit_markup(reply_markup):
            self.chat[-1] = {**self.chat[-1], "rows": rows_of(reply_markup)}

        async def answer():
            pass

        message = NS(reply_text=reply_text, reply_html=reply_html)
        query = NS(data=data, answer=answer, edit_message_text=edit_text, edit_message_reply_markup=edit_markup,
                   message=NS(text=self.chat[-1]["text"] if self.chat else ""))
        return NS(message=message, effective_chat=NS(id=CHAT), callback_query=query)

    # recording
    def frame(self, ms, tapped=None):
        self.frames.append({"chat": list(self.chat), "at": Clock.current, "ms": ms, "tapped": tapped})

    async def command(self, text, handler, ms=2200):
        self.add(text, who="out")
        self.frame(800)
        await handler(self.update(), self.ctx)
        self.frame(ms)

    async def tap(self, label, ms=1500):
        text, data = next(b for row in self.chat[-1]["rows"] for b in row if label in b[0])
        self.frame(600, tapped=text)
        await bot.on_callback(self.update(data), self.ctx)
        self.frame(ms)


def rows_of(markup):
    return [[(b.text, b.callback_data) for b in row] for row in getattr(markup, "inline_keyboard", ())]


# ---------------- scenes ----------------


def at(h, m=0):
    Clock.current = datetime.combine(TODAY, time(h, m), WIB)


async def day(start: tuple[int, int], end: tuple[int, int], only=None) -> list[dict]:
    """Run the real sender for every minute between two times."""
    demo = Demo(HOME, [OFFICE_RULE])
    at(*start)
    last = datetime.combine(TODAY, time(*end), WIB)
    while Clock.current <= last:
        n = len(demo.chat)
        await sender.send_due(demo.ctx)
        if len(demo.chat) > n:
            if only and Clock.current.strftime("%H:%M") not in only:
                del demo.chat[n:]
            else:
                demo.frame(1700)
        Clock.current += timedelta(minutes=1)
    demo.frames[-1]["ms"] = 5000
    return demo.frames


async def scenes() -> dict[str, list[dict]]:
    found = {
        "reminders": await day((4, 13), (6, 2), only=("04:13", "05:03", "05:33", "06:02")),
        "locations": await day((8, 0), (17, 0), only=("08:00", "11:25", "11:55", "17:00")),
        "tomorrow": await day((21, 0), (21, 0)),
    }

    at(9, 41)
    demo = Demo(None, [])
    await demo.command("/location", bot.cmd_location)
    for label in ("DKI Jakarta", "Jakarta Utara"):
        await demo.tap(label)
    await demo.tap("Kelapa Gading", 5000)
    found["choose-district"] = demo.frames

    at(9, 45)
    demo = Demo(HOME, [])
    await demo.command("/schedule", rules_bot.cmd_schedule)
    for label in ("Add a location", "Banten", "Tangerang Selatan", "Serpong", "Weekdays", "Next"):
        await demo.tap(label)
    await demo.tap("Office hours", 5000)
    found["add-location"] = demo.frames

    at(9, 50)
    demo = Demo(HOME, [])
    await demo.command("/today", bot.cmd_today, 5000)
    found["today"] = demo.frames
    return found


# ---------------- drawing ----------------

CSS = """
*{box-sizing:border-box;margin:0}
body{background:transparent;font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','Helvetica Neue',sans-serif;-webkit-font-smoothing:antialiased}
.phone{width:390px;height:844px;border-radius:54px;padding:12px;background:#111318;box-shadow:inset 0 0 0 2px #2b2f38}
.screen{width:100%;height:100%;border-radius:43px;overflow:hidden;position:relative;display:flex;flex-direction:column;
  background:linear-gradient(160deg,#cfe3b4 0%,#a9d1a0 35%,#8cc3a5 65%,#7fb8b2 100%)}
.screen::before{content:"";position:absolute;inset:0;opacity:.18;
  background-image:radial-gradient(circle at 20% 30%,#fff 0 2px,transparent 3px),radial-gradient(circle at 70% 60%,#fff 0 1.5px,transparent 2.5px),radial-gradient(circle at 45% 85%,#fff 0 2px,transparent 3px);
  background-size:90px 90px,70px 70px,110px 110px}
.status{height:50px;flex:none;display:flex;align-items:flex-end;justify-content:space-between;padding:0 30px 6px 36px;font-weight:600;font-size:16px;position:relative;z-index:2;background:#f7f7f7}
.sb{display:flex;gap:6px;align-items:center}
.island{position:absolute;left:50%;top:11px;width:112px;height:32px;border-radius:20px;background:#000;transform:translateX(-50%);z-index:3}
.head{background:#f7f7f7;border-bottom:.5px solid rgba(0,0,0,.18);height:56px;flex:none;display:flex;align-items:center;padding:0 12px;position:relative;z-index:2}
.back{color:#007aff;font-size:17px;display:flex;align-items:center;gap:2px;width:66px}
.back svg{width:12px;height:20px}
.who{flex:1;text-align:center;line-height:1.15;white-space:nowrap}
.who b{display:block;font-size:16.5px}
.who span{font-size:12.5px;color:#8e8e93}
.side{width:66px;display:flex;justify-content:flex-end}
.ava{width:38px;height:38px;border-radius:50%;background:linear-gradient(#53edd6,#28c9b7);display:grid;place-items:center;color:#fff;font-weight:600;font-size:15px}
.chat{flex:1;min-height:0;overflow:hidden;display:flex;flex-direction:column;padding:8px 10px;gap:6px;position:relative;z-index:1}
.chat>:first-child{margin-top:auto}
.chat>*{flex:none}
.day{align-self:center;background:rgba(0,0,0,.22);color:#fff;font-size:13px;font-weight:600;padding:3px 10px;border-radius:12px}
.msg{display:flow-root;padding:7px 11px 7px 12px;border-radius:18px;font-size:15px;line-height:1.3;white-space:pre-wrap;overflow-wrap:break-word}
.in{background:#fff;border-bottom-left-radius:6px}
.out{align-self:flex-end;background:#e2ffc7;border-bottom-right-radius:6px}
.msg pre{font:13.5px/1.36 ui-monospace,Menlo,monospace;background:#eef5fd;border-left:3px solid #3d9ff5;border-radius:5px;padding:4px 8px;margin:3px 0}
.msg .t{float:right;font-size:11.5px;color:#8e8e93;margin:5px 0 0 10px;line-height:1}
.msg .link{color:#0a7cff}
.out .t{color:#3fa63f}
.group{align-self:flex-start;max-width:86%}
.group.kb{width:86%}
.kr{display:flex;gap:3px;margin-top:3px}
.btn{flex:1;min-width:0;background:rgba(0,0,0,.24);color:#fff;font-size:14px;font-weight:600;text-align:center;padding:8px 5px;border-radius:9px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.btn.tap{background:rgba(0,0,0,.5);transform:scale(.97)}
.bar{background:#f7f7f7;border-top:.5px solid rgba(0,0,0,.18);padding:8px 10px 30px;flex:none;display:flex;align-items:center;gap:10px;position:relative;z-index:2}
.menu{background:#3d9ff5;color:#fff;font-weight:600;font-size:14px;padding:6px 11px;border-radius:15px}
.field{flex:1;background:#fff;border:.5px solid rgba(0,0,0,.2);border-radius:18px;padding:8px 14px;font-size:16px;color:#c7c7cc}
.mic{width:32px;height:32px;display:grid;place-items:center}
.home{position:absolute;bottom:8px;left:50%;width:134px;height:5px;border-radius:3px;background:#000;transform:translateX(-50%);z-index:3}
"""
SIGNAL = ('<svg width="18" height="11"><rect y="7" width="3" height="4" rx="1"/><rect x="5" y="5" width="3" height="6" rx="1"/>'
          '<rect x="10" y="2.5" width="3" height="8.5" rx="1"/><rect x="15" width="3" height="11" rx="1"/></svg>')
BATTERY = ('<svg width="27" height="13"><rect x=".5" y=".5" width="23" height="12" rx="3.5" fill="none" stroke="#000" opacity=".4"/>'
           '<rect x="2" y="2" width="18" height="9" rx="2"/><rect x="25" y="4.5" width="1.5" height="4" rx=".75" opacity=".4"/></svg>')
BACK = ('<svg viewBox="0 0 12 20"><path d="M10 2L2 10l8 8" stroke="#007aff" stroke-width="2.6" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>')
MIC = ('<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#8e8e93" stroke-width="2">'
       '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/></svg>')
# A chat taller than the screen is scrolled to the end, or up to the tall message's start.
SCROLL = """() => { const c = document.querySelector('.chat'), l = c.lastElementChild;
  c.scrollTop = l.offsetHeight > c.clientHeight ? l.offsetTop - c.offsetTop - 8 : c.scrollHeight; }"""


def as_shown(body: str) -> str:
    """Telegram puts a code block on its own lines, and links commands and sites."""
    body = body.replace("</pre>\n", "</pre>")
    return re.sub(r"(?<![\w/<])(/[a-z]+\b|sihat\.kemenag\.go\.id)", r'<span class="link">\1</span>', body)


def draw(frame: dict) -> str:
    parts = [f'<div class="day">{frame["at"]:%B} {frame["at"].day}</div>']
    for i, m in enumerate(frame["chat"]):
        ticks = "&nbsp;✓✓" if m["who"] == "out" else ""
        bubble = f'<div class="msg {m["who"]}">{as_shown(m["body"])}<span class="t">{m["at"]:%H:%M}{ticks}</span></div>'
        if m["who"] == "out":
            parts.append(bubble)
            continue
        tapped = frame["tapped"] if i == len(frame["chat"]) - 1 else None
        rows = "".join('<div class="kr">' + "".join(
            f'<div class="btn{" tap" if tapped == text else ""}">{html.escape(text)}</div>'
            for text, _ in row) + "</div>" for row in m["rows"])
        parts.append(f'<div class="group{" kb" if rows else ""}">{bubble}{rows}</div>')
    return f"""<!doctype html><meta charset="utf-8"><style>{CSS}</style>
<div class="phone"><div class="screen">
<div class="status"><span>{frame["at"]:%H:%M}</span><span class="sb">{SIGNAL}{BATTERY}</span></div><div class="island"></div>
<div class="head"><div class="back">{BACK}Chats</div><div class="who"><b>{BOT_NAME}</b><span>bot</span></div>
<div class="side"><div class="ava">DT</div></div></div>
<div class="chat">{"".join(parts)}</div>
<div class="bar"><div class="menu">Dashboard</div><div class="field">Message</div><div class="mic">{MIC}</div></div>
<div class="home"></div></div></div>"""


async def render(browser, name: str, frames: list[dict]) -> None:
    page = await browser.new_page(viewport={"width": 420, "height": 880}, device_scale_factor=2)
    images = []
    for frame in frames:
        await page.set_content(draw(frame))
        await page.evaluate(SCROLL)
        png = await page.locator(".phone").screenshot(omit_background=True)
        image = Image.open(io.BytesIO(png)).convert("RGBA")
        images.append(image.resize((image.width * 3 // 4, image.height * 3 // 4), Image.LANCZOS))
    await page.close()
    # The loop starts on the finished chat, so a still preview shows it too.
    images, ms = images[-1:] + images[:-1], [f["ms"] for f in frames[-1:] + frames[:-1]]
    path = OUT / f"telegram-{name}.webp"
    images[0].save(path, "WEBP", save_all=True, append_images=images[1:], duration=ms, loop=0, quality=88, method=4)
    print(f"{path.name}: {len(images)} frames, {path.stat().st_size // 1024} KB")


async def main() -> None:
    bot.datetime = sender.datetime = Clock
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        sender.HEARTBEAT = Path(tmp) / "sender.heartbeat"
        found = await scenes()
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chrome")
        await asyncio.gather(*(render(browser, name, frames) for name, frames in found.items()))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
