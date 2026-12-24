"""Postgres (Supabase) access. Uses the plain Postgres connection string so the
same database works for dbt later."""

from __future__ import annotations

import os
from datetime import date, datetime
from importlib.resources import files
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

from prayer_reminder.schedule import AnyRule, OneTime, Rule, overlapping


def connect() -> psycopg.Connection:
    return psycopg.connect(database_url())


def init_schema(conn: psycopg.Connection) -> list[str]:
    applied = []
    sql_dir = files("prayer_reminder") / "sql"
    for f in sorted(sql_dir.iterdir(), key=lambda p: p.name):
        if f.name.endswith(".sql"):
            conn.execute(f.read_text())
            applied.append(f.name)
    conn.commit()
    return applied


def insert_wilayah(conn, level: str, url: str, payload: Any, parent_id: int | None = None) -> None:
    conn.execute(
        "insert into raw.kemenag_wilayah (level, parent_id, request_url, payload) values (%s, %s, %s, %s)",
        (level, parent_id, url, Jsonb(payload)),
    )
    conn.commit()


def insert_monthly(conn, wilayah_id: int, bulan: str, url: str, payload: Any) -> None:
    conn.execute(
        "insert into raw.kemenag_jadwal_bulanan (wilayah_id, bulan, request_url, payload) values (%s, %s, %s, %s)",
        (wilayah_id, bulan, url, Jsonb(payload)),
    )
    conn.commit()


def insert_daily(conn, wilayah_id: int, tanggal: str, url: str, payload: Any) -> None:
    conn.execute(
        "insert into raw.kemenag_jadwal_harian (wilayah_id, tanggal, request_url, payload) values (%s, %s, %s, %s)",
        (wilayah_id, tanggal, url, Jsonb(payload)),
    )
    conn.commit()


def active_wilayah_ids(conn) -> list[int]:
    rows = conn.execute(
        """select wilayah_id from app.subscriptions where is_active
           union
           select r.wilayah_id from app.schedule_rules r
           join app.subscriptions s on s.chat_id = r.chat_id and s.is_active
           where r.removed_at is null and (r.ends_at is null or r.ends_at > now() at time zone 'UTC')
           order by 1"""
    ).fetchall()
    return [r[0] for r in rows]


def start_run(conn, job: str, args: dict) -> int:
    run_id = conn.execute(
        "insert into ops.ingestion_runs (job, args) values (%s, %s) returning id", (job, Jsonb(args))
    ).fetchone()[0]
    conn.commit()
    return run_id


def finish_run(conn, run_id: int, n_ok: int, errors: list[str]) -> None:
    status = "success" if not errors else ("partial" if n_ok else "failed")
    conn.execute(
        """update ops.ingestion_runs
           set finished_at = now(), status = %s, n_ok = %s, n_failed = %s, errors = %s
           where id = %s""",
        (status, n_ok, len(errors), Jsonb(errors), run_id),
    )
    conn.commit()


# ---------------- bot ----------------
# Regions and schedules are read from the dbt gold layer; subscriptions are
# written to the app schema.


def database_url() -> str:
    load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    return url


def list_regions(conn, level: str, parent_id: int | None = None) -> list[tuple[int, str]]:
    parent_col = {"provinsi": None, "kabupaten": "provinsi_id", "kecamatan": "kabupaten_id"}[level]
    if parent_col is None:
        sql, params = "select wilayah_id, nama from gold.dm_wilayah where level = %s order by nama", (level,)
    else:
        sql = f"select wilayah_id, nama from gold.dm_wilayah where level = %s and {parent_col} = %s order by nama"
        params = (level, parent_id)
    return conn.execute(sql, params).fetchall()


def get_regions(conn, wilayah_ids: list[int]) -> dict[int, dict]:
    keys = ("wilayah_id", "level", "nama", "label", "kabupaten_id", "provinsi_id", "zona_kode", "timezone")
    rows = conn.execute(f"select {', '.join(keys)} from gold.dm_wilayah where wilayah_id = any(%s)", (wilayah_ids,))
    return {r[0]: dict(zip(keys, r)) for r in rows}


def get_region(conn, wilayah_id: int) -> dict | None:
    return get_regions(conn, [wilayah_id]).get(wilayah_id)


def nearest_district(conn, lat: float, lng: float) -> tuple[int, float] | None:
    """Closest district point (haversine, km). ~7k rows, so a scan is fine."""
    return conn.execute(
        """select wilayah_id,
                  6371 * 2 * asin(sqrt(
                      power(sin(radians(lat - %(lat)s) / 2), 2)
                      + cos(radians(%(lat)s)) * cos(radians(lat)) * power(sin(radians(lng - %(lng)s) / 2), 2)
                  )) as km
           from gold.dm_wilayah
           where level = 'kecamatan' and lat is not null
           order by km
           limit 1""",
        {"lat": lat, "lng": lng},
    ).fetchone()


def get_subscription(conn, chat_id: int) -> tuple[int, bool] | None:
    return conn.execute(
        "select wilayah_id, is_active from app.subscriptions where chat_id = %s", (chat_id,)
    ).fetchone()


def subscribe(conn, chat_id: int, wilayah_id: int, via: str) -> str:
    """Upsert the subscription and log the event. Returns the event name."""
    prev = conn.execute(
        "select wilayah_id, is_active from app.subscriptions where chat_id = %s for update", (chat_id,)
    ).fetchone()
    if prev is None:
        event = "subscribe"
    elif not prev[1]:
        event = "resubscribe"
    else:
        event = "change_region"
    conn.execute(
        """insert into app.subscriptions (chat_id, wilayah_id) values (%s, %s)
           on conflict (chat_id) do update
           set wilayah_id = excluded.wilayah_id, is_active = true, updated_at = now()""",
        (chat_id, wilayah_id),
    )
    conn.execute(
        "insert into app.subscription_events (chat_id, event, wilayah_id, via) values (%s, %s, %s, %s)",
        (chat_id, event, wilayah_id, via),
    )
    conn.commit()
    return event


def unsubscribe(conn, chat_id: int) -> bool:
    row = conn.execute(
        """update app.subscriptions set is_active = false, updated_at = now()
           where chat_id = %s and is_active returning wilayah_id""",
        (chat_id,),
    ).fetchone()
    if row:
        conn.execute(
            "insert into app.subscription_events (chat_id, event, wilayah_id) values (%s, 'unsubscribe', %s)",
            (chat_id, row[0]),
        )
    conn.commit()
    return row is not None


def has_monthly(conn, wilayah_id: int, bulan: str) -> bool:
    return conn.execute(
        "select exists (select 1 from raw.kemenag_jadwal_bulanan where wilayah_id = %s and bulan = %s)",
        (wilayah_id, bulan),
    ).fetchone()[0]


def times_for_days(conn, wilayah_ids: list[int], days: list[date]) -> dict[tuple[int, date], list[tuple[str, str]]]:
    """(waktu, HH:MM) in order, per district and day. Reads gold; falls back to the
    latest raw monthly payload when dbt hasn't picked up the data yet. Days without
    data are left out."""
    found: dict[tuple[int, date], list[tuple[str, str]]] = {}
    for w, d, waktu, jam in conn.execute(
        """select wilayah_id, tanggal, waktu, to_char(jam, 'HH24:MI') from gold.dm_jadwal_salat
           where wilayah_id = any(%s) and tanggal = any(%s) order by urutan""",
        (wilayah_ids, days),
    ):
        found.setdefault((w, d), []).append((waktu, jam))
    missing = [(w, d) for w in wilayah_ids for d in days if (w, d) not in found]
    if missing:
        rows = conn.execute(
            """select distinct on (b.wilayah_id, day->>'tanggal') b.wilayah_id, day->>'tanggal', day->'waktu'
               from raw.kemenag_jadwal_bulanan b,
                    jsonb_array_elements(b.payload->'data'->'hari') as day
               where b.wilayah_id = any(%s) and b.bulan = any(%s) and day->>'tanggal' = any(%s)
               order by b.wilayah_id, day->>'tanggal', b.fetched_at desc""",
            (list({w for w, _ in missing}), list({f"{d:%Y-%m}" for _, d in missing}),
             list({d.isoformat() for _, d in missing})),
        )
        for w, d, waktu in rows:
            found.setdefault((w, date.fromisoformat(d)), [(x["nama"], x["jam"]) for x in waktu])
    return found


def times_for_day(conn, wilayah_id: int, tanggal: date) -> list[tuple[str, str]]:
    return times_for_days(conn, [wilayah_id], [tanggal]).get((wilayah_id, tanggal), [])


def unsubscribe_blocked(conn, chat_id: int) -> None:
    row = conn.execute(
        """update app.subscriptions set is_active = false, updated_at = now()
           where chat_id = %s and is_active returning wilayah_id""",
        (chat_id,),
    ).fetchone()
    if row:
        conn.execute(
            "insert into app.subscription_events (chat_id, event, wilayah_id) values (%s, 'blocked', %s)",
            (chat_id, row[0]),
        )
    conn.commit()


# ---------------- sender ----------------


def active_subscriptions(conn) -> list[tuple[int, int]]:
    """(chat_id, home wilayah_id) for everyone with reminders on."""
    return conn.execute(
        "select chat_id, wilayah_id from app.subscriptions where is_active order by chat_id"
    ).fetchall()


# One-time rules also stay for %(ended_days)s days after they end. Their times are
# local to the district.
RULES = """select r.chat_id, r.wilayah_id, r.days, r.start_time, r.end_time, r.starts_at, r.ends_at, r.id, r.created_at
           from app.schedule_rules r
           left join gold.dm_wilayah w on w.wilayah_id = r.wilayah_id
           where r.removed_at is null
             and (r.ends_at is null or r.ends_at > (now() at time zone coalesce(w.timezone, 'Asia/Jakarta'))
                                                   - make_interval(days => %(ended_days)s))"""


def _rule(row: tuple) -> AnyRule:
    wilayah_id, days, start, end, starts_at, ends_at, rule_id, created_at = row
    if ends_at:
        return OneTime(wilayah_id, starts_at, ends_at, rule_id, created_at)
    return Rule(wilayah_id, tuple(days), start, end, rule_id, created_at)


def list_rules(conn, chat_id: int, ended_days: int = 0) -> list[AnyRule]:
    rows = conn.execute(f"{RULES} and r.chat_id = %(chat_id)s order by r.id",
                        {"chat_id": chat_id, "ended_days": ended_days})
    return [_rule(r[1:]) for r in rows]


def all_rules(conn) -> dict[int, list[AnyRule]]:
    """The rules of every chat that has any, for the sender. It still needs a
    one-time rule that just ended, to say so."""
    found: dict[int, list[AnyRule]] = {}
    for chat_id, *row in conn.execute(f"{RULES} order by r.id", {"ended_days": 1}):
        found.setdefault(chat_id, []).append(_rule(row))
    return found


def subscribers_version(conn) -> tuple[int, ...]:
    """Changes whenever a subscription or a rule does: every change adds an
    event or a rule, or marks a rule as removed."""
    return conn.execute(
        """select (select count(*) from app.subscription_events),
                  (select count(*) from app.schedule_rules),
                  (select count(*) from app.schedule_rules where removed_at is not null)"""
    ).fetchone()


def add_rule(conn, chat_id: int, rule: AnyRule) -> AnyRule | None:
    """Store a rule unless it overlaps one; returns the clashing rule if so."""
    # Locking the subscription row stops two quick taps adding the same rule.
    conn.execute("select 1 from app.subscriptions where chat_id = %s for update", (chat_id,))
    clash = overlapping(rule, list_rules(conn, chat_id))
    if clash is None and isinstance(rule, OneTime):
        conn.execute(
            "insert into app.schedule_rules (chat_id, wilayah_id, starts_at, ends_at) values (%s, %s, %s, %s)",
            (chat_id, rule.wilayah_id, rule.start, rule.end),
        )
    elif clash is None:
        conn.execute(
            """insert into app.schedule_rules (chat_id, wilayah_id, days, start_time, end_time)
               values (%s, %s, %s, %s, %s)""",
            (chat_id, rule.wilayah_id, list(rule.days), rule.start, rule.end),
        )
    conn.commit()
    return clash


def remove_rule(conn, chat_id: int, rule_id: int) -> None:
    conn.execute(
        "update app.schedule_rules set removed_at = now() where id = %s and chat_id = %s and removed_at is null",
        (rule_id, chat_id),
    )
    conn.commit()


def due_nightly(conn, hour: int, limit: int) -> list[dict]:
    """Active chats whose local time is past `hour` and that haven't had
    tomorrow's schedule yet. Local = the subscribed district's time zone."""
    rows = conn.execute(
        """select s.chat_id, w.wilayah_id,
                  (now() at time zone w.timezone)::date + 1 as besok,
                  ((now() at time zone w.timezone)::date + make_time(%(hour)s, 0, 0)) at time zone w.timezone
                      as scheduled_for
           from app.subscriptions s
           join gold.dm_wilayah w on w.wilayah_id = s.wilayah_id
           where s.is_active
             and (now() at time zone w.timezone)::time >= make_time(%(hour)s, 0, 0)
             and not exists (
                 select 1 from app.deliveries d
                 where d.chat_id = s.chat_id and d.kind = 'nightly_schedule'
                   and d.ref = ((now() at time zone w.timezone)::date + 1)::text
                   and d.status <> 'failed'
             )
           limit %(limit)s""",
        {"hour": hour, "limit": limit},
    )
    cols = [c.name for c in rows.description]
    return [dict(zip(cols, r)) for r in rows.fetchall()]


def handled_since(conn, since: datetime) -> set[tuple[int, str, str]]:
    """(chat_id, kind, ref) of everything already sent or being sent."""
    return set(conn.execute(
        "select chat_id, kind, ref from app.deliveries where scheduled_for >= %s and status <> 'failed'", (since,)
    ))


def claim_deliveries(conn, messages: list[dict]) -> dict[tuple[int, str, str], int]:
    """Insert the delivery rows before sending. Returns the ids by (chat_id, kind,
    ref), without the ones that were already sent or that another worker holds.
    A failed row is claimed again."""
    columns = [[m[k] for m in messages] for k in ("chat_id", "kind", "ref", "wilayah_id", "scheduled_for")]
    rows = conn.execute(
        """insert into app.deliveries (chat_id, kind, ref, wilayah_id, scheduled_for)
           select * from unnest(%s::bigint[], %s::text[], %s::text[], %s::integer[], %s::timestamptz[])
           on conflict (chat_id, kind, ref) do update
               set status = 'pending', attempts = app.deliveries.attempts + 1, error = null
               where app.deliveries.status = 'failed'
           returning id, chat_id, kind, ref""",
        columns,
    ).fetchall()
    conn.commit()
    return {tuple(key): delivery_id for delivery_id, *key in rows}


def finish_deliveries(conn, results: list[tuple[int, datetime | None, str | None]]) -> None:
    """Store the outcome of each delivery: (id, when it was sent, error)."""
    ids, sent_at, errors = (list(x) for x in zip(*results))
    conn.execute(
        """update app.deliveries d
           set status = case when r.error is null then 'sent' else 'failed' end, error = r.error, sent_at = r.sent_at
           from unnest(%s::bigint[], %s::timestamptz[], %s::text[]) as r (id, sent_at, error)
           where d.id = r.id""",
        (ids, sent_at, errors),
    )
    conn.commit()


def delete_old_deliveries(conn, days: int) -> int:
    """Announcements are kept, so sending one again still skips who had it."""
    deleted = conn.execute(
        """delete from app.deliveries
           where scheduled_for < now() - make_interval(days => %s) and kind <> 'announcement'""",
        (days,),
    ).rowcount
    conn.commit()
    return deleted
