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
- **Daily job** (18:00 WIB, so it lands before 21:00 in WIT) fetches tomorrow. If it differs from the monthly data, the daily value wins and the change is logged.

## Setup
```bash
uv sync
cp .env.example .env          # add your Supabase connection string and bot token
uv run --env-file .env prayer-reminder init-db
uv run --env-file .env prayer-reminder load-regions
uv run --env-file .env dbt deps && uv run --env-file .env dbt build
uv run --env-file .env prayer-reminder bot
```

## Commands
| Command | What it does |
|---|---|
| `init-db` | Create schemas and tables (safe to re-run) |
| `load-regions` | Provinces, regencies, district coordinates, and districts for every regency (~520 requests, ~6 min) |
| `fetch-monthly [--bulan YYYY-MM] [--wilayah ID ...]` | One month per region; defaults to next month and subscribed regions |
| `fetch-daily [--tanggal YYYY-MM-DD] [--wilayah ID ...]` | One day per region; defaults to tomorrow (WIB) and subscribed regions |
| `bot` | Run the Telegram bot (long polling) |

Add `--dry-run --wilayah <id>` to call the API without a database. Commands exit with code 1 if any request failed.

## Telegram bot
Users choose a district with buttons (province → regency/city → district, paginated) or share their location, which picks the nearest district point. Commands: `/location`, `/today`, `/tomorrow`, `/stop`, `/help`.

**What users receive**
- For each of the 8 daily times (Imsak, Subuh, Sunrise, Duha, Dzuhur, Ashar, Maghrib, Isya): one message 30 minutes before, and one when it starts.
- Tomorrow's full schedule every night at 21:00, in the district's own time zone (WIB/WITA/WIT).

**When someone subscribes**, the bot:
1. Saves the subscription to `app.subscriptions`, and logs the event to `app.subscription_events` (`subscribe`, `change_region`, `resubscribe`, `unsubscribe`, `blocked`).
2. Fetches the current month for that district if it isn't stored yet, plus next month from the 25th on. The fetch is logged as `subscribe-backfill` in `ops.ingestion_runs`.
3. Replies with today's times, read from the gold layer, or from the raw data if dbt hasn't processed the district yet.
4. Runs `dbt build` in the background. Requests that arrive during a build are merged into a single follow-up build.

**Sender** (`sender.py`): a job inside the bot process that runs every minute.
- **Which reminders:** a single query on `gold.dm_jadwal_salat` finds the reminders whose send time fell in the last 5 minutes.
- **No duplicates:** each message is first claimed with an insert into `app.deliveries`, which has a unique key on chat, kind and ref, so a restart never sends anything twice.
- **Failures:** a failed send is retried on the next run. If a user has blocked the bot, their subscription is turned off.
- **Delivery lag** is `sent_at - scheduled_for`.

The bot reads only `gold.dm_wilayah` and `gold.dm_jadwal_salat`.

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
| Gold | `gold` | `dm_jadwal_salat` (schedule with an absolute `jadwal_at` timestamp), `dm_wilayah` (region picker and coordinates). Contracts enforced. |
| Seeds | `reference` | `ref_zona_waktu` (WIB/WITA/WIT), `ref_waktu_salat` (order of the 8 daily times) |

Tests: unit tests for the daily-over-monthly rule and change detection; singular tests that every day has 8 times in ascending order; source freshness on both schedule tables. Failing rows are stored in `dbt_test__audit`.

## Deployment
Runs on a 1 vCPU / 1 GB Ubuntu 24.04 VPS in Jakarta. The data stays in Supabase, so the server holds no state and can be rebuilt from this repo.

| Piece | How |
|---|---|
| Bot and sender | `deploy/prayer-bot.service`: a systemd unit run as an unprivileged `prayer` user, `Restart=always` |
| Daily job, 18:00 WIB | `deploy/run-job.sh daily`: `fetch-daily`, `dbt build`, `dbt source freshness` |
| Monthly job, 25th at 03:00 | `deploy/run-job.sh monthly`: `fetch-monthly`, `dbt build` |
| Alerts | If a job fails, `run-job.sh` sends a Telegram message to `ALERT_CHAT_ID` with the error lines |
| Concurrency | Cron and the bot take the same `flock` before running `dbt build` |

To set up a new server:
```bash
useradd --system --create-home --home-dir /opt/prayer --shell /bin/bash prayer
su - prayer -c 'curl -LsSf https://astral.sh/uv/install.sh | sh'
su - prayer -c 'git clone https://github.com/darren7753/Indonesia-Muslim-Prayer-Times-Reminder.git app && cd app && ~/.local/bin/uv sync --no-group dev'
# copy .env to /opt/prayer/app/.env (chmod 600), then:
su - prayer -c 'cd app && ~/.local/bin/uv run --no-sync --env-file .env dbt deps'
cp /opt/prayer/app/deploy/prayer-bot.service /etc/systemd/system/ && systemctl enable --now prayer-bot
crontab -u prayer /opt/prayer/app/deploy/crontab
timedatectl set-timezone Asia/Jakarta
```

To update: `su - prayer -c 'cd app && git pull && ~/.local/bin/uv sync --no-group dev' && systemctl restart prayer-bot`

## Tests
```bash
uv run pytest
```

## Region IDs
- Regency/city: 4 digits, e.g. `3174` Jakarta Selatan
- District: 6 digits, e.g. `317401` Tebet

## License
[MIT](LICENSE)
