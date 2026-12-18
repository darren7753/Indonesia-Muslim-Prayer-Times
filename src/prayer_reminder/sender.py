"""Reminder sender: a job that runs inside the bot every minute.

Each run:
  * prayer reminders: for every active chat, every schedule entry whose
    "30 minutes before" or "start" time fell in the last few minutes;
  * location changes: when a /schedule window starts or ends;
  * nightly schedule: tomorrow's times for each location, once per chat, from 21:00 local time.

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
    format_day,
    location_change_text,
    reminder_text,
)
from prayer_reminder.schedule import (
    due_change,
    due_entries,
    locations_for_day,
    next_entry,
    plan_day,
)

log = logging.getLogger("prayer_reminder.sender")

GRACE_MINUTES = 5
QUIET_HOURS = (21, 5)  # location changes arrive without a sound, local time
SEND_INTERVAL_SECONDS = 0.05  # stay far below Telegram's ~30 messages/second
# Touched after every successful run; deploy/healthcheck.sh alerts when it goes stale.
HEARTBEAT = Path("logs/sender.heartbeat")


async def send_due(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    pool: ConnectionPool = ctx.bot_data["pool"]
    changes, reminders, nightly = await asyncio.to_thread(_load_due, pool, datetime.now(UTC))

    for c in changes:
        await _deliver(ctx, pool, c["chat_id"], "location_change", c["ref"], c["wilayah_id"],
                       c["scheduled_for"], c["text"], silent=c["silent"])

    for r in reminders:
        await _deliver(ctx, pool, r["chat_id"], r["kind"], r["ref"], r["wilayah_id"], r["scheduled_for"], r["text"])

    for n in nightly:
        await _deliver(ctx, pool, n["chat_id"], "nightly_schedule", n["ref"], n["wilayah_id"],
                       n["scheduled_for"], n["text"])

    HEARTBEAT.parent.mkdir(exist_ok=True)
    HEARTBEAT.touch()


def _load_due(pool: ConnectionPool, now: datetime) -> tuple[list[dict], list[dict], list[dict]]:
    """Everything that should go out now, with its message text."""
    with pool.connection() as conn:
        region = cache(partial(db.get_region, conn))
        times = cache(partial(db.times_for_day, conn))
        changes, reminders, nightly = [], [], []
        grace = timedelta(minutes=GRACE_MINUTES)

        for chat_id, home in db.active_subscriptions(conn):
            rules = db.list_rules(conn, chat_id)
            today = now.astimezone(ZoneInfo(region(home)["timezone"])).date()
            # Yesterday and tomorrow too: a "30 minutes before" can cross midnight.
            days = (today - timedelta(days=1), today, today + timedelta(days=1))
            plans = {d: plan_day(d, home, rules, times) for d in days}
            timezones = {w: region(w)["timezone"] for w in {home, *(r.wilayah_id for r in rules)}}
            for d, plan in plans.items():
                for e in due_entries(d, plan, timezones, now, timedelta(minutes=REMINDER_LEAD_MINUTES),
                                     grace):
                    r = region(e["wilayah_id"])
                    text = reminder_text(e["kind"], e["waktu"], e["jam"], r["zona_kode"], r["label"])
                    reminders.append({**e, "chat_id": chat_id, "text": text})

            change = due_change(home, rules, timezones, now, grace)
            if change:
                text = location_change_text(change, next_entry(change.at, plans, timezones),
                                            {w: region(w) for w in timezones})
                hour = change.at.astimezone(ZoneInfo(timezones[change.wilayah_id])).hour
                changes.append({"chat_id": chat_id, "ref": change.at.isoformat(), "wilayah_id": change.wilayah_id,
                                "scheduled_for": change.at, "text": text,
                                "silent": hour >= QUIET_HOURS[0] or hour < QUIET_HOURS[1]})

        for n in db.due_nightly(conn, NIGHTLY_SCHEDULE_HOUR):
            locations = locations_for_day(n["besok"], n["wilayah_id"], db.list_rules(conn, n["chat_id"]))
            by_district = {w: times(w, n["besok"]) for w, _ in locations}
            if not by_district[n["wilayah_id"]]:
                log.warning("no schedule for %s on %s; nightly message skipped", n["wilayah_id"], n["besok"])
                continue
            for w in (w for w, found in by_district.items() if not found):
                log.warning("no schedule for %s on %s; left out of the nightly message", w, n["besok"])
            text = format_day(n["besok"], locations, by_district, {w: region(w) for w in by_district},
                              title="🌙 <b>Tomorrow's schedule</b>")
            nightly.append({**n, "ref": n["besok"].isoformat(), "text": text})

    reminders.sort(key=lambda r: (r["scheduled_for"], r["chat_id"]))
    return changes, reminders, nightly


def _db(pool: ConnectionPool, fn: Callable, *args) -> Awaitable:
    def run():
        with pool.connection() as conn:
            return fn(conn, *args)
    return asyncio.to_thread(run)


async def _deliver(ctx, pool, chat_id, kind, ref, wilayah_id, scheduled_for, text, silent=False) -> None:
    delivery_id = await _db(pool, db.claim_delivery, chat_id, kind, ref, wilayah_id, scheduled_for)
    if delivery_id is None:
        return  # already sent, or being sent by another worker
    error = None
    try:
        try:
            await ctx.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, disable_notification=silent)
        except RetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            await ctx.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, disable_notification=silent)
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
