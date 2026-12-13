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
from telegram import Bot
from telegram.error import Forbidden, TelegramError

from prayer_reminder import db

log = logging.getLogger("prayer_reminder.announce")

MAX_LENGTH = 4096  # Telegram's limit for one message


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
    sent = failed = skipped = 0
    with db.connect() as conn:
        async with Bot(token) as bot:
            for chat_id, wilayah_id in db.active_subscriptions(conn):
                delivery = db.claim_delivery(conn, chat_id, "announcement", ref, wilayah_id, datetime.now(UTC))
                if delivery is None:
                    skipped += 1
                    continue
                error = None
                try:
                    await bot.send_message(chat_id, text)
                except Forbidden as exc:
                    error = f"forbidden: {exc}"
                    db.unsubscribe_blocked(conn, chat_id)
                except TelegramError as exc:
                    error = f"{type(exc).__name__}: {exc}"
                    log.error("send to %s failed: %s", chat_id, error)
                db.finish_delivery(conn, delivery, error)
                sent, failed = sent + (error is None), failed + (error is not None)
                await asyncio.sleep(0.05)
    log.info("announcement %s: %d sent, %d failed, %d already had it", ref, sent, failed, skipped)
    return 1 if failed else 0
