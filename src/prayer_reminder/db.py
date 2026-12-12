"""Postgres (Supabase) access. Uses the plain Postgres connection string so the
same database works for dbt later."""

from __future__ import annotations

import os
from importlib.resources import files
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb


def connect() -> psycopg.Connection:
    load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    return psycopg.connect(url)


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
        "select distinct wilayah_id from app.subscriptions where is_active order by 1"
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
