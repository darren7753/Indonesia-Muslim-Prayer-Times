"""Reminder sender: a job that runs inside the bot every minute.

Each run:
  * location changes: when a /schedule window starts or ends;
  * prayer reminders: every schedule entry whose "30 minutes before" or "start"
    time fell in the last few minutes;
  * nightly schedule: tomorrow's times for each location, once per chat, from 21:00 local time.

Every message is claimed in app.deliveries before it is sent, so a restart
never sends anything twice. If the bot was down, anything older than
GRACE_MINUTES is skipped rather than sent late.

Messages go out in parallel, PER_SECOND of them. If Telegram still says "too many
requests", the bot's rate limiter waits and tries again. Subscribers, rules, regions
and times are kept in memory, so a normal minute reads almost nothing from the
database.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg_pool import ConnectionPool
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError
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
    AnyRule,
    due_change,
    due_entries,
    locations_for_day,
    next_entry,
    plan_day,
)

log = logging.getLogger("prayer_reminder.sender")

GRACE = timedelta(minutes=5)
QUIET_HOURS = (21, 5)  # location changes arrive without a sound, local time
PER_SECOND = 25  # Telegram allows about 30; the rest is for replies to users
BATCH = 5  # sent together, with one database call to claim them and one to finish
# Nightly schedules can wait a minute, reminders can't: a run stops adding
# nightly messages here and the next one continues.
PER_RUN = PER_SECOND * 45
KEEP_DAYS = 7  # app.deliveries
# Touched after every successful run; deploy/healthcheck.sh alerts when it goes stale.
HEARTBEAT = Path("logs/sender.heartbeat")


async def send_due(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    pool, data = ctx.bot_data["sender_pool"], ctx.bot_data["sender_data"]
    await send_all(ctx.bot, pool, await asyncio.to_thread(_load_due, pool, data, datetime.now(UTC)))
    HEARTBEAT.parent.mkdir(exist_ok=True)
    HEARTBEAT.touch()


async def clean_up(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    deleted = await _db(ctx.bot_data["sender_pool"], db.delete_old_deliveries, KEEP_DAYS)
    log.info("deleted %d delivery records older than %d days", deleted, KEEP_DAYS)


# ---------------- what is due ----------------


class SenderData:
    """What every run needs, kept in memory. Subscribers and rules are read again
    when one changes, and everything once an hour, which also picks up new times."""

    MAX_AGE = timedelta(hours=1)

    def __init__(self) -> None:
        self._loaded_at = datetime.min.replace(tzinfo=UTC)

    def refresh(self, conn, now: datetime) -> None:
        if now - self._loaded_at >= self.MAX_AGE:
            self._version, self._times, self.regions = None, {}, {}
        version = db.subscribers_version(conn)
        if version != self._version:
            rules = db.all_rules(conn)
            self.groups: dict[tuple[int, tuple[AnyRule, ...]], list[int]] = {}  # chats with the same schedule
            self.rules: dict[int, tuple[AnyRule, ...]] = {}
            for chat_id, home in db.active_subscriptions(conn):
                self.rules[chat_id] = tuple(rules.get(chat_id, ()))
                self.groups.setdefault((home, self.rules[chat_id]), []).append(chat_id)
            self._districts = {w for home, own in self.groups for w in (home, *(r.wilayah_id for r in own))}
            self._version = version
        if unknown := self._districts - self.regions.keys():
            self.regions |= db.get_regions(conn, list(unknown))
            if unknown := unknown - self.regions.keys():
                log.error("districts missing from gold.dm_wilayah: %s", sorted(unknown))
        if now - self._loaded_at >= self.MAX_AGE:
            self._loaded_at = now

    def load_times(self, conn, days: list[date]) -> None:
        missing = {w for w in self.regions for d in days if (w, d) not in self._times}
        if missing:
            self._times |= db.times_for_days(conn, list(missing), days)

    def times(self, wilayah_id: int, d: date) -> list[tuple[str, str]]:
        return self._times.get((wilayah_id, d), [])


def _load_due(pool: ConnectionPool, data: SenderData, now: datetime) -> list[dict]:
    """Everything that should go out now, with its text, most urgent first."""
    with pool.connection() as conn:
        data.refresh(conn, now)
        # Yesterday and tomorrow too: a "30 minutes before" can cross midnight.
        today = {now.astimezone(ZoneInfo(r["timezone"])).date() for r in data.regions.values()}
        data.load_times(conn, sorted({d + timedelta(days=i) for d in today for i in (-1, 0, 1)}))

        messages = []
        for (home, rules), chats in data.groups.items():
            if not data.regions.keys() >= {home, *(r.wilayah_id for r in rules)}:
                continue
            found = _due_for(data, home, rules, now)
            messages += [{**m, "chat_id": chat_id} for chat_id in chats for m in found]
        if messages:
            handled = db.handled_since(conn, now - GRACE)
            messages = [m for m in messages if (m["chat_id"], m["kind"], m["ref"]) not in handled]
        messages.sort(key=lambda m: (m["kind"] != "location_change", m["scheduled_for"], m["chat_id"]))

        room = max(PER_RUN - len(messages), 0)
        return messages + _nightly(data, db.due_nightly(conn, NIGHTLY_SCHEDULE_HOUR, room))


def _due_for(data: SenderData, home: int, rules: tuple[AnyRule, ...], now: datetime) -> list[dict]:
    """Location change and reminders for one home district and set of rules."""
    regions = {w: data.regions[w] for w in (home, *(r.wilayah_id for r in rules))}
    timezones = {w: r["timezone"] for w, r in regions.items()}
    today = now.astimezone(ZoneInfo(timezones[home])).date()
    plans = {d: plan_day(d, home, rules, data.times) for d in (today + timedelta(days=i) for i in (-1, 0, 1))}

    found = []
    for d, plan in plans.items():
        for e in due_entries(d, plan, timezones, now, timedelta(minutes=REMINDER_LEAD_MINUTES), GRACE):
            r = regions[e["wilayah_id"]]
            text = reminder_text(e["kind"], e["waktu"], e["jam"], r["zona_kode"], r["label"])
            found.append({**e, "text": text})
    change = due_change(home, rules, timezones, now, GRACE)
    if change:
        hour = change.at.astimezone(ZoneInfo(timezones[change.wilayah_id])).hour
        found.append({"kind": "location_change", "ref": change.at.isoformat(), "wilayah_id": change.wilayah_id,
                      "scheduled_for": change.at,
                      "text": location_change_text(change, next_entry(change.at, plans, timezones), regions),
                      "silent": hour >= QUIET_HOURS[0] or hour < QUIET_HOURS[1]})
    return found


def _nightly(data: SenderData, due: list[dict]) -> list[dict]:
    messages, missing = [], set()
    for n in due:
        home, d = n["wilayah_id"], n["besok"]
        locations = locations_for_day(d, home, data.rules.get(n["chat_id"], ()))
        by_district = {w: data.times(w, d) for w, _ in locations}
        missing |= {(w, d) for w, times in by_district.items() if not times}
        if by_district[locations[0][0]]:
            text = format_day(d, locations, by_district, data.regions, title="🌙 <b>Tomorrow's schedule</b>")
            messages.append({**n, "kind": "nightly_schedule", "ref": d.isoformat(), "text": text})
    for w, d in sorted(missing):
        log.warning("no schedule for %s on %s; left out of the nightly message", w, d)
    return messages


# ---------------- sending ----------------


def batches(messages: list[dict], size: int) -> Iterator[list[dict]]:
    """Groups to send at once, in order. A chat is in each group at most once, so
    its own messages also arrive in order."""
    while messages:
        batch, rest, chats = [], [], set()
        for m in messages:
            if len(batch) < size and m["chat_id"] not in chats:
                batch.append(m)
                chats.add(m["chat_id"])
            else:
                rest.append(m)
        yield batch
        messages = rest


async def send_all(bot: Bot, pool: ConnectionPool, messages: list[dict], per_second: int = PER_SECOND) -> Counter:
    """Claim and send the messages at an even pace. A batch doesn't wait for the
    previous one, so a slow reply from Telegram doesn't hold up the rest."""
    tasks = []
    for batch in batches(messages, BATCH):
        if tasks:
            await asyncio.sleep(BATCH / per_second)
        tasks.append(asyncio.create_task(_send_batch(bot, pool, batch)))
    return sum(await asyncio.gather(*tasks), Counter())


async def _send_batch(bot: Bot, pool: ConnectionPool, batch: list[dict]) -> Counter:
    try:
        claimed = await _db(pool, db.claim_deliveries, batch)
        mine = [m for m in batch if (m["chat_id"], m["kind"], m["ref"]) in claimed]
        if not mine:
            return Counter(skipped=len(batch))
        errors = await asyncio.gather(*(_send(bot, m) for m in mine))
        now = datetime.now(UTC)
        await _db(pool, db.finish_deliveries, [
            (claimed[m["chat_id"], m["kind"], m["ref"]], None if e else now, str(e) if e else None)
            for m, e in zip(mine, errors)])
        for m, e in zip(mine, errors):
            if isinstance(e, Forbidden):  # user blocked the bot or deleted the chat
                await _db(pool, db.unsubscribe_blocked, m["chat_id"])
                log.info("chat %s blocked the bot; subscription deactivated", m["chat_id"])
            elif e:
                log.error("send to %s failed: %s", m["chat_id"], e)
            else:
                log.info("sent %s to %s (scheduled %s)", m["kind"], m["chat_id"], m["scheduled_for"])
    except Exception:  # the database: the other batches still get their chance
        log.exception("a batch of %d messages failed", len(batch))
        return Counter(failed=len(batch))
    failed = sum(e is not None for e in errors)
    return Counter(sent=len(mine) - failed, failed=failed, skipped=len(batch) - len(mine))


async def _send(bot: Bot, m: dict) -> TelegramError | None:
    try:
        await bot.send_message(m["chat_id"], m["text"], parse_mode=m.get("parse_mode", ParseMode.HTML),
                               disable_notification=m.get("silent", False))
    except TelegramError as exc:
        return exc
    return None


def _db(pool: ConnectionPool, fn: Callable, *args) -> Awaitable:
    def run():
        with pool.connection() as conn:
            return fn(conn, *args)
    return asyncio.to_thread(run)
