"""Telegram bot: users pick a district (or share their location) and subscribe;
a job inside the same process sends the reminders (see sender.py).

    uv run --env-file .env prayer-reminder bot

Flow when someone subscribes:
  1. Save the subscription (app.subscriptions + app.subscription_events).
  2. Fetch this month's schedule for that district if we don't have it yet
     (and next month's from the 25th on), into the raw layer.
  3. Reply with today's times.
  4. Run `dbt build` in the background so gold.dm_jadwal_salat includes the
     new district before the sender needs it.
"""

from __future__ import annotations

import asyncio
import fcntl
import html
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from psycopg_pool import ConnectionPool
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
    WebAppInfo,
)
from telegram.constants import ParseMode
from telegram.ext import (
    AIORateLimiter,
    Application,
    ApplicationBuilder,
    BaseUpdateProcessor,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from prayer_reminder import db, rules_bot
from prayer_reminder.kemenag import KemenagClient, KemenagError
from prayer_reminder.messages import HELP, format_day, format_schedule, short_name
from prayer_reminder.schedule import locations_for_day
from prayer_reminder.sender import SenderData, clean_up, send_due

log = logging.getLogger("prayer_reminder.bot")

PAGE_SIZE = 30  # buttons per page; the largest regency has 51 districts
COLUMNS = 2

# Telegram Mini App: the page is in docs/dashboard, its data comes from
# supabase/functions/prayer-dashboard.
DASHBOARD_URL = "https://darren7753.github.io/Indonesia-Muslim-Prayer-Times-Reminder/dashboard/"


# ---------------- pure helpers (unit-tested) ----------------


def build_picker(items: list[tuple[int, str]], level: str, parent: int, page: int,
                 prefix: str = "") -> InlineKeyboardMarkup:
    """Paginated inline keyboard.

    Callback data (max 64 bytes):
      L:<level>:<parent>:<page>   list regions of `level` under `parent`
      S:<wilayah_id>              district chosen
    level is p (provinces), k (regencies of a province), c (districts of a regency).
    prefix "R" marks a picker for a /schedule rule instead of the home district.
    """
    n_pages = max(1, -(-len(items) // PAGE_SIZE))
    page = min(max(page, 0), n_pages - 1)
    chunk = items[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    def target(wid: int) -> str:
        return prefix + {"p": f"L:k:{wid}:0", "k": f"L:c:{wid}:0", "c": f"S:{wid}"}[level]

    buttons = [InlineKeyboardButton(short_name(nama), callback_data=target(wid)) for wid, nama in chunk]
    rows = [buttons[i:i + COLUMNS] for i in range(0, len(buttons), COLUMNS)]

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("‹ Previous", callback_data=f"{prefix}L:{level}:{parent}:{page - 1}"))
    if page < n_pages - 1:
        nav.append(InlineKeyboardButton("Next ›", callback_data=f"{prefix}L:{level}:{parent}:{page + 1}"))
    if nav:
        rows.append(nav)
    if level == "k":
        rows.append([InlineKeyboardButton("« Change province", callback_data=f"{prefix}L:p:0:0")])
    elif level == "c":
        rows.append([InlineKeyboardButton("« Change regency/city", callback_data=f"{prefix}L:k:{parent // 100}:0")])
    return InlineKeyboardMarkup(rows)


def months_to_backfill(today: date) -> list[str]:
    """This month, plus next month once the monthly cron (25th) has run for it."""
    months = [f"{today:%Y-%m}"]
    if today.day >= 25:
        y, m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        months.append(f"{y:04d}-{m:02d}")
    return months


# ---------------- background work ----------------


class PerChatProcessor(BaseUpdateProcessor):
    """Handles chats side by side, so nobody waits for someone else's sign-up,
    but the updates of one chat in order, so quick taps don't overtake each other."""

    def __init__(self) -> None:
        super().__init__(256)
        self._locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    async def do_process_update(self, update: object, coroutine) -> None:
        chat = update.effective_chat if isinstance(update, Update) else None
        lock = self._locks.setdefault(chat.id if chat else 0, asyncio.Lock())
        async with lock:
            await coroutine

    async def initialize(self) -> None: ...

    async def shutdown(self) -> None: ...


class DbtRefresher:
    """Runs `dbt build` for the bot's models after new data lands.

    Requests while a build is running are merged into one follow-up build,
    so a burst of sign-ups triggers at most two builds.
    """

    SELECT = ("+dm_jadwal_salat", "+dm_wilayah")
    # Shared with deploy/run-job.sh so cron and the bot never build at once.
    LOCK_FILE = "/tmp/prayer-dbt.lock"

    def __init__(self) -> None:
        self._pending = False
        self._task: asyncio.Task | None = None

    def request(self) -> None:
        self._pending = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while self._pending:
            self._pending = False
            await self._build()

    async def _build(self) -> None:
        dbt = Path(sys.executable).with_name("dbt")
        if not dbt.exists():
            log.warning("dbt not found next to %s; skipping refresh", sys.executable)
            return
        lock = await asyncio.to_thread(self._acquire_lock)
        started = datetime.now()
        try:
            proc = await asyncio.create_subprocess_exec(
                str(dbt), "build", "--select", *self.SELECT,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=os.environ.copy(),
            )
            out, _ = await proc.communicate()
        finally:
            lock.close()
        secs = (datetime.now() - started).total_seconds()
        if proc.returncode == 0:
            log.info("dbt build ok in %.0fs", secs)
        else:
            log.error("dbt build failed (exit %s) in %.0fs:\n%s", proc.returncode, secs,
                      out.decode(errors="replace")[-3000:])


    @classmethod
    def _acquire_lock(cls):
        f = open(cls.LOCK_FILE, "w")  # noqa: SIM115 - held until the build ends
        fcntl.flock(f, fcntl.LOCK_EX)
        return f


def missing_months(pool: ConnectionPool, wilayah_id: int, today: date) -> list[str]:
    with pool.connection() as conn:
        return [m for m in months_to_backfill(today) if not db.has_monthly(conn, wilayah_id, m)]


def backfill_months(pool: ConnectionPool, wilayah_id: int, today: date) -> int:
    """Fetch missing months for a new subscriber. Returns how many were stored."""
    missing = missing_months(pool, wilayah_id, today)
    if not missing:
        return 0
    with pool.connection() as conn:
        run_id = db.start_run(conn, "subscribe-backfill", {"wilayah": wilayah_id, "bulan": missing})
        ok, errors = 0, []
        with KemenagClient() as api:
            for bulan in missing:
                try:
                    r = api.monthly(wilayah_id, bulan)
                    db.insert_monthly(conn, wilayah_id, bulan, r.url, r.payload)
                    ok += 1
                except KemenagError as exc:
                    errors.append(f"{wilayah_id}/{bulan}: {exc}")
        db.finish_run(conn, run_id, ok, errors)
        if errors:
            log.error("backfill errors: %s", errors)
        return ok


def times_for_day(pool: ConnectionPool, wilayah_id: int, d: date) -> list[tuple[str, str]]:
    with pool.connection() as conn:
        return db.times_for_day(conn, wilayah_id, d)


# ---------------- handlers ----------------


def _pool(ctx: ContextTypes.DEFAULT_TYPE) -> ConnectionPool:
    return ctx.bot_data["pool"]


def _local_today(timezone: str) -> date:
    return datetime.now(ZoneInfo(timezone)).date()


async def _run(fn, *args):
    return await asyncio.to_thread(fn, *args)


async def _province_picker(pool: ConnectionPool, prefix: str = "") -> InlineKeyboardMarkup:
    def q():
        with pool.connection() as conn:
            return db.list_regions(conn, "provinsi")
    return build_picker(await _run(q), "p", 0, 0, prefix)


async def _active_region(pool: ConnectionPool, chat_id: int) -> dict | None:
    def q():
        with pool.connection() as conn:
            sub = db.get_subscription(conn, chat_id)
            return db.get_region(conn, sub[0]) if sub and sub[1] else None
    return await _run(q)


LOCATION_KEYBOARD = ReplyKeyboardMarkup(
    [[KeyboardButton("📍 Share my location", request_location=True)]],
    resize_keyboard=True, one_time_keyboard=True,
)
CHOOSE = "Share your location (phone only), or choose your district below."


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    region = await _active_region(_pool(ctx), update.effective_chat.id)
    if region:
        await update.message.reply_html(
            f"Assalamu'alaikum! Reminders are on for <b>{html.escape(region['label'])}</b>.\n\n{HELP}"
        )
        return
    await update.message.reply_text(f"Assalamu'alaikum! 🕌\n{HELP}\n\n{CHOOSE}", reply_markup=LOCATION_KEYBOARD)
    await update.message.reply_text("Choose a province:", reply_markup=await _province_picker(_pool(ctx)))


async def cmd_location(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(CHOOSE, reply_markup=LOCATION_KEYBOARD)
    await update.message.reply_text("Choose a province:", reply_markup=await _province_picker(_pool(ctx)))


async def cmd_help(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP)


async def cmd_stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    pool = _pool(ctx)

    def q():
        with pool.connection() as conn:
            return db.unsubscribe(conn, update.effective_chat.id)
    if await _run(q):
        await update.message.reply_text("Reminders stopped. Send /location to turn them back on.")
    else:
        await update.message.reply_text("You have no active reminders. Send /location to choose a district.")


async def _send_schedule(update: Update, ctx: ContextTypes.DEFAULT_TYPE, days_ahead: int) -> None:
    pool = _pool(ctx)
    region = await _active_region(pool, update.effective_chat.id)
    if region is None:
        await update.message.reply_text("Choose your district first with /location.")
        return
    d = _local_today(region["timezone"]) + timedelta(days=days_ahead)

    def q():
        with pool.connection() as conn:
            locations = locations_for_day(d, region["wilayah_id"],
                                          db.list_rules(conn, update.effective_chat.id, ended_days=1))
            return (locations, {w: db.times_for_day(conn, w, d) for w, _ in locations},
                    {w: db.get_region(conn, w) for w, _ in locations})
    locations, times, regions = await _run(q)
    if not times[locations[0][0]]:
        await update.message.reply_text("That schedule isn't available yet. Please try again later.")
        return
    await update.message.reply_html(format_day(d, locations, times, regions))


async def cmd_today(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_schedule(update, ctx, 0)


async def cmd_tomorrow(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_schedule(update, ctx, 1)


async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    parts = (query.data or "").split(":")
    pool = _pool(ctx)

    if parts[0] == "A":
        await query.edit_message_text("Which district? Choose a province:",
                                      reply_markup=await _province_picker(pool, "R"))
    elif parts[0] == "X" and len(parts) == 2:
        await rules_bot.remove(update, ctx, int(parts[1]))
    elif parts[0] == "RS" and len(parts) == 2:
        await rules_bot.district_chosen(update, ctx, int(parts[1]))
    elif parts[0] == "K" and len(parts) == 2:
        await rules_bot.kind_chosen(update, ctx, parts[1])
    elif parts[0] in ("CS", "CE") and len(parts) == 2:
        await rules_bot.date_chosen(update, ctx, parts[0], parts[1])
    elif parts[0] in ("HS", "HE") and len(parts) == 2:
        await rules_bot.hour_chosen(update, ctx, parts[0], parts[1])
    elif parts[0] == "D" and len(parts) == 2:
        await rules_bot.days_chosen(update, ctx, parts[1])
    elif parts[0] == "T" and len(parts) == 2:
        await rules_bot.time_chosen(update, ctx, parts[1])
    elif parts[0] in ("L", "RL") and len(parts) == 4:
        prefix = parts[0][:-1]
        level, parent, page = parts[1], int(parts[2]), int(parts[3])
        db_level = {"p": "provinsi", "k": "kabupaten", "c": "kecamatan"}[level]

        def q():
            with pool.connection() as conn:
                items = db.list_regions(conn, db_level, parent or None)
                region = db.get_region(conn, parent) if parent else None
            return items, region
        items, parent_region = await _run(q)
        title = {"p": "Choose a province", "k": "Choose a regency/city", "c": "Choose a district"}[level]
        if parent_region:
            title += f" in {short_name(parent_region['nama'])}"
        await query.edit_message_text(f"{title}:", reply_markup=build_picker(items, level, parent, page, prefix))

    elif parts[0] == "S" and len(parts) == 2:
        await query.edit_message_text("⏳ Getting your schedule…")
        text = await _subscribe(ctx, update.effective_chat.id, int(parts[1]), "picker")
        await query.edit_message_text(text, parse_mode=ParseMode.HTML)


async def on_location(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    loc = update.message.location
    pool = _pool(ctx)

    def q():
        with pool.connection() as conn:
            return db.nearest_district(conn, loc.latitude, loc.longitude)
    nearest = await _run(q)
    if nearest is None:
        await update.message.reply_text("Sorry, I couldn't find a district near you.", reply_markup=ReplyKeyboardRemove())
        return
    wilayah_id, km = nearest
    # A message sent with ReplyKeyboardRemove can't be edited later, so the
    # placeholder is deleted and the result sent as a new message.
    placeholder = await update.message.reply_text("⏳ Getting your schedule…", reply_markup=ReplyKeyboardRemove())
    text = await _subscribe(ctx, update.effective_chat.id, wilayah_id, "location")
    note = f"\n\nThis district's schedule point is about {km:.0f} km from you. Not right? Send /location."
    await update.message.reply_html(text + html.escape(note))
    await placeholder.delete()


async def _subscribe(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, wilayah_id: int, via: str) -> str:
    pool = _pool(ctx)

    def save():
        with pool.connection() as conn:
            region = db.get_region(conn, wilayah_id)
            if region is None or region["level"] != "kecamatan":
                return None, None
            return region, db.subscribe(conn, chat_id, wilayah_id, via)
    region, event = await _run(save)
    if region is None:
        return "Sorry, I don't recognise that district. Please try /location again."
    log.info("chat %s: %s -> %s (%s)", chat_id, event, wilayah_id, via)

    today = await _ensure_schedule(ctx, wilayah_id)

    times = await _run(times_for_day, pool, wilayah_id, today)
    header = "✅ Home district saved. You'll get a reminder for every prayer time.\n\n"

    def rules():
        with pool.connection() as conn:
            return db.list_rules(conn, chat_id)
    if await _run(rules):
        header += "Your other locations in /schedule still apply in their windows.\n\n"
    else:
        header += "Also somewhere else on certain days or hours? Add it with /schedule.\n\n"
    if not times:
        return header + f"<b>{html.escape(region['label'])}</b>\nToday's schedule isn't available yet."
    return header + format_schedule(region["label"], today, region["zona_kode"], times)


async def _ensure_schedule(ctx: ContextTypes.DEFAULT_TYPE, wilayah_id: int) -> date:
    """Make sure a newly chosen district has schedule data. Returns its local today."""
    pool = _pool(ctx)

    def timezone():
        with pool.connection() as conn:
            return db.get_region(conn, wilayah_id)["timezone"]
    today = _local_today(await _run(timezone))
    if await _run(missing_months, pool, wilayah_id, today):
        # One at a time: Kemenag limits the request rate, and the next person
        # in the queue may want the same district.
        async with ctx.bot_data["kemenag"]:
            if await _run(backfill_months, pool, wilayah_id, today):
                ctx.bot_data["dbt"].request()
    return today


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("error handling update", exc_info=ctx.error)
    if isinstance(update, Update) and update.effective_chat:
        try:
            await ctx.bot.send_message(update.effective_chat.id, "Sorry, something went wrong. Please try again.")
        except Exception:
            log.warning("could not send the error message", exc_info=True)


# ---------------- app ----------------


async def _post_init(app: Application) -> None:
    # The default is 5 threads on this server, and each database call uses one.
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(16))
    for pool in ("pool", "sender_pool"):
        app.bot_data[pool].open(wait=True, timeout=30)
    await app.bot.set_my_commands([
        BotCommand("location", "Choose or change your home district"),
        BotCommand("schedule", "Other districts by day and time"),
        BotCommand("today", "Today's schedule"),
        BotCommand("tomorrow", "Tomorrow's schedule"),
        BotCommand("stop", "Stop reminders"),
        BotCommand("help", "Help"),
    ])
    await app.bot.set_chat_menu_button(menu_button=MenuButtonWebApp("Dashboard", WebAppInfo(DASHBOARD_URL)))
    await app.bot.set_my_short_description("Prayer-time reminders for any district in Indonesia (Kemenag schedule).")
    # Run the sender at the start of every minute (reminders are on whole minutes).
    now = datetime.now()
    first = 60 - now.second - now.microsecond / 1e6 + 1
    app.job_queue.run_repeating(send_due, interval=60, first=first, name="send_due")
    app.job_queue.run_daily(clean_up, time(3, 30, tzinfo=ZoneInfo("Asia/Jakarta")), name="clean_up")
    log.info("bot @%s ready; sender starts in %.0fs", app.bot.username, first)


async def _post_shutdown(app: Application) -> None:
    for pool in ("pool", "sender_pool"):
        app.bot_data[pool].close()


def build_app(token: str) -> Application:
    app = (
        ApplicationBuilder()
        .token(token)
        .rate_limiter(AIORateLimiter(overall_max_rate=30, max_retries=3))
        .concurrent_updates(PerChatProcessor())
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    # The sender has its own connections, so a rush of users can't delay reminders.
    for pool, size in (("pool", 4), ("sender_pool", 2)):
        app.bot_data[pool] = ConnectionPool(db.database_url(), min_size=1, max_size=size, open=False,
                                            check=ConnectionPool.check_connection)
    app.bot_data["sender_data"] = SenderData()
    app.bot_data["kemenag"] = asyncio.Lock()
    app.bot_data["dbt"] = DbtRefresher()
    app.bot_data["ensure_schedule"] = _ensure_schedule
    # New messages only. Edits have no update.message, and a live location sends
    # one every time the user moves.
    new = filters.UpdateType.MESSAGE
    for name, handler in (("start", cmd_start), ("location", cmd_location), ("schedule", rules_bot.cmd_schedule),
                          ("today", cmd_today), ("tomorrow", cmd_tomorrow), ("stop", cmd_stop), ("help", cmd_help)):
        app.add_handler(CommandHandler(name, handler, filters=new))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(new & filters.LOCATION, on_location))
    app.add_handler(MessageHandler(new & filters.TEXT & ~filters.COMMAND, rules_bot.on_text))
    app.add_error_handler(on_error)
    return app


def run() -> int:
    load_dotenv()
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set. Get one from @BotFather and add it to .env.")
    build_app(token).run_polling(allowed_updates=Update.ALL_TYPES)
    return 0
