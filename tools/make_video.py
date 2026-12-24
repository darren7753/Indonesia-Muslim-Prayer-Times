"""Make the README video: docs/media/demo.mp4 (with music) and demo-<id>.webp (silent, plays by itself).

    uv run --with playwright --with pillow --with numpy --with scipy python tools/make_video.py

One phone and a changing description: signing up, adding a location, a day of
reminders, and the dashboard. Every message and button comes from the bot's real code
(see demo_chat.py), and the end is the real page in docs/dashboard, both with Kemenag's
real times. Needs Google Chrome and ffmpeg; takes about two minutes. Options:

    --stills        only a few frames, into the folder it prints
    --story DIR     a 9:16 version for stories, with the description above the phone
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import demo_chat as chat
import make_music
from demo_chat import (
    BACK,
    BATTERY,
    CSS,
    HOME,
    MIC,
    NAMES,
    OFFICE,
    SIGNAL,
    TIMES,
    WAKTU,
    WIB,
    Clock,
)
from PIL import Image, ImageDraw
from playwright.async_api import async_playwright
from telegram import ReplyKeyboardMarkup

from prayer_reminder import bot, rules_bot, sender

ROOT = Path(__file__).resolve().parent.parent
MEDIA, DASHBOARD = ROOT / "docs" / "media", ROOT / "docs" / "dashboard"
FPS, WORKERS = 30, 6
SIZES = {"story": (1080, 1920), "feed": (1080, 1350)}
SUNDAY = datetime(2026, 12, 20, tzinfo=WIB)


class Story(chat.Demo):
    """Records what happens in the chat as timed events (t in ms)."""

    def __init__(self):
        super().__init__(None, [])
        self.t, self.events, self.shown, self.n = 0, [], None, 0

    def emit(self, kind, **kw):
        self.events.append({"t": round(self.t), "kind": kind, **kw})

    def say(self, title, sub="", clock=False):
        self.emit("say", title=title, sub=sub, clock=clock)

    def roll(self, ms):
        if self.shown != Clock.current:
            self.emit(
                "clock",
                to=(Clock.current - SUNDAY).total_seconds() / 60,
                ms=ms if self.shown else 0,
            )
            self.t += ms if self.shown else 0
            if self.shown and self.shown.date() != Clock.current.date():
                self.emit("day", text=f"{Clock.current:%B} {Clock.current.day}")
            self.shown = Clock.current

    def add(self, text, parse_mode=None, reply_markup=None, who="in"):
        self.roll(420)
        m = super().add(text, parse_mode, reply_markup, who)
        self.n += 1
        m["id"] = self.n
        self.emit(
            "msg",
            id=self.n,
            who=who,
            html=chat.as_shown(m["body"]),
            rows=[[b for b, _ in r] for r in m["rows"]],
            at=f"{m['at']:%H:%M}",
        )
        if isinstance(reply_markup, ReplyKeyboardMarkup):
            self.emit("keyboard", text=reply_markup.keyboard[0][0].text)
            self.t += 2300  # time to look at the welcome message
        return m

    def edited(self, **kw):
        m = self.chat[-1] = {**self.chat[-1], **kw}
        self.emit(
            "edit",
            id=m["id"],
            who="in",
            html=chat.as_shown(m["body"]),
            rows=[[b for b, _ in r] for r in m["rows"]],
            at=f"{m['at']:%H:%M}",
        )

    def update(self, data=None):
        u = super().update(data)

        async def edit_text(text, parse_mode=None, reply_markup=None):
            self.edited(
                text=text,
                body=text if parse_mode == "HTML" else chat.html.escape(text),
                rows=chat.rows_of(reply_markup),
            )
            if text.startswith("⏳"):
                self.t += 650

        async def edit_markup(reply_markup):
            self.edited(rows=chat.rows_of(reply_markup))

        q = u.callback_query
        return NS(
            message=u.message,
            effective_chat=u.effective_chat,
            callback_query=NS(
                data=data,
                answer=q.answer,
                edit_message_text=edit_text,
                edit_message_reply_markup=edit_markup,
                message=NS(text=self.chat[-1]["text"] if self.chat else ""),
            ),
        )

    async def tap(self, label, look=500):
        self.t += look
        text, data = next(
            b for row in self.chat[-1]["rows"] for b in row if label in b[0]
        )
        self.emit("tap", id=self.chat[-1]["id"], text=text)
        self.t += 520
        await bot.on_callback(self.update(data), self.ctx)

    async def until(self, day, h, m, hold):
        """Run the real sender for every minute up to this time; it must send something then."""
        end = SUNDAY + timedelta(days=day, hours=h, minutes=m)
        while Clock.current < end:
            Clock.current += timedelta(minutes=1)
            n = self.n
            await sender.send_due(self.ctx)
            assert (self.n - n) == (Clock.current == end), (
                f"unexpected message at {Clock.current}: {self.chat[-1]['text']}"
            )
        self.t += hold


async def story() -> tuple[list[dict], float, list[float], float]:
    s = Story()
    Clock.current = SUNDAY + timedelta(hours=20, minutes=48)
    s.roll(0)
    s.say("Never miss a prayer time", "A Telegram bot for all of Indonesia")
    s.t += 1400
    s.emit("press", what="start")
    s.t += 550
    s.emit("started")
    s.emit("day", text="December 20")
    s.add("/start", who="out")
    s.t += 450
    await bot.cmd_start(s.update(), s.ctx)
    s.say("Choose your district", "Any of the 7,284 in Indonesia")
    await s.tap("DKI Jakarta", 1180)
    await s.tap("Jakarta Utara", 750)
    await s.tap("Kelapa Gading", 750)
    s.emit("keyboard", text="")
    s.say("Done. You’re all set", "Official prayer times from Kemenag")
    s.t += 2000

    Clock.current += timedelta(minutes=2)
    s.roll(300)
    s.say(
        "Work somewhere else?",
        "Add a second place, for the days and hours you’re there",
    )
    s.emit("type", text="/schedule")
    s.t += 1000
    s.add("/schedule", who="out")
    s.t += 350
    await rules_bot.cmd_schedule(s.update(), s.ctx)
    await s.tap("Add a location", 800)
    for label in ("Banten", "Tangerang Selatan", "Serpong"):
        await s.tap(label, 480)
    s.say("Every week, or just once", "Your office, a sleepover or a vacation")
    await s.tap("Recurring", 1500)
    for label in (
        "Weekdays",
        "Next",
        "Office hours",
    ):
        await s.tap(label, 480)
    s.t += 1400

    s.say("Every night at 21:00", "Tomorrow’s times for each of your places")
    await s.until(0, 21, 0, 2400)
    s.say("30 minutes before each time", clock=True)
    await s.until(1, 3, 33, 1500)
    await s.until(1, 3, 43, 1000)
    s.say("And again when it starts", clock=True)
    await s.until(1, 4, 3, 1500)
    await s.until(1, 4, 13, 1400)
    s.say("Sunrise and Duha too", clock=True)
    for h, m in ((5, 3), (5, 32), (5, 33), (6, 2)):
        await s.until(1, h, m, 650)
    s.t += 200
    s.say("At work, it switches over", clock=True)
    await s.until(1, 8, 0, 2300)
    for h, m in ((11, 25), (11, 55), (14, 51), (15, 21)):
        await s.until(1, h, m, 700)
    s.say("Back home, it switches back", clock=True)
    await s.until(1, 17, 0, 2200)
    s.say("From Imsak to Isya, every day", clock=True)
    for h, m in ((17, 38), (18, 8), (18, 54), (19, 24)):
        await s.until(1, h, m, 700)
    await s.until(1, 21, 0, 900)

    s.say("Want to see it live?", "Open the dashboard")
    s.t += 1300
    s.emit("press", what="menu")
    s.t += 500
    s.emit("sheet")
    start = s.t
    frames = mini_frames()
    marks = {"live": 0.3, "day": None, "office": None, "home": None, "end": None}
    for i, minute in enumerate(frames):
        if marks["day"] is None and minute > 21 * 60 + 1440 + 10:
            marks["day"] = i / FPS
        if marks["office"] is None and minute >= 2 * 1440 + 480:
            marks["office"] = i / FPS
        if marks["home"] is None and minute >= 2 * 1440 + 17 * 60:
            marks["home"] = i / FPS
    for key, title, sub in (
        ("live", "A live countdown", "To the next prayer time"),
        ("day", "All 8 times on one clock", "Gold is the time left until the next one"),
        ("office", "It follows your day too", "Each place has its own tab"),
        ("home", "Try it on Telegram", "@darrens_prayer_times_bot"),
    ):
        s.t = start + marks[key] * 1000
        s.say(title, sub)
    s.t = start + len(frames) * 1000 / FPS
    return s.events, start, frames, s.t


def mini_frames():
    """Minutes since Sunday 00:00 for each dashboard frame: live, a fast day, live again."""

    def minutes(x):
        return int(x[:2]) * 60 + int(x[3:])

    big = {2 * 1440 + 480, 2 * 1440 + 1020}
    changes = {2 * 1440, *big}
    for i in range(8):
        h, o = (minutes(TIMES[w, 22].split()[i]) for w in (HOME, OFFICE))
        changes.add(2 * 1440 + (o if 480 <= o < 1020 else h))
    now = 1440 + 21 * 60 + 1 + 5 / 60
    out = [now := now + 1 / 60 / FPS for _ in range(int(3 * FPS))]
    speed, since, slow_for = 0, 9, 0.25
    while now < 2 * 1440 + 17 * 60 + 12:
        out.append(now)
        speed += ((5 if since < slow_for else 165) - speed) * (
            1 if since == 0 else 0.12
        )
        after = now + speed / FPS
        hit = [c for c in changes if now < c <= after]
        if hit:
            now, since = min(hit), 0
            slow_for = 1.2 if now in big else 0.25
        else:
            now, since = after, since + 1 / FPS
    return out + [now := now + 1 / 60 / FPS for _ in range(int(3.5 * FPS))]


# Replaces the clock, the data and Telegram in the dashboard page.
STUB = """
  let t = 0; const jobs = [];
  Date.now = () => t;
  window.setInterval = (job) => jobs.push(job);
  window.fetch = async () => new Response(JSON.stringify({...DATA, now: t}));
  window.Telegram = {WebApp: {initData: 'demo', colorScheme: 'light', onEvent() {}, ready() {}, expand() {}}};
  window.setClock = (ms) => { t = ms; };
  // Move the clock, then move every animation forward by exactly one frame.
  window.step = async (ms, dt) => {
    t = ms; jobs.forEach((job) => job());
    for (const a of document.getAnimations()) {
      const end = a.effect.getComputedTiming().endTime;
      a.pause();
      const to = a.effect.target.matches('.hand') ? end : (a.at ?? 0) + dt;
      if (to >= end) a.finish(); else a.currentTime = a.at = to;
    }
    await new Promise((done) => setTimeout(done));
    for (const a of document.getAnimations()) if (a.at === undefined) { a.pause(); a.currentTime = a.at = 0; }
  };
"""


def payload():
    def place(wid, days):
        return {
            "id": wid,
            "name": NAMES[wid],
            "area": ", ".join(NAMES[int(str(wid)[:n])] for n in (4, 2)),
            "zone": "WIB",
            "offset": 420,
            "days": {
                f"2026-12-{d}": list(zip(WAKTU, TIMES[wid, d].split())) for d in days
            },
        }

    rule = {
        "id": 1,
        "place": OFFICE,
        "days": [1, 2, 3, 4, 5],
        "start": "08:00",
        "end": "17:00",
    }
    return json.dumps(
        {
            "home": HOME,
            "rules": [rule],
            "places": [place(HOME, (20, 21, 22, 23)), place(OFFICE, (21, 22))],
        }
    )


PAGE_CSS = """
body{background:#0d4744;color:#fff;overflow:hidden;position:relative}
.say{position:absolute;text-wrap:balance}
.say h1{font-weight:700;letter-spacing:-.02em;line-height:1.08}
.say p{color:#a6dcd2;font-variant-numeric:tabular-nums;line-height:1.3}
.story .say{left:50px;right:50px;top:160px;text-align:center}.story h1{font-size:70px}.story p{font-size:38px;margin-top:18px}
.story .phone{left:212px;top:398px;transform:scale(1.68)}
.feed .say{left:672px;width:366px;top:0;height:1350px;display:flex;flex-direction:column;justify-content:center}
.feed h1{font-size:54px}.feed p{font-size:31px;margin-top:20px}
.feed .phone{left:45px;top:42px;transform:scale(1.5)}
.phone{position:absolute;transform-origin:0 0;color:#000}
.chat{display:block;padding:0}
.col{position:absolute;left:10px;right:10px;bottom:8px;display:flex;flex-direction:column;gap:6px}
.chat>:first-child{margin:0}.col>*{flex:none}
.bar{transition:none}.field.typed{color:#000}
.kbd{background:#d8dade;flex:none;overflow:hidden;position:relative;z-index:2}
.kbd div{margin:7px 8px;height:42px;border-radius:9px;background:#fff;display:grid;place-items:center;font-size:16px;box-shadow:0 1px 0 #a9acb1}
.startbar{position:absolute;left:0;right:0;bottom:0;height:80px;background:#f7f7f7;border-top:.5px solid rgba(0,0,0,.18);z-index:4;text-align:center;padding-top:15px;color:#007aff;font-size:18px;font-weight:500}
.home{z-index:9}
.startbar.pressed{background:#dfe0e4}.menu.pressed{background:#2679c4}
.group.kb{width:93%;max-width:93%}.btn{font-size:13.4px;padding:8px 2px}
.say p.handle{color:#fff;font-weight:600}
.finger{position:absolute;width:46px;height:46px;margin:-23px 0 0 -23px;border-radius:50%;background:rgba(20,24,32,.34);border:2px solid rgba(255,255,255,.85);z-index:20;pointer-events:none}
.sheet{position:absolute;left:0;right:0;top:50px;bottom:0;background:#efeff4;z-index:8;display:flex;flex-direction:column}
.sheet iframe{flex:1;width:100%;border:0}.close{color:#007aff;font-size:17px;width:66px}.dots{color:#007aff;font-size:20px;letter-spacing:1px}
"""

SCRIPT = """(() => {
  const $ = (q) => document.querySelector(q), EV = EVENTS;
  const clamp = (x) => Math.min(Math.max(x, 0), 1);
  const out = (x) => 1 - (1 - clamp(x)) ** 3, both = (x) => (x = clamp(x), x * x * (3 - 2 * x));
  const col = $('.col'), byId = {}, moves = [], pops = [];
  const now = {say: [], clock: {t: -1e9, from: 0, to: 0, ms: 0}, kb: {t: -1e9, from: 0, to: 0}};
  let k = 0, tap = null, typing = null, sheet = Infinity;
  const measure = (change, t) => { const a = col.offsetHeight; change(); if (a || t) moves.push([t, col.offsetHeight - a]); };
  const fill = (el, e) => {
    const ticks = e.who === 'out' ? '&nbsp;✓✓' : '';
    const bubble = `<div class="msg ${e.who}">${e.html}<span class="t">${e.at}${ticks}</span></div>`;
    el.className = e.who === 'out' ? 'wrap-out' : 'group' + (e.rows.length ? ' kb' : '');
    if (e.who === 'out') el.style.alignSelf = 'flex-end';
    el.innerHTML = bubble + e.rows.map((r) => '<div class="kr">' + r.map((b) => `<div class="btn"></div>`).join('') + '</div>').join('');
    el.querySelectorAll('.btn').forEach((b, i) => { b.textContent = e.rows.flat()[i]; });
  };
  // long names get a slightly smaller font instead of being cut off
  const fit = (el) => el.querySelectorAll('.btn').forEach((b) => { for (let px = 13.4; b.scrollWidth > b.clientWidth && px > 11; px -= .3) b.style.fontSize = px + 'px'; });
  const apply = (e) => {
    if (e.kind === 'say') now.say.push(e);
    if (e.kind === 'clock') now.clock = {t: e.t, from: now.clock.to, to: e.to, ms: e.ms};
    if (e.kind === 'day') measure(() => { const d = document.createElement('div'); d.className = 'day'; d.textContent = e.text; col.append(d); }, e.t);
    if (e.kind === 'msg') measure(() => { const el = byId[e.id] = document.createElement('div'); fill(el, e); col.append(el); pops.push([e.t, el]); typing = null; }, e.t), fit(byId[e.id]);
    if (e.kind === 'edit') { measure(() => fill(byId[e.id], e), e.t); fit(byId[e.id]); }
    if (e.kind === 'keyboard') { if (e.text) $('.kbd div').textContent = e.text; now.kb = {t: e.t, from: now.kb.to, to: e.text ? 88 : 0}; }
    if (e.kind === 'type') typing = e;
    if (e.kind === 'started') $('.startbar').hidden = true, $('.startbar').style.display = 'none';
    if (e.kind === 'tap') tap = {t: e.t, el: [...byId[e.id].querySelectorAll('.btn')].find((b) => b.textContent === e.text), cls: 'tap'};
    if (e.kind === 'press') tap = {t: e.t, el: $(e.what === 'start' ? '.startbar' : '.menu'), cls: 'pressed'};
    if (e.kind === 'sheet') sheet = e.t;
  };
  window.render = (t, minute) => {
    while (k < EV.length && EV[k].t <= t) apply(EV[k++]);
    const c = now.clock, m = Math.floor(minute ?? c.from + (c.to - c.from) * (c.ms ? both((t - c.t) / c.ms) : 1));
    const hhmm = [Math.floor(m / 60) % 24, m % 60].map((x) => String(x).padStart(2, '0')).join(':');
    $('#clock').textContent = hhmm;
    // description: the old one fades out, then the new one fades in
    const n = now.say.length, cur = now.say[n - 1], prev = now.say[n - 2], a = t - cur.t;
    const s = prev && a < 180 ? prev : cur, el = $('.say');
    const sub = s.clock ? ['Sunday', 'Monday', 'Tuesday'][Math.floor(m / 1440)] + ', ' + hhmm : s.sub;
    el.innerHTML = '<div><h1></h1><p></p></div>';
    el.querySelector('h1').textContent = s.title;
    el.querySelector('p').innerHTML = sub.replace(/_/g, '_<wbr>');
    el.querySelector('p').className = sub[0] === '@' ? 'handle' : '';
    const v = !prev ? 1 : a < 180 ? 1 - both(a / 180) : both((a - 180) / 260);
    el.style.opacity = v;
    // chat: new content pushes the rest up smoothly
    const shift = moves.reduce((sum, [at, by]) => sum + (t - at < 380 ? by * (1 - out((t - at) / 380)) : 0), 0);
    col.style.transform = `translateY(${shift}px)`;
    for (const [at, node] of pops) node.style.opacity = t - at < 260 ? both((t - at) / 260) : '';
    $('.kbd').style.height = now.kb.from + (now.kb.to - now.kb.from) * out((t - now.kb.t) / 300) + 'px';
    $('.bar').style.paddingBottom = 30 - 22 * parseFloat($('.kbd').style.height) / 88 + 'px';
    const typed = typing ? typing.text.slice(0, Math.ceil(typing.text.length * clamp((t - typing.t) / 750))) : '';
    $('.field').textContent = typed || 'Message'; $('.field').classList.toggle('typed', !!typed);
    // finger
    const f = $('.finger'), d = tap ? t - tap.t : 1e9;
    document.querySelectorAll('.tap,.pressed').forEach((x) => x.classList.remove('tap', 'pressed'));
    f.style.display = d < 620 ? '' : 'none';
    if (d < 620) {
      if (tap.el.isConnected) {
        const r = tap.el.getBoundingClientRect(), p = $('.phone').getBoundingClientRect(), z = p.width / 390;
        tap.x = (r.x + r.width / 2 - p.x) / z; tap.y = (r.y + Math.min(r.height / 2, 28 * z) - p.y) / z;
        if (d > 230) tap.el.classList.add(tap.cls);
      }
      f.style.left = tap.x + 'px'; f.style.top = tap.y + 'px';
      f.style.opacity = d < 480 ? both(d / 160) : 1 - both((d - 480) / 140);
      f.style.transform = `scale(${d < 230 ? 1.35 - .35 * both(d / 230) : d < 330 ? .86 : 1})`;
    }
    $('.sheet').style.transform = `translateY(${100 * (1 - out((t - sheet) / 480))}%)`;
    $('.sheet').style.visibility = t >= sheet ? '' : 'hidden';
    return document.querySelector('.stage').innerHTML;
  };
})();"""


def html_page(layout, events, with_mini):
    frame = '<iframe src="/dashboard/index.html"></iframe>' if with_mini else ""
    return f"""<!doctype html><meta charset="utf-8"><style>{CSS}{PAGE_CSS}</style><body class="{layout}"><div class="stage">
<div class="say"></div>
<div class="phone"><div class="screen">
<div class="status"><span id="clock"></span><span class="sb">{SIGNAL}{BATTERY}</span></div><div class="island"></div>
<div class="head"><div class="back">{BACK}Chats</div><div class="who"><b>{chat.BOT_NAME}</b><span>bot</span></div>
<div class="side"><div class="ava">DT</div></div></div>
<div class="chat"><div class="col"></div></div>
<div class="bar"><div class="menu">Dashboard</div><div class="field">Message</div><div class="mic">{MIC}</div></div>
<div class="kbd"><div></div></div><div class="startbar">START</div>
<div class="sheet"><div class="head"><div class="close">Close</div><div class="who"><b>{chat.BOT_NAME}</b><span>mini app</span></div>
<div class="side"><span class="dots">•••</span></div></div>{frame}</div>
<div class="home"></div></div><div class="finger" style="display:none"></div></div></div>
<script>{SCRIPT.replace("EVENTS;", json.dumps(events) + ";", 1)}</script>"""


async def open_page(browser, name, events, with_mini, first):
    w, h = SIZES[name]
    page = await browser.new_page(viewport={"width": w, "height": h})
    body = html_page(name, events, with_mini)

    async def serve(route):
        url = route.request.url
        if "telegram-web-app" in url:
            await route.fulfill(content_type="text/javascript", body="")
        elif url.endswith("/frame"):
            await route.fulfill(content_type="text/html", body=body)
        else:
            await route.fulfill(path=DASHBOARD / url.rsplit("/", 1)[1])

    page.on("pageerror", lambda e: print("PAGE ERROR", e))
    if with_mini:
        await page.add_init_script(
            f"const DATA = {payload()}; {STUB}; setClock({ms(first)});"
        )
    await page.route("**/*", serve)
    await page.goto("http://demo.localhost/frame")
    if with_mini:
        await page.frames[1].wait_for_selector(".place:not([hidden])", state="attached")
    return page


def ms(minute):
    return round((SUNDAY + timedelta(minutes=minute)).timestamp() * 1000)


async def shoot(browser, name, events, frames, tmp, gate, only=None):
    """frames: [(index, t, minute or None)] in order."""
    async with gate:
        with_mini = frames[0][2] is not None
        page = await open_page(browser, name, events, with_mini, frames[0][2])
        last = shot = None
        for i, t, minute in frames:
            if with_mini:
                await page.frames[1].evaluate(
                    "([a, b]) => step(a, b)", [ms(minute), 1000 / FPS]
                )
            sig = await page.evaluate("([t, m]) => render(t, m)", [t, minute])
            if only is not None and i not in only:
                continue
            if with_mini or sig != last or shot is None:
                shot = await page.screenshot(type="jpeg", quality=96)
                last = sig
            (tmp / f"{i:05}.jpg").write_bytes(shot)
        await page.close()


async def frames(name: str, tmp: Path, stills: bool) -> float:
    """Draw every frame into `tmp`. Returns the length in seconds."""
    bot.datetime = sender.datetime = Clock
    sender.HEARTBEAT = tmp / "sender.heartbeat"
    events, start, minutes, end = await story()
    n0 = round(start * FPS / 1000)
    plan = [(i, i * 1000 / FPS, None) for i in range(n0)]
    tail = [(n0 + j, start + j * 1000 / FPS, m) for j, m in enumerate(minutes)]
    only = set(range(20, n0 + len(tail), FPS * 2)) if stills else None
    gate, size = asyncio.Semaphore(WORKERS), -(-len(plan) // 5)
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chrome")
        await asyncio.gather(
            *(
                shoot(browser, name, events, part, tmp, gate, only)
                for part in [
                    tail,
                    *(plan[i : i + size] for i in range(0, len(plan), size)),
                ]
            )
        )
        await browser.close()
    return end / 1000


def mp4(tmp: Path, music: Path, out: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-framerate",
            str(FPS),
            "-i",
            tmp / "%05d.jpg",
            "-i",
            music,
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "23",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-af",
            "volume=-2.2dB",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-shortest",
            "-movflags",
            "+faststart",
            out,
        ],
        check=True,
    )


def webp(tmp: Path, out: Path, w: int = 864, h: int = 1080, fps: int = 12, radius: int = 38) -> None:
    """The silent version for the README; identical frames in a row are stored once.

    GitHub removes styling, so the rounded corners are cut out of the picture itself."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-framerate", str(FPS), "-i", tmp / "%05d.jpg",
                          "-vf", f"fps={fps},scale={w}:{h}:flags=lanczos", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    corners = Image.new("L", (w * 4, h * 4))
    ImageDraw.Draw(corners).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius * 4, fill=255)
    corners = corners.resize((w, h), Image.LANCZOS)
    images, shown, last = [], [], None
    for i in range(0, len(raw), w * h * 3):
        frame = raw[i:i + w * h * 3]
        if frame == last:
            shown[-1] += 1
        else:
            image = Image.frombytes("RGB", (w, h), frame)
            image.putalpha(corners)
            images.append(image)
            shown.append(1)
            last = frame
    images[0].save(out, save_all=True, append_images=images[1:], duration=[round(n * 1000 / fps) for n in shown],
                   loop=0, quality=65, method=3, kmax=60)


def publish(preview: Path) -> str:
    """Put the preview in docs/media under a name made from its content, and point the README to it.

    GitHub keeps showing its saved copy of a picture while the name stays the same."""
    data, readme = preview.read_bytes(), ROOT / "README.md"
    name = f"demo-{hashlib.md5(data).hexdigest()[:6]}.webp"
    text, n = re.subn(r"docs/media/demo[-\w]*\.webp", f"docs/media/{name}", readme.read_text())
    if n != 1:
        raise RuntimeError(f"expected one preview in the README, found {n}")
    for old in MEDIA.glob("demo*.webp"):
        old.unlink()
    (MEDIA / name).write_bytes(data)
    readme.write_text(text)
    return f"{name}: {len(data) // 1024} KB"


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the README video.")
    parser.add_argument("--stills", action="store_true")
    parser.add_argument("--story", type=Path, metavar="DIR")
    args = parser.parse_args()
    name = "story" if args.story else "feed"
    if args.stills:
        folder = Path(tempfile.mkdtemp(prefix="video-"))
        asyncio.run(frames(name, folder, True))
        print(folder)
        return
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        length = asyncio.run(frames(name, tmp, False))
        make_music.write(tmp / "music.wav")
        out = (args.story or MEDIA) / ("demo-story.mp4" if args.story else "demo.mp4")
        mp4(tmp, tmp / "music.wav", out)
        print(f"{out.name}: {length:.0f} s, {out.stat().st_size // 1024} KB")
        if not args.story:
            webp(tmp, tmp / "demo.webp")
            print(publish(tmp / "demo.webp"))


if __name__ == "__main__":
    main()
