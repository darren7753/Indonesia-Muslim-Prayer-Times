"""Record the dashboard's full-day animation for the README (docs/media/dashboard-day.webp).

    uv run --with playwright --with pillow python tools/make_dashboard_media.py

Opens the real page (docs/dashboard) in the installed Google Chrome with a demo
user, a fake Telegram and a clock that runs 24 hours in about half a minute,
slower around every change. Nothing touches the real database or Telegram.
"""

from __future__ import annotations

import asyncio
import io
import json
from datetime import datetime, time, timedelta

from make_readme_media import (
    BATTERY,
    CSS,
    HOME,
    NAMES,
    OFFICE,
    OFFICE_RULE,
    OUT,
    SIGNAL,
    TIMES,
    TODAY,
    WAKTU,
    WIB,
)
from PIL import Image
from playwright.async_api import async_playwright

PAGE = OUT.parent / "dashboard"
FPS = 20
START = 9.5 * 60  # minutes; the first frame is also the still preview
FAST, SLOW, SLOW_FOR = 75, 5, 1.1  # demo minutes per second, and seconds of slow motion after a change
WORKERS = 6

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


def payload() -> str:
    def place(wid: int) -> dict:
        area = ", ".join(NAMES[int(str(wid)[:n])] for n in (4, 2))
        days = {f"{TODAY.replace(day=d)}": list(zip(WAKTU, TIMES[wid, d].split())) for d in (21, 22)}
        return {"id": wid, "name": NAMES[wid], "area": area, "zone": "WIB", "offset": 420, "days": days}

    r = OFFICE_RULE
    rule = {"id": r.id, "place": OFFICE, "days": r.days, "start": f"{r.start:%H:%M}", "end": f"{r.end:%H:%M}"}
    return json.dumps({"home": HOME, "rules": [rule], "places": [place(HOME), place(OFFICE)]})


def timeline() -> list[list[float]]:
    """Minutes since midnight for every frame, split where nothing is moving."""
    def minutes(hhmm: str) -> int:
        return int(hhmm[:2]) * 60 + int(hhmm[3:])

    r = OFFICE_RULE
    start, end = r.start.hour * 60, r.end.hour * 60
    changes = {start, end, 1440}
    for day in (0, 1):
        for i in range(8):
            home, office = (minutes(TIMES[w, 21 + day].split()[i]) for w in (HOME, OFFICE))
            changes.add(day * 1440 + (office if start <= office < end else home))
    changes |= {1440 + start}

    parts, part, now, speed, since = [], [], START, FAST, 9.0
    while now < START + 1440:
        part.append(now)
        speed += ((SLOW if since < SLOW_FOR else FAST) - speed) * (1 if since == 0 else .25)
        after = now + speed / FPS
        hit = [c for c in changes if now < c <= after]
        now, since = (min(hit), 0.0) if hit else (after, since + 1 / FPS)
        if since > 1.6 and len(part) > 25:
            parts.append(part)
            part = []
    return [*parts, part] if part else parts


FRAME = f"""<!doctype html><meta charset="utf-8"><style>{CSS}
.close{{color:#007aff;font-size:17px;width:66px}}.dots{{color:#007aff;font-size:20px;letter-spacing:1px}}
iframe{{flex:1;width:100%;border:0}}</style>
<div class="phone"><div class="screen">
<div class="status"><span id="t"></span><span class="sb">{SIGNAL}{BATTERY}</span></div><div class="island"></div>
<div class="head"><div class="close">Close</div><div class="who"><b>Darren's Prayer Times</b><span>mini app</span></div>
<div class="side"><span class="dots">•••</span></div></div>
<iframe src="/dashboard/index.html"></iframe><div class="home"></div></div></div>"""


async def record(browser, part: list[float], queue: asyncio.Semaphore) -> list[Image.Image]:
    async with queue:
        page = await browser.new_page(viewport={"width": 420, "height": 880}, device_scale_factor=1.5)
        midnight = datetime.combine(TODAY, time(0), WIB)

        def ms(minute: float) -> float:
            return (midnight + timedelta(minutes=minute)).timestamp() * 1000

        async def serve(route) -> None:
            url = route.request.url
            if "telegram-web-app" in url:
                await route.fulfill(content_type="text/javascript", body="")
            elif url.endswith("/frame"):
                await route.fulfill(content_type="text/html", body=FRAME)
            else:
                await route.fulfill(path=PAGE / url.rsplit("/", 1)[1])

        await page.add_init_script(f"const DATA = {payload()}; {STUB}; setClock({ms(part[0])});")
        await page.route("**/*", serve)
        await page.goto("http://demo.localhost/frame")
        inner = page.frames[1]
        await inner.wait_for_selector(".place:not([hidden])")
        phone, images = page.locator(".phone"), []
        for minute in part:
            await inner.evaluate("([ms, dt]) => step(ms, dt)", [ms(minute), 1000 / FPS])
            clock = f"{int(minute // 60) % 24:02}:{int(minute % 60):02}"
            await page.evaluate("t => { document.getElementById('t').textContent = t; }", clock)
            image = Image.open(io.BytesIO(await phone.screenshot(omit_background=True))).convert("RGBA")
            if clock not in await inner.inner_text(".time"):
                raise RuntimeError(f"the page shows another time than {clock}")
            images.append(image.resize((390, 844), Image.LANCZOS))
        await page.close()
        return images


async def main() -> None:
    parts = timeline()
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chrome")
        queue = asyncio.Semaphore(WORKERS)
        recorded = await asyncio.gather(*(record(browser, part, queue) for part in parts))
        images = [image for part in recorded for image in part]
        await browser.close()
    path = OUT / "dashboard-day.webp"
    images[0].save(path, "WEBP", save_all=True, append_images=images[1:], duration=1000 // FPS, loop=0,
                   quality=70, method=2)
    print(f"{path.name}: {len(images)} frames, {len(images) / FPS:.0f} s, {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    asyncio.run(main())
