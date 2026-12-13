"""Reminder sender: a job that runs inside the bot every minute.

Each run:
  * prayer reminders: for every active chat, every schedule entry whose
    "30 minutes before" or "start" time fell in the last few minutes;
  * nightly schedule: tomorrow's times, once per chat, from 21:00 local time.

Every message is claimed in app.deliveries before it is sent, so a restart
never sends anything twice. If the bot was down, anything older than
GRACE_MINUTES is skipped rather than sent late.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import cache, partial
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg_pool import ConnectionPool
from telegram.constants import ParseMode
from telegram.error import Forbidden, RetryAfter, TelegramError
from telegram.ext import ContextTypes

from prayer_reminder import db
from prayer_reminder.messages import (
    NIGHTLY_SCHEDULE_HOUR,
    REMINDER_LEAD_MINUTES,
    format_plan,
    reminder_text,
)
from prayer_reminder.schedule import due_entries, plan_day

log = logging.getLogger("prayer_reminder.sender")

GRACE_MINUTES = 5
SEND_INTERVAL_SECONDS = 0.05  # stay far below Telegram's ~30 messages/second
# Touched after every successful run; deploy/healthcheck.sh alerts when it goes stale.
HEARTBEAT = Path("logs/sender.heartbeat")


async def send_due(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    pool: ConnectionPool = ctx.bot_data["pool"]
    reminders, nightly = await asyncio.to_thread(_load_due, pool, datetime.now(UTC))

    for r in reminders:
        await _deliver(ctx, pool, r["chat_id"], r["kind"], r["ref"], r["wilayah_id"], r["scheduled_for"], r["text"])

    for n in nightly:
        await _deliver(ctx, pool, n["chat_id"], "nightly_schedule", n["ref"], n["wilayah_id"],
                       n["scheduled_for"], n["text"])

    HEARTBEAT.parent.mkdir(exist_ok=True)
    HEARTBEAT.touch()


def _load_due(pool: ConnectionPool, now: datetime) -> tuple[list[dict], list[dict]]:
    """Everything that should go out now, with its message text."""
    with pool.connection() as conn:
        region = cache(partial(db.get_region, conn))
        times = cache(partial(db.times_for_day, conn))
        reminders, nightly = [], []

        for chat_id, home in db.active_subscriptions(conn):
            rules = db.list_rules(conn, chat_id)
            today = now.astimezone(ZoneInfo(region(home)["timezone"])).date()
            # Yesterday and tomorrow too: a "30 minutes before" can cross midnight.
            for d in (today - timedelta(days=1), today, today + timedelta(days=1)):
                plan = plan_day(d, home, rules, times)
                timezones = {w: region(w)["timezone"] for _, _, w in plan}
                for e in due_entries(d, plan, timezones, now, timedelta(minutes=REMINDER_LEAD_MINUTES),
                                     timedelta(minutes=GRACE_MINUTES)):
                    r = region(e["wilayah_id"])
                    text = reminder_text(e["kind"], e["waktu"], e["jam"], r["zona_kode"], r["nama"])
                    reminders.append({**e, "chat_id": chat_id, "text": text})

        for n in db.due_nightly(conn, NIGHTLY_SCHEDULE_HOUR):
            plan = plan_day(n["besok"], n["wilayah_id"], db.list_rules(conn, n["chat_id"]), times)
            if not plan:
                log.warning("no schedule for %s on %s; nightly message skipped", n["wilayah_id"], n["besok"])
                continue
            regions = {w: region(w) for _, _, w in plan}
            text = format_plan(n["besok"], plan, regions, title="🌙 <b>Tomorrow's schedule</b>")
            nightly.append({**n, "ref": n["besok"].isoformat(), "text": text})

    reminders.sort(key=lambda r: (r["scheduled_for"], r["chat_id"]))
    return reminders, nightly


def _db(pool: ConnectionPool, fn: Callable, *args) -> Awaitable:
    def run():
        with pool.connection() as conn:
            return fn(conn, *args)
    return asyncio.to_thread(run)


async def _deliver(ctx, pool, chat_id, kind, ref, wilayah_id, scheduled_for, text) -> None:
    delivery_id = await _db(pool, db.claim_delivery, chat_id, kind, ref, wilayah_id, scheduled_for)
    if delivery_id is None:
        return  # already sent, or being sent by another worker
    error = None
    try:
        try:
            await ctx.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
        except RetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            await ctx.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
    except Forbidden as exc:  # user blocked the bot or deleted the chat
        error = f"forbidden: {exc}"
        await _db(pool, db.unsubscribe_blocked, chat_id)
        log.info("chat %s blocked the bot; subscription deactivated", chat_id)
    except TelegramError as exc:
        error = f"{type(exc).__name__}: {exc}"
        log.error("send to %s failed: %s", chat_id, error)
    await _db(pool, db.finish_delivery, delivery_id, error)
    if error is None:
        log.info("sent %s to %s (scheduled %s)", kind, chat_id, scheduled_for)
    await asyncio.sleep(SEND_INTERVAL_SECONDS)
