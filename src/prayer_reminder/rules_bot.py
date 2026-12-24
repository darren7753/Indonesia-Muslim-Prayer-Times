"""/schedule: the button flow for extra locations, recurring or one-time.

Callback data: A = add a location, X:<rule_id> = remove, RL:/RS: = the region
picker for a rule, K:<r|o> = recurring or one-time.
Recurring: D:<day|wd|we|all|done> = days, T:<HHMM-HHMM|type> = time.
One-time: CS:/CE:<YYYYMMDD|p<page>|now|x> = first and last day,
HS:/HE:<HHMM|type> = start and end time. The draft's "step" is the one of these
four that is being asked for, so a second tap on an old button does nothing.
The half-built rule lives in chat_data, so it is lost if the bot restarts.
"""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from prayer_reminder import db
from prayer_reminder.messages import format_rules, outside_rules_note
from prayer_reminder.schedule import (
    DAY_NAMES,
    AnyRule,
    OneTime,
    Rule,
    days_text,
    parse_end,
    parse_range,
    parse_time,
    rule_text,
    short_day,
)

log = logging.getLogger("prayer_reminder.rules")

MAX_RULES = 10
EXPIRED = "That setup expired. Send /schedule to start again."
PRESETS = (("All day", "0000-0000"), ("Office hours 08:00–17:00", "0800-1700"),
           ("Daytime 06:00–18:00", "0600-1800"), ("Evening and night 18:00–06:00", "1800-0600"))


HOURS = ("0600", "0800", "1000", "1200", "1500", "1800", "2000", "2200")
WEEKS = 4  # on one page of the day picker
PAGES = 13  # one year


def overview_keyboard(rules: list[AnyRule], labels: dict[int, str]) -> InlineKeyboardMarkup:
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


def kind_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔁 Recurring (certain days every week)", callback_data="K:r")],
        [InlineKeyboardButton("📅 One-time (a sleepover, a vacation…)", callback_data="K:o")],
    ])


def date_keyboard(step: str, first: date, page: int = 0) -> InlineKeyboardMarkup:
    """Four weeks of days, from the week of `first`; the days before it are blank."""
    monday = first - timedelta(days=first.weekday()) + timedelta(weeks=WEEKS * page)
    rows = [[InlineKeyboardButton("▶️ Now", callback_data="CS:now")]] if step == "CS" and page == 0 else []
    rows.append([InlineKeyboardButton(n[:2], callback_data=f"{step}:x") for n in DAY_NAMES])
    for week in range(WEEKS):
        days = [monday + timedelta(days=7 * week + i) for i in range(7)]
        rows.append([InlineKeyboardButton(" ", callback_data=f"{step}:x") if d < first else
                     InlineKeyboardButton(f"{d.day} {d:%b}" if d.day == 1 else str(d.day),
                                          callback_data=f"{step}:{d:%Y%m%d}") for d in days])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("‹ Earlier", callback_data=f"{step}:p{page - 1}"))
    if page < PAGES - 1:
        nav.append(InlineKeyboardButton("Later ›", callback_data=f"{step}:p{page + 1}"))
    return InlineKeyboardMarkup([*rows, nav])


def hour_keyboard(step: str, day: date, after: datetime) -> InlineKeyboardMarkup:
    """The times of `day` that come after `after`."""
    hours = [InlineKeyboardButton(f"{h[:2]}:{h[2:]}", callback_data=f"{step}:{h}") for h in HOURS
             if datetime.combine(day, time(int(h[:2]), int(h[2:]))) > after]
    rows = [hours[i:i + 4] for i in range(0, len(hours), 4)]
    if step == "HE":
        rows.append([InlineKeyboardButton("End of the day (24:00)", callback_data="HE:2400")])
    elif datetime.combine(day, time(0)) > after:
        rows.insert(0, [InlineKeyboardButton("Start of the day (00:00)", callback_data="HS:0000")])
    rows.append([InlineKeyboardButton("✏️ Type a time", callback_data=f"{step}:type")])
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
    ctx.chat_data["draft"] = {"wilayah_id": wilayah_id, "label": region["label"], "zone": region["zona_kode"],
                              "timezone": region["timezone"], "days": set()}
    await update.callback_query.edit_message_text(
        f"<b>{html.escape(region['label'])}</b>\n\nIs this recurring or one-time?",
        parse_mode=ParseMode.HTML, reply_markup=kind_keyboard())


async def kind_chosen(update: Update, ctx: ContextTypes.DEFAULT_TYPE, kind: str) -> None:
    query, draft = update.callback_query, ctx.chat_data.get("draft")
    if draft is None:
        await query.edit_message_text(EXPIRED)
    elif "kind" not in draft:  # not a second tap
        draft["kind"] = kind
        if kind == "r":
            await query.edit_message_text(f"On which days are you in {draft['label']}? Tap to select, then Next.",
                                          reply_markup=days_keyboard(set()))
        else:
            draft["step"] = "CS"
            await _ask(query.edit_message_text, draft)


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


# ---------------- one-time ----------------


def _now(draft: dict) -> datetime:
    """The local time in the draft's district, in whole minutes."""
    return datetime.now(ZoneInfo(draft["timezone"])).replace(tzinfo=None, second=0, microsecond=0)


async def _ask(show, draft: dict, page: int = 0, problem: str = "") -> None:
    """Ask for the draft's current step; `show` edits or sends a message."""
    step, start = draft["step"], draft.get("start")
    lines = [f"<b>{html.escape(draft['label'])}</b>"]
    if "first" in draft:
        lines.append(f"From: <b>{short_day(draft['first'])}{f', {start:%H:%M}' if start else ''}</b>")
    if "last" in draft:
        lines.append(f"Until: <b>{short_day(draft['last'])}</b>")
    question = {"CS": "When does it start? Tap a day.", "HS": "From what time?",
                "CE": "When does it end? Tap a day.", "HE": "Until what time?"}[step]
    if step in ("CS", "CE"):
        keyboard = date_keyboard(step, start.date() if start else _now(draft).date(), page)
    else:
        keyboard = hour_keyboard(step, draft["first" if step == "HS" else "last"], start or _now(draft))
    await show("\n".join([*lines, "", problem + question]), parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def date_chosen(update: Update, ctx: ContextTypes.DEFAULT_TYPE, step: str, choice: str) -> None:
    query, draft = update.callback_query, ctx.chat_data.get("draft")
    if draft is None:
        await query.edit_message_text(EXPIRED)
        return
    if draft.get("step") != step or choice == "x":
        return
    page = 0
    if choice.startswith("p"):
        page = int(choice[1:])
        if draft.get("page", 0) == page:  # a second tap
            return
    elif choice == "now":
        now = _now(draft)
        draft |= {"first": now.date(), "start": now, "step": "CE"}
    else:
        day = datetime.strptime(choice, "%Y%m%d").date()
        draft |= {"first": day, "step": "HS"} if step == "CS" else {"last": day, "step": "HE"}
    draft["page"] = page
    await _ask(query.edit_message_text, draft, page)


async def hour_chosen(update: Update, ctx: ContextTypes.DEFAULT_TYPE, step: str, choice: str) -> None:
    query, draft = update.callback_query, ctx.chat_data.get("draft")
    if draft is None:
        await query.edit_message_text(EXPIRED)
        return
    if draft.get("step") != step or draft.get("typing"):
        return
    if choice == "type":
        draft["typing"] = True
        await query.edit_message_text("Type the time, for example 18:30 (24-hour clock).")
        return
    await _set_time(query.edit_message_text, ctx, update.effective_chat.id, draft, f"{choice[:2]}:{choice[2:]}")


async def _set_time(show, ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, draft: dict, text: str) -> None:
    """Take the start or end time, then ask the next question or save."""
    now = _now(draft)
    if draft["step"] == "HS":
        t = parse_time(text)
        at = datetime.combine(draft["first"], t) if t else None
        after = now
    else:
        at = parse_end(draft["last"], text)
        after = max(now, draft["start"])
    if at is None:
        await show("I couldn't read that. Type it like 18:30.")
        return
    draft.pop("typing", None)
    if at <= after:
        await _ask(show, draft, problem="That time has already passed. " if at <= now else
                                        "The end must be later than the start. ")
        return
    if draft["step"] == "HS":
        draft |= {"start": at, "step": "CE", "page": 0}
        await _ask(show, draft)
        return

    rule = OneTime(draft["wilayah_id"], draft["start"], at)
    clash, clash_label, _home = await _store(ctx, chat_id, rule)
    if clash:
        for key in ("first", "last", "start"):
            draft.pop(key, None)
        draft |= {"step": "CS", "page": 0}
        await _ask(show, draft, problem=f"That overlaps with {html.escape(clash_label)} ({rule_text(clash)}). "
                                        "Pick other days, or remove that one in /schedule.\n\n")
        return
    await show(f"✅ Saved: <b>{html.escape(draft['label'])}</b>\n{rule_text(rule)} {draft['zone']}\n\n"
               "All prayer times in that period will follow this district, even if you have a recurring location "
               "then. After that, everything goes back to normal by itself.\n\n"
               "See or change your locations with /schedule.", parse_mode=ParseMode.HTML)


# ---------------- typed times and saving ----------------


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    draft = ctx.chat_data.get("draft")
    if not draft or not draft.get("typing"):
        await update.message.reply_text("Send /help to see what I can do.")
        return
    if draft.get("kind") == "o":
        await _set_time(update.message.reply_text, ctx, update.effective_chat.id, draft, update.message.text)
        return
    parsed = parse_range(update.message.text)
    if parsed is None:
        await update.message.reply_text("I couldn't read that. Type it like 08:00-17:00.")
        return
    text, _ok = await _save(ctx, update.effective_chat.id, draft, *parsed)
    await update.message.reply_html(text)


async def _store(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, rule: AnyRule) -> tuple[AnyRule | None, str, str]:
    """Save the rule and finish the draft. Returns the clashing rule if there is
    one, its label, and the home district's label."""
    pool = ctx.bot_data["pool"]

    def q():
        with pool.connection() as conn:
            clash = db.add_rule(conn, chat_id, rule)
            home = db.get_subscription(conn, chat_id)[0]
            return (clash, db.get_region(conn, clash.wilayah_id)["label"] if clash else "",
                    db.get_region(conn, home)["label"])
    clash, clash_label, home_label = await asyncio.to_thread(q)
    if clash is None:
        ctx.chat_data.pop("draft", None)
        await ctx.bot_data["ensure_schedule"](ctx, rule.wilayah_id)
        log.info("chat %s: added %s rule for %s", chat_id,
                 "one-time" if isinstance(rule, OneTime) else "recurring", rule.wilayah_id)
    return clash, clash_label, home_label


async def _save(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, draft: dict, start: time, end: time) -> tuple[str, bool]:
    """Save a recurring location. Returns (message, saved)."""
    rule = Rule(draft["wilayah_id"], tuple(sorted(draft["days"])), start, end)
    clash, clash_label, home_label = await _store(ctx, chat_id, rule)
    if clash:
        return (f"That overlaps with {html.escape(clash_label)} ({rule_text(clash)}). "
                "Pick another time, or remove that one in /schedule."), False
    return (f"✅ Saved: <b>{html.escape(draft['label'])}</b>\n{rule_text(rule)}\n\n"
            f"Prayer times inside that window will follow this district. {outside_rules_note(home_label)}\n\n"
            "See or change your locations with /schedule."), True
