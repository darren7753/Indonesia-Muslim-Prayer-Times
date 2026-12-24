"""Send a release note to subscribers.

Without --send it goes only to ALERT_CHAT_ID as a preview. With --send it goes
to every active subscriber. Each send is recorded in app.deliveries under the
file's name, so running it again only reaches people who haven't had it.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv
from psycopg_pool import ConnectionPool
from telegram import Bot
from telegram.ext import AIORateLimiter, ExtBot

from prayer_reminder import db
from prayer_reminder.sender import send_all

log = logging.getLogger("prayer_reminder.announce")

MAX_LENGTH = 4096  # Telegram's limit for one message
PER_SECOND = 4  # slow on purpose: the bot may be sending reminders at the same time


def run(path: str, send: bool) -> int:
    load_dotenv()
    file = Path(path)
    text = file.read_text().strip()
    if not text or len(text) > MAX_LENGTH:
        raise SystemExit(f"the message must be 1–{MAX_LENGTH} characters, this one is {len(text)}")
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set")
    if send:
        return asyncio.run(_send_all(token, file.stem, text))
    chat = os.environ.get("ALERT_CHAT_ID")
    if not chat:
        raise SystemExit("ALERT_CHAT_ID is not set; it receives the preview")
    return asyncio.run(_preview(token, int(chat), text))


async def _preview(token: str, chat_id: int, text: str) -> int:
    async with Bot(token) as bot:
        await bot.send_message(chat_id, text)
    log.info("preview sent to %s; add --send to send it to all subscribers", chat_id)
    return 0


async def _send_all(token: str, ref: str, text: str) -> int:
    with ConnectionPool(db.database_url(), min_size=1, max_size=2) as pool:
        with pool.connection() as conn:
            subscribers = db.active_subscriptions(conn)
        now = datetime.now(UTC)
        messages = [{"chat_id": chat_id, "kind": "announcement", "ref": ref, "wilayah_id": wilayah_id,
                     "scheduled_for": now, "text": text, "parse_mode": None} for chat_id, wilayah_id in subscribers]
        async with ExtBot(token, rate_limiter=AIORateLimiter(max_retries=3)) as bot:
            result = await send_all(bot, pool, messages, PER_SECOND)
    log.info("announcement %s: %d sent, %d failed, %d already had it", ref, result["sent"], result["failed"],
             result["skipped"])
    return 1 if result["failed"] else 0
