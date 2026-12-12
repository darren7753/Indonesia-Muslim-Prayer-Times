# Indonesia Muslim Prayer Times Reminder

Telegram reminders for the five daily prayers, for any of Indonesia's 7,284 districts (kecamatan), using official Kemenag data.

> Work in progress.

## Data source
[SIHAT Kemenag](https://sihat.kemenag.go.id/jadwal-salat) (Sistem Informasi Hisab Rukyat, Ditjen Bimas Islam). Its website uses internal JSON endpoints; these are undocumented, so the client is throttled to ~100 requests/minute and stores every response unchanged.

## Pipeline
```
Kemenag SIHAT ──► raw.* (append-only JSON) ──► dbt staging ──► marts ──► Telegram bot
                  ops.ingestion_runs (one row per job run)
```
- **Monthly job** fetches next month for every subscribed region, as a backup.
- **Daily job** (20:00 WIB) fetches tomorrow. If it differs from the monthly data, the daily value wins and the change is logged.

## Setup
```bash
uv sync
cp .env.example .env          # add your Supabase connection string
uv run prayer-reminder init-db
uv run prayer-reminder load-regions
```

## Commands
| Command | What it does |
|---|---|
| `init-db` | Create schemas and tables (safe to re-run) |
| `load-regions` | Provinces, regencies, district coordinates, and districts for every regency (~520 requests, ~6 min) |
| `fetch-monthly [--bulan YYYY-MM] [--wilayah ID ...]` | One month per region; defaults to next month and subscribed regions |
| `fetch-daily [--tanggal YYYY-MM-DD] [--wilayah ID ...]` | One day per region; defaults to tomorrow (WIB) and subscribed regions |

Add `--dry-run --wilayah <id>` to call the API without a database. Commands exit with code 1 if any request failed.

## Transformations (dbt)
The dbt project is in `transform/`. From the repo root:
```bash
uv run --env-file .env dbt deps     # first time only
uv run --env-file .env dbt build    # seeds, models, unit tests, data tests
uv run --env-file .env dbt source freshness
```

| Layer | Schema | Models |
|---|---|---|
| Bronze (views) | `bronze` | `stg_kemenag__wilayah`, `stg_kemenag__jadwal_bulanan`, `stg_kemenag__jadwal_harian`: JSON flattened, one row per item per fetch |
| Intermediate | `intermediate` | `eph_wilayah_terbaru` (ephemeral), `int_jadwal_observasi`: every valid time from both endpoints |
| Silver | `silver` | `dim_wilayah`, `fact_jadwal` (daily value, else monthly), `fact_jadwal_perubahan` (every time a value changed) |
| Gold | `gold` | `dm_jadwal_salat`: what the bot reads, with an absolute `jadwal_at` timestamp. Contract enforced. |
| Seeds | `reference` | `ref_zona_waktu` (WIB/WITA/WIT), `ref_waktu_salat` (order of the 8 daily times) |

Tests: unit tests for the daily-over-monthly rule and change detection; singular tests that every day has 8 times in ascending order; source freshness on both schedule tables. Failing rows are stored in `dbt_test__audit`.

## Region IDs
- Regency/city: 4 digits, e.g. `3174` Jakarta Selatan
- District: 6 digits, e.g. `317401` Tebet
