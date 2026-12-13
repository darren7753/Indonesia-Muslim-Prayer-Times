"""Command-line entry point.

    uv run prayer-reminder init-db
    uv run prayer-reminder load-regions
    uv run prayer-reminder fetch-monthly              # next month, subscribed regions
    uv run prayer-reminder fetch-daily                # tomorrow, subscribed regions
    uv run prayer-reminder bot                        # run the Telegram bot (long polling)
    uv run prayer-reminder announce FILE [--send]     # release note: preview to ALERT_CHAT_ID, or send

Add --dry-run (with --wilayah) to call the API without touching the database.
Exit code is 1 if any request failed, so cron can alert on it.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from prayer_reminder import db
from prayer_reminder.kemenag import ApiResponse, KemenagClient, KemenagError

WIB = ZoneInfo("Asia/Jakarta")
log = logging.getLogger("prayer_reminder")


class Run:
    """Counts successes and failures; records the run in ops.ingestion_runs."""

    def __init__(self, job: str, args: dict, conn) -> None:
        self.job, self.conn = job, conn
        self.n_ok = 0
        self.errors: list[str] = []
        self.run_id = db.start_run(conn, job, args) if conn else None

    def attempt(self, label: str, fn: Callable[[], None]) -> None:
        try:
            fn()
            self.n_ok += 1
        except KemenagError as exc:
            log.error("%s: %s", label, exc)
            self.errors.append(f"{label}: {exc}")

    def finish(self) -> int:
        if self.conn:
            db.finish_run(self.conn, self.run_id, self.n_ok, self.errors)
        log.info("%s done: %d ok, %d failed", self.job, self.n_ok, len(self.errors))
        return 1 if self.errors else 0


def _store_or_print(conn, store: Callable[[], None], r: ApiResponse, summary: str) -> None:
    if conn:
        store()
    else:
        log.info("[dry-run] %s  <- %s", summary, r.url)


# ---------------- commands ----------------


def cmd_init_db(_args) -> int:
    with db.connect() as conn:
        applied = db.init_schema(conn)
    log.info("applied: %s", ", ".join(applied))
    return 0


def cmd_load_regions(args) -> int:
    conn = None if args.dry_run else db.connect()
    run = Run("load-regions", vars_for_log(args), conn)
    with KemenagClient() as api:

        def provinces():
            r = api.provinces()
            _store_or_print(conn, lambda: db.insert_wilayah(conn, "provinsi", r.url, r.payload), r,
                            f"{len(r.payload['data'])} provinces")

        def regencies():
            r = api.regencies()
            regency_ids.extend(int(x["id"]) for x in r.payload["data"])
            _store_or_print(conn, lambda: db.insert_wilayah(conn, "kabupaten", r.url, r.payload), r,
                            f"{len(r.payload['data'])} regencies")

        def points():
            r = api.district_points()
            _store_or_print(conn, lambda: db.insert_wilayah(conn, "titik_kecamatan", r.url, r.payload), r,
                            f"{len(r.payload['k'])} district points")

        regency_ids: list[int] = []
        run.attempt("provinsi", provinces)
        run.attempt("kabupaten", regencies)
        run.attempt("titik_kecamatan", points)

        targets = args.kabupaten or ([] if args.skip_kecamatan else regency_ids)
        for i, kab in enumerate(targets, 1):

            def districts(kab=kab):
                r = api.districts(kab)
                _store_or_print(conn, lambda: db.insert_wilayah(conn, "kecamatan", r.url, r.payload, kab), r,
                                f"regency {kab}: {len(r.payload['data'])} districts")

            run.attempt(f"kecamatan/{kab}", districts)
            if i % 50 == 0:
                log.info("districts: %d/%d regencies done", i, len(targets))
    code = run.finish()
    if conn:
        conn.close()
    return code


def _wilayah_targets(args, conn) -> list[int]:
    if args.wilayah:
        return args.wilayah
    if conn is None:
        raise SystemExit("--dry-run needs --wilayah (no database to read subscriptions from)")
    return db.active_wilayah_ids(conn)


def cmd_fetch_monthly(args) -> int:
    bulan = args.bulan or _next_month(datetime.now(WIB).date())
    conn = None if args.dry_run else db.connect()
    targets = _wilayah_targets(args, conn)
    run = Run("fetch-monthly", {**vars_for_log(args), "bulan": bulan}, conn)
    if not targets:
        log.info("no active subscriptions, nothing to fetch")
    with KemenagClient() as api:
        for w in targets:

            def fetch(w=w):
                r = api.monthly(w, bulan)
                days = r.payload["data"].get("hari", [])
                _store_or_print(conn, lambda: db.insert_monthly(conn, w, bulan, r.url, r.payload), r,
                                f"wilayah {w} {bulan}: {len(days)} days")

            run.attempt(f"{w}/{bulan}", fetch)
    code = run.finish()
    if conn:
        conn.close()
    return code


def cmd_fetch_daily(args) -> int:
    tanggal = args.tanggal or (datetime.now(WIB).date() + timedelta(days=1)).isoformat()
    conn = None if args.dry_run else db.connect()
    targets = _wilayah_targets(args, conn)
    run = Run("fetch-daily", {**vars_for_log(args), "tanggal": tanggal}, conn)
    if not targets:
        log.info("no active subscriptions, nothing to fetch")
    with KemenagClient() as api:
        for w in targets:

            def fetch(w=w):
                r = api.daily(w, tanggal)
                times = {x["nama"]: x["jam"] for x in r.payload["data"].get("jadwal", [])}
                _store_or_print(conn, lambda: db.insert_daily(conn, w, tanggal, r.url, r.payload), r,
                                f"wilayah {w} {tanggal}: {json.dumps(times)}")

            run.attempt(f"{w}/{tanggal}", fetch)
    code = run.finish()
    if conn:
        conn.close()
    return code


def cmd_announce(args) -> int:
    from prayer_reminder import announce  # imported lazily, like the bot

    return announce.run(args.file, send=args.send)


def cmd_bot(_args) -> int:
    from prayer_reminder import bot  # imported lazily: only this command needs telegram

    return bot.run()


# ---------------- helpers ----------------


def _next_month(d: date) -> str:
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return f"{y:04d}-{m:02d}"


def _month(s: str) -> str:
    datetime.strptime(s, "%Y-%m")
    return s


def _day(s: str) -> str:
    return date.fromisoformat(s).isoformat()


def vars_for_log(args) -> dict:
    return {k: v for k, v in vars(args).items() if k != "func"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="prayer-reminder")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init-db", help="create schemas and tables (safe to re-run)")
    s.set_defaults(func=cmd_init_db)

    s = sub.add_parser("load-regions", help="load provinces, regencies and districts")
    s.add_argument("--skip-kecamatan", action="store_true", help="skip the ~514 per-regency district calls")
    s.add_argument("--kabupaten", type=int, nargs="+", help="only load districts of these regency ids")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_load_regions)

    s = sub.add_parser("fetch-monthly", help="fetch a month of schedules (backup)")
    s.add_argument("--bulan", type=_month, help="YYYY-MM (default: next month, WIB)")
    s.add_argument("--wilayah", type=int, nargs="+", help="region ids (default: active subscriptions)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_fetch_monthly)

    s = sub.add_parser("fetch-daily", help="fetch one day of schedules")
    s.add_argument("--tanggal", type=_day, help="YYYY-MM-DD (default: tomorrow, WIB)")
    s.add_argument("--wilayah", type=int, nargs="+", help="region ids (default: active subscriptions)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_fetch_daily)

    s = sub.add_parser("announce", help="send a release note through the bot (preview unless --send)")
    s.add_argument("file", help="plain-text message, e.g. announcements/2026-12-13-locations.txt")
    s.add_argument("--send", action="store_true", help="send to every active subscriber")
    s.set_defaults(func=cmd_announce)

    s = sub.add_parser("bot", help="run the Telegram bot (long polling)")
    s.set_defaults(func=cmd_bot)

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    for noisy in ("httpx", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
