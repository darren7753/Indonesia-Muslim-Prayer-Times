"""Load test: the real bot with many fake users. Takes one to two minutes.

    uv run --with pgserver --with aiohttp python tools/load_test.py --users 1000

Runs the real bot process against a temporary local Postgres (with the delay of
the real one) and a fake Telegram that is as slow and as strict as the real one.
Everyone's reminder is due in the same minute, while other people sign up and
send commands. Nothing touches the real database, Telegram or Kemenag.

    --restart   stop the bot in the middle of sending and start it again
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import resource
import signal
import statistics
import subprocess
import sys
import tempfile
import time as clock
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

DB_DELAY = 0.008  # seconds each way: 16 ms per query, measured on the VPS
WIB = ZoneInfo("Asia/Jakarta")
WAKTU = ("Imsak", "Subuh", "Terbit", "Duha", "Dzuhur", "Ashar", "Maghrib", "Isya")
NEW = 10_000_000  # chat ids of people who sign up during the test
ASKING = 20_000_000  # chat ids of people who send /today during the test


# ---------------- the bot process ----------------


def run_bot(telegram: str) -> None:
    """The real bot, pointed at the fake Telegram and a fake Kemenag."""
    from types import SimpleNamespace

    from telegram.ext import ApplicationBuilder

    from prayer_reminder import bot

    class Kemenag:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def monthly(self, _wilayah_id, bulan):
            clock.sleep(1.2)
            days = [{"tanggal": f"{bulan}-{d:02}", "waktu": [{"nama": w, "jam": "00:01"} for w in WAKTU]}
                    for d in range(1, 32)]
            return SimpleNamespace(url="fake", payload={"data": {"hari": days}})

    async def no_build(_self):
        pass

    bot.ApplicationBuilder = lambda: ApplicationBuilder().base_url(telegram)
    bot.KemenagClient = Kemenag
    bot.DbtRefresher._build = no_build
    bot.logging.basicConfig(level="WARNING")
    bot.run()
    used = resource.getrusage(resource.RUSAGE_SELF)
    print(json.dumps({"cpu": used.ru_utime + used.ru_stime, "peak": used.ru_maxrss}), flush=True)


# ---------------- fakes ----------------


class Telegram:
    def __init__(self) -> None:
        self.sent: list[tuple[float, int, str]] = []
        self.recent: list[float] = []
        self.refused = 0
        self.updates: asyncio.Queue = asyncio.Queue()
        self.n = 0

    async def handle(self, request):
        from aiohttp import web

        method = request.path.rsplit("/", 1)[1]
        body = dict(await request.post())
        result: object = True
        if method == "getMe":
            result = {"id": 1, "is_bot": True, "first_name": "Load", "username": "load_bot"}
        elif method == "getUpdates":
            result = []
            try:
                result.append(await asyncio.wait_for(self.updates.get(), 1))
                while not self.updates.empty():
                    result.append(self.updates.get_nowait())
            except TimeoutError:
                pass
        elif method in ("sendMessage", "editMessageText"):
            now = clock.time()
            self.recent = [t for t in self.recent if t > now - 1]
            if len(self.recent) >= 30:
                self.refused += 1
                return web.json_response({"ok": False, "error_code": 429, "description": "Too Many Requests",
                                          "parameters": {"retry_after": 3}}, status=429)
            self.recent.append(now)
            await asyncio.sleep(random.uniform(.2, .6))  # measured: about 0.4 s
            self.sent.append((clock.time(), int(body["chat_id"]), body["text"]))
            result = {"message_id": len(self.sent), "date": int(now), "text": body["text"],
                      "chat": {"id": int(body["chat_id"]), "type": "private"}}
        return web.json_response({"ok": True, "result": result})

    def _update(self, **content) -> None:
        self.n += 1
        self.updates.put_nowait({"update_id": self.n, **content})

    def command(self, chat_id: int, text: str) -> None:
        self._update(message=self._message(chat_id, text) | {
            "entities": [{"type": "bot_command", "offset": 0, "length": len(text)}]})

    def tap(self, chat_id: int, data: str) -> None:
        self._update(callback_query={"id": str(self.n), "chat_instance": "1", "data": data,
                                     "from": {"id": chat_id, "is_bot": False, "first_name": "x"},
                                     "message": self._message(chat_id, "Choose a district:")})

    @staticmethod
    def _message(chat_id: int, text: str) -> dict:
        return {"message_id": 1, "date": int(clock.time()), "text": text,
                "chat": {"id": chat_id, "type": "private"}, "from": {"id": chat_id, "is_bot": False, "first_name": "x"}}


async def slow_proxy(socket: str) -> int:
    """TCP port that forwards to the local Postgres with the real one's delay."""
    async def forward(reader, writer):
        loop, queue = asyncio.get_running_loop(), asyncio.Queue()

        async def write():
            while (item := await queue.get()) is not None:
                await asyncio.sleep(max(item[0] - loop.time(), 0))
                writer.write(item[1])
            writer.close()
        task = asyncio.create_task(write())
        try:
            while data := await reader.read(65536):
                queue.put_nowait((loop.time() + DB_DELAY, data))
        except ConnectionError:
            pass
        queue.put_nowait(None)
        await task

    async def connected(reader, writer):
        up_reader, up_writer = await asyncio.open_unix_connection(socket)
        await asyncio.gather(forward(reader, up_writer), forward(up_reader, writer), return_exceptions=True)
    server = await asyncio.start_server(connected, "127.0.0.1", 0)
    return server.sockets[0].getsockname()[1]


def fill(conn, users: int, districts: int, extra: int, due: datetime) -> None:
    """Fake districts and subscribers; everyone's Dzuhur starts at `due`."""
    from prayer_reminder import db

    db.init_schema(conn)
    conn.execute("""
        create schema if not exists gold;
        create table gold.dm_wilayah (wilayah_id int primary key, level text, nama text, label text, kabupaten_id int,
            provinsi_id int, zona_kode text, timezone text, lat float, lng float);
        create table gold.dm_jadwal_salat (wilayah_id int, tanggal date, waktu text, urutan smallint, jam time);
        create index on gold.dm_jadwal_salat (wilayah_id, tanggal)""")
    conn.execute("""insert into gold.dm_wilayah
        select i, 'kecamatan', 'District ' || i, 'District ' || i || ', City, Province', 1, 1, 'WIB', 'Asia/Jakarta',
               -6, 106 from generate_series(1, %s) i""", (districts + extra,))
    # Only Dzuhur is near `due`; the others are hours away.
    others = [(due + timedelta(hours=h)).strftime("%H:%M") for h in (2, 3, 4, 5, 7, 8, 9)]
    jam = [*others[:4], due.strftime("%H:%M"), *others[4:]]
    conn.execute("""insert into gold.dm_jadwal_salat
        select w, d::date, x.waktu, x.n, x.jam::time from generate_series(1, %s) w,
               generate_series(%s::date, %s::date, interval '1 day') d,
               unnest(%s::text[], %s::text[]) with ordinality as x(waktu, jam, n)""",
                 (districts, due.date() - timedelta(days=1), due.date() + timedelta(days=2), list(WAKTU), jam))
    conn.execute("insert into app.subscriptions (chat_id, wilayah_id) select i, 1 + i %% %s from generate_series(1, %s) i",
                 (districts, users))
    conn.execute("insert into app.subscriptions (chat_id, wilayah_id) select %s + i, 1 from generate_series(1, 40) i",
                 (ASKING,))
    # One in ten has an all-day rule for another district, with the same times.
    conn.execute("""insert into app.schedule_rules (chat_id, wilayah_id, days, start_time, end_time)
        select i, 1 + (i + 1) %% %s, '{1,2,3,4,5,6,7}', '00:00', '00:00' from generate_series(1, %s, 10) i""",
                 (districts, users))
    conn.commit()


# ---------------- the test ----------------


def read_lines(path: str) -> list[str]:
    with open(path) as f:
        return f.read().strip().splitlines()


async def main(args) -> int:
    import pgserver
    import psycopg
    from aiohttp import web

    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        server = pgserver.get_server(f"{tmp}/pg")
        port = await slow_proxy(f"{tmp}/pg/.s.PGSQL.5432")
        conn = psycopg.connect(server.get_uri(), autocommit=False)

        fake, app = Telegram(), web.Application()
        app.router.add_post("/bot{token}/{method}", fake.handle)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        telegram = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/bot"

        # The first full minute that leaves the bot 12 seconds to start.
        due = (datetime.now(WIB) + timedelta(seconds=72)).replace(second=0, microsecond=0)
        await asyncio.to_thread(fill, conn, args.users, args.districts, args.signups, due)
        env = {**os.environ, "DATABASE_URL": f"postgresql://postgres@127.0.0.1:{port}/postgres",
               "TELEGRAM_BOT_TOKEN": "1:load", "PYTHONUNBUFFERED": "1"}

        def start():
            return subprocess.Popen([sys.executable, os.path.abspath(__file__), "--bot", telegram], cwd=tmp, env=env,
                                    stdout=subprocess.PIPE, stderr=open(f"{tmp}/bot.log", "a"))
        process = start()
        await asyncio.sleep(due.timestamp() + 2 - clock.time())
        asked, joined = {}, {}
        for i in range(args.signups):  # everyone picks a district nobody has yet
            joined[NEW + i] = clock.time()
            fake.tap(NEW + i, f"S:{args.districts + 1 + i}")
        restarted = False
        users = range(1, args.users + 1)
        for tick in range(args.max_seconds):
            if tick % 2 == 0 and len(asked) < 40:
                chat = ASKING + 1 + len(asked)
                asked[chat] = clock.time()
                fake.command(chat, "/today")
            await asyncio.sleep(1)
            got = {c for _t, c, text in fake.sent if c in users}
            if args.restart and not restarted and len(got) >= args.users / 3:
                process.send_signal(signal.SIGTERM)
                await asyncio.to_thread(process.wait)
                process, restarted = start(), True
            if len(got) == args.users and all(
                    any(c == n and "saved" in x for _t, c, x in fake.sent) for n in joined):
                break
        await asyncio.sleep(3)
        process.send_signal(signal.SIGTERM)
        out, _ = await asyncio.to_thread(process.communicate)
        used = json.loads(out.splitlines()[-1])

        reminders = [(t, c) for t, c, _text in fake.sent if c in users]
        late = [t - due.timestamp() for t, _c in reminders]
        per_second = Counter(int(t) for t, _c, _text in fake.sent)
        replies = [min((t for t, c, x in fake.sent if c == chat and "District 1" in x and t > at), default=None)
                   for chat, at in asked.items()]
        waits = [t - at for t, at in zip(replies, asked.values()) if t]
        signups = [min((t for t, c, x in fake.sent if c == chat and "saved" in x), default=None) for chat in joined]
        signup_waits = [t - at for t, at in zip(signups, joined.values()) if t]
        copies = Counter(c for _t, c in reminders)
        status = conn.execute("select status, count(*) from app.deliveries group by 1").fetchall()
        errors = read_lines(f"{tmp}/bot.log")

        print(f"{args.users} users in {args.districts} districts, everyone due at {due:%H:%M}"
              f"{', restarted while sending' if restarted else ''}")
        print(f"  reminders     {len(copies)} people got one, {args.users - len(copies)} missing, "
              f"{sum(n > 1 for n in copies.values())} got it twice")
        print(f"  arrival       half within {statistics.median(late):.0f} s, the last after {max(late):.0f} s")
        print(f"  speed         at most {max(per_second.values())} messages in a second, {fake.refused} refused by Telegram")
        print(f"  /today        {len(waits)}/{len(asked)} answered, usually in {statistics.median(waits):.1f} s, "
              f"slowest {max(waits):.1f} s")
        if joined:
            print(f"  sign-ups      {len(signup_waits)}/{len(joined)} finished, the last after {max(signup_waits):.0f} s")
        print(f"  bot process   {used['cpu']:.1f} s of CPU, {used['peak'] / (1 << 20 if sys.platform == 'darwin' else 1 << 10):.0f} MB")
        print(f"  database      {dict(status)}")
        print(f"  log           {len(errors)} lines", *errors[-args.log:], sep="\n    " if errors and args.log else "")
        conn.close()
        await runner.cleanup()
        server.cleanup()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=1000)
    parser.add_argument("--districts", type=int, default=100)
    parser.add_argument("--signups", type=int, default=10)
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--max-seconds", type=int, default=100)
    parser.add_argument("--log", type=int, default=0, help="show the last lines of the bot's log")
    parser.add_argument("--bot", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.bot:
        run_bot(options.bot)
    else:
        sys.exit(asyncio.run(main(options)))
