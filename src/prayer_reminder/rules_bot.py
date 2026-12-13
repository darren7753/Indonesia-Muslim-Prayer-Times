"""/schedule: the button flow for extra locations by day and time.

Callback data: A = add a location, X:<rule_id> = remove, RL:/RS: = the region
picker for a rule, D:<day|wd|we|all|done> = days, T:<HHMM-HHMM|type> = time.
The half-built rule lives in chat_data, so it is lost if the bot restarts.
"""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from prayer_reminder import db
from prayer_reminder.messages import format_rules, outside_rules_note
from prayer_reminder.schedule import (
    DAY_NAMES,
    Rule,
    days_text,
    parse_range,
    window_text,
)

log = logging.getLogger("prayer_reminder.rules")

MAX_RULES = 10
EXPIRED = "That setup expired. Send /schedule to start again."
PRESETS = (("All day", "0000-0000"), ("Office hours 08:00–17:00", "0800-1700"),
           ("Daytime 06:00–18:00", "0600-1800"), ("Evening and night 18:00–06:00", "1800-0600"))


def overview_keyboard(rules: list[Rule], labels: dict[int, str]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(f"🗑 Remove {i}. {labels[r.wilayah_id].split(',')[0]}", callback_data=f"X:{r.id}")]
            for i, r in enumerate(rules, 1)]
    if len(rules) < MAX_RULES:
        rows.append([InlineKeyboardButton("➕ Add a location", callback_data="A")])
    return InlineKeyboardMarkup(rows)


def days_keyboard(days: set[int]) -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(f"{'✅ ' if i in days else ''}{n}", callback_data=f"D:{i}")
               for i, n in enumerate(DAY_NAMES, 1)]
    return InlineKeyboardMarkup([
        buttons[:4],
        buttons[4:],
        [InlineKeyboardButton("Weekdays", callback_data="D:wd"),
         InlineKeyboardButton("Weekend", callback_data="D:we"),
         InlineKeyboardButton("Every day", callback_data="D:all")],
        [InlineKeyboardButton("Next ›", callback_data="D:done")],
    ])


def time_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(label, callback_data=f"T:{value}")] for label, value in PRESETS]
    rows.append([InlineKeyboardButton("✏️ Type my own range", callback_data="T:type")])
    return InlineKeyboardMarkup(rows)


def toggle_days(days: set[int], choice: str) -> set[int]:
    groups = {"wd": {1, 2, 3, 4, 5}, "we": {6, 7}, "all": {1, 2, 3, 4, 5, 6, 7}}
    return groups[choice] if choice in groups else days ^ {int(choice)}


def _overview(pool, chat_id: int) -> tuple[str, InlineKeyboardMarkup] | None:
    with pool.connection() as conn:
        sub = db.get_subscription(conn, chat_id)
        if not sub or not sub[1]:
            return None
        rules = db.list_rules(conn, chat_id)
        labels = {w: db.get_region(conn, w)["label"] for w in {sub[0], *(r.wilayah_id for r in rules)}}
    return format_rules(labels[sub[0]], rules, labels), overview_keyboard(rules, labels)


async def cmd_schedule(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ctx.chat_data.pop("draft", None)
    result = await asyncio.to_thread(_overview, ctx.bot_data["pool"], update.effective_chat.id)
    if result is None:
        await update.message.reply_text("Choose your home district first with /location.")
        return
    await update.message.reply_html(result[0], reply_markup=result[1])


async def remove(update: Update, ctx: ContextTypes.DEFAULT_TYPE, rule_id: int) -> None:
    chat_id, pool = update.effective_chat.id, ctx.bot_data["pool"]

    def q():
        with pool.connection() as conn:
            db.remove_rule(conn, chat_id, rule_id)
        return _overview(pool, chat_id)
    result = await asyncio.to_thread(q)
    if result:
        await update.callback_query.edit_message_text(result[0], parse_mode=ParseMode.HTML, reply_markup=result[1])


async def district_chosen(update: Update, ctx: ContextTypes.DEFAULT_TYPE, wilayah_id: int) -> None:
    def q():
        with ctx.bot_data["pool"].connection() as conn:
            return db.get_region(conn, wilayah_id)
    region = await asyncio.to_thread(q)
    if region is None or region["level"] != "kecamatan":
        await update.callback_query.edit_message_text("Sorry, I don't recognise that district. Send /schedule.")
        return
    ctx.chat_data["draft"] = {"wilayah_id": wilayah_id, "label": region["label"], "days": set()}
    await update.callback_query.edit_message_text(
        f"On which days are you in {region['label']}? Tap to select, then Next.", reply_markup=days_keyboard(set()))


async def days_chosen(update: Update, ctx: ContextTypes.DEFAULT_TYPE, choice: str) -> None:
    query, draft = update.callback_query, ctx.chat_data.get("draft")
    if draft is None:
        await query.edit_message_text(EXPIRED)
        return
    if choice == "done":
        if not draft["days"]:
            if "at least one" not in query.message.text:  # a repeat edit would be rejected
                await query.edit_message_text("Select at least one day, then Next.",
                                              reply_markup=days_keyboard(set()))
            return
        await query.edit_message_text(f"{days_text(tuple(draft['days']))}. At what times?",
                                      reply_markup=time_keyboard())
        return
    new = toggle_days(draft["days"], choice)
    if new != draft["days"]:  # Telegram rejects an edit that changes nothing
        draft["days"] = new
        await query.edit_message_reply_markup(days_keyboard(new))


async def time_chosen(update: Update, ctx: ContextTypes.DEFAULT_TYPE, value: str) -> None:
    query, draft = update.callback_query, ctx.chat_data.get("draft")
    if draft is None or not draft["days"]:
        await query.edit_message_text(EXPIRED)
        return
    if value == "type":
        draft["typing"] = True
        await query.edit_message_text("Type the time range, for example 08:00-17:00 (24-hour clock).")
        return
    a, b = value.split("-")
    text, ok = await _save(ctx, update.effective_chat.id, draft, time(int(a[:2]), int(a[2:])),
                           time(int(b[:2]), int(b[2:])))
    await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=None if ok else time_keyboard())


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    draft = ctx.chat_data.get("draft")
    if not draft or not draft.get("typing"):
        await update.message.reply_text("Send /help to see what I can do.")
        return
    parsed = parse_range(update.message.text)
    if parsed is None:
        await update.message.reply_text("I couldn't read that. Type it like 08:00-17:00.")
        return
    text, _ok = await _save(ctx, update.effective_chat.id, draft, *parsed)
    await update.message.reply_html(text)


async def _save(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, draft: dict, start: time, end: time) -> tuple[str, bool]:
    """Save the draft. Returns (message, saved)."""
    pool = ctx.bot_data["pool"]
    rule = Rule(draft["wilayah_id"], tuple(sorted(draft["days"])), start, end)

    def q():
        with pool.connection() as conn:
            clash = db.add_rule(conn, chat_id, rule)
            if clash:
                return clash, db.get_region(conn, clash.wilayah_id)["label"], None
            home = db.get_subscription(conn, chat_id)[0]
            return None, None, db.get_region(conn, home)["label"]
    clash, clash_label, home_label = await asyncio.to_thread(q)
    if clash:
        return (f"That overlaps with {html.escape(clash_label)} ({days_text(clash.days)}, "
                f"{window_text(clash.start, clash.end)}). Pick another time, or remove that one in /schedule."), False

    ctx.chat_data.pop("draft", None)
    await ctx.bot_data["ensure_schedule"](ctx, rule.wilayah_id)
    log.info("chat %s: added rule for %s", chat_id, rule.wilayah_id)
    return (f"✅ Saved: <b>{html.escape(draft['label'])}</b>\n{days_text(rule.days)}, {window_text(start, end)}\n\n"
            f"Prayer times inside that window will follow this district. {outside_rules_note(home_label)}\n\n"
            "See or change your locations with /schedule."), True
