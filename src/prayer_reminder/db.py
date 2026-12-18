"""Postgres (Supabase) access. Uses the plain Postgres connection string so the
same database works for dbt later."""

from __future__ import annotations

import os
from datetime import date
from importlib.resources import files
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

from prayer_reminder.schedule import Rule, overlapping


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
           where r.removed_at is null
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


def get_region(conn, wilayah_id: int) -> dict | None:
    row = conn.execute(
        """select wilayah_id, level, nama, label, kabupaten_id, provinsi_id, zona_kode, timezone
           from gold.dm_wilayah where wilayah_id = %s""",
        (wilayah_id,),
    ).fetchone()
    if row is None:
        return None
    keys = ("wilayah_id", "level", "nama", "label", "kabupaten_id", "provinsi_id", "zona_kode", "timezone")
    return dict(zip(keys, row))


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


def times_for_day(conn, wilayah_id: int, tanggal: date) -> list[tuple[str, str]]:
    """(waktu, HH:MM) for one day, in order. Reads gold; falls back to the
    latest raw monthly payload when dbt hasn't picked up the data yet."""
    rows = conn.execute(
        """select waktu, to_char(jam, 'HH24:MI') from gold.dm_jadwal_salat
           where wilayah_id = %s and tanggal = %s order by urutan""",
        (wilayah_id, tanggal),
    ).fetchall()
    if rows:
        return [(w, j) for w, j in rows]
    row = conn.execute(
        """select day->'waktu'
           from raw.kemenag_jadwal_bulanan b,
                jsonb_array_elements(b.payload->'data'->'hari') as day
           where b.wilayah_id = %s and b.bulan = %s and day->>'tanggal' = %s
           order by b.fetched_at desc limit 1""",
        (wilayah_id, f"{tanggal:%Y-%m}", tanggal.isoformat()),
    ).fetchone()
    return [(x["nama"], x["jam"]) for x in row[0]] if row else []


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


def list_rules(conn, chat_id: int) -> list[Rule]:
    rows = conn.execute(
        """select wilayah_id, days, start_time, end_time, id, created_at from app.schedule_rules
           where chat_id = %s and removed_at is null order by id""",
        (chat_id,),
    ).fetchall()
    return [Rule(w, tuple(d), a, b, i, c) for w, d, a, b, i, c in rows]


def add_rule(conn, chat_id: int, rule: Rule) -> Rule | None:
    """Store a rule unless it overlaps one; returns the clashing rule if so."""
    # Locking the subscription row stops two quick taps adding the same rule.
    conn.execute("select 1 from app.subscriptions where chat_id = %s for update", (chat_id,))
    clash = overlapping(rule, list_rules(conn, chat_id))
    if clash is None:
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


def due_nightly(conn, hour: int) -> list[dict]:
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
                   and d.status = 'sent'
             )""",
        {"hour": hour},
    )
    cols = [c.name for c in rows.description]
    return [dict(zip(cols, r)) for r in rows.fetchall()]


def claim_delivery(conn, chat_id: int, kind: str, ref: str, wilayah_id: int, scheduled_for) -> int | None:
    """Insert the delivery row before sending. Returns its id, or None if it
    was already sent or another worker holds it. A failed row is retried."""
    row = conn.execute(
        """insert into app.deliveries (chat_id, kind, ref, wilayah_id, scheduled_for)
           values (%s, %s, %s, %s, %s)
           on conflict (chat_id, kind, ref) do update
               set status = 'pending', attempts = app.deliveries.attempts + 1, error = null
               where app.deliveries.status = 'failed'
           returning id""",
        (chat_id, kind, ref, wilayah_id, scheduled_for),
    ).fetchone()
    conn.commit()
    return row[0] if row else None


def finish_delivery(conn, delivery_id: int, error: str | None = None) -> None:
    conn.execute(
        """update app.deliveries
           set status = %s, error = %s, sent_at = case when %s::text is null then now() end
           where id = %s""",
        ("failed" if error else "sent", error, error, delivery_id),
    )
    conn.commit()
