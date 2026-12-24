# Indonesia Muslim Prayer Times Reminder

A Telegram bot that reminds you of every prayer time for any of Indonesia's 7,284 districts (kecamatan), using the official schedule from Kemenag (the Ministry of Religious Affairs).

**Bot:** [@darrens_prayer_times_bot](https://t.me/darrens_prayer_times_bot)

## What it does

- **Pick your district:** with buttons (province → regency/city → district), or share your location and the bot finds the nearest district.
- **More than one location:** keep a home district and add others for certain days and hours with `/schedule` (e.g. the office, Mon–Fri 08:00–17:00).
- **Reminders:** for each of the 8 daily times (Imsak, Subuh, Sunrise, Duha, Dzuhur, Ashar, Maghrib, Isya), one message 30 minutes before, and one when it starts.
- **Tomorrow's schedule** every night at 21:00, in your home district's time zone (WIB, WITA or WIT).
- **Dashboard:** a live clock inside Telegram, with a countdown to the next prayer time for each of your locations.
- **Commands:** `/location`, `/schedule`, `/today`, `/tomorrow`, `/stop`, `/help`.
- **Always up to date:** the schedule is fetched monthly as a backup and again the day before. If Kemenag changes a time, the newer one wins and the change is logged.

## What the messages look like

An example user lives in Kelapa Gading (Jakarta) and works in Serpong (South Tangerang), Mon–Fri 08:00–17:00.

**What the bot sends on its own:**

<table>
<tr>
<td width="33%" align="center"><img src="docs/media/telegram-reminders.webp" alt="Telegram: It's time for Subuh prayer, Sunrise in 30 minutes, Sunrise, and Duha time has started, each with the full location"></td>
<td width="33%" align="center"><img src="docs/media/telegram-locations.webp" alt="Telegram: at 08:00 the location changes to Serpong, the Dzuhur reminders follow Serpong, and at 17:00 it goes back to the home district, Kelapa Gading"></td>
<td width="33%" align="center"><img src="docs/media/telegram-tomorrow.webp" alt="Telegram: Tomorrow's schedule at 21:00, with all 8 times for Kelapa Gading and for Serpong"></td>
</tr>
<tr>
<td align="center"><b>Reminders</b><br><sub>30 minutes before each time, and again when it starts</sub></td>
<td align="center"><b>Location changes</b><br><sub>A message when another location's hours start, and when they end</sub></td>
<td align="center"><b>Tomorrow's schedule</b><br><sub>Every night at 21:00, all 8 times for each location that applies</sub></td>
</tr>
</table>

**What it answers:**

<table>
<tr>
<td width="33%" align="center"><img src="docs/media/telegram-choose-district.webp" alt="Telegram: /location, then DKI Jakarta, Jakarta Utara and Kelapa Gading; the bot saves the home district and shows today's schedule"></td>
<td width="33%" align="center"><img src="docs/media/telegram-add-location.webp" alt="Telegram: /schedule, Add a location, then Serpong, Weekdays and Office hours; the bot saves the second location"></td>
<td width="33%" align="center"><img src="docs/media/telegram-today.webp" alt="Telegram: /today, answered with today's 8 times for Kelapa Gading"></td>
</tr>
<tr>
<td align="center"><b>Choose a district</b><br><sub><code>/location</code>, then province, regency or city, and district</sub></td>
<td align="center"><b>Add another location</b><br><sub><code>/schedule</code>, then the district, days and hours</sub></td>
<td align="center"><b>Any day on request</b><br><sub><code>/today</code> and <code>/tomorrow</code> send the same schedule</sub></td>
</tr>
</table>

<sub>The chats are drawn by <code>tools/make_readme_media.py</code>, which runs the bot's real code for a demo user and records every message and button it would send, with Kemenag's real times for 21 and 22 December 2026. Only the Telegram-style frame around them is redrawn.</sub>

## The dashboard

The **Dashboard** button next to the message box opens a page inside Telegram ([Mini App](https://core.telegram.org/bots/webapps)). A full day for the same user, in about half a minute:

<table>
<tr>
<td width="38%" align="center"><img src="docs/media/dashboard-day.webp" alt="The dashboard through a full Monday: a 12-hour ring with the prayer times and a countdown; the tab switches from Kelapa Gading to Serpong at 08:00 and back at 17:00"></td>
<td>

- **Clock:** a normal 12-hour clock with a dot for every prayer time. The blue dot is the next one.
- **Gold:** the time left until the next prayer time. It shrinks as the time comes closer.
- **Faded times:** 06:00 and 18:00 share a spot on a 12-hour clock, so only the times coming in the next 12 hours are bold. Later ones are faded, and passed ones are grey. After Isya it shows tomorrow.
- **Several locations:** one tab each. It opens on the location that applies now, and switches by itself when another one's hours start or end.
- **Theme:** follows the user's Telegram theme.

</td>
</tr>
</table>

Each user sees only their own locations. Telegram signs the user's ID when the page opens, and a Supabase Edge Function checks that signature before it reads anything:

```mermaid
sequenceDiagram
    actor U as User
    participant P as Page (GitHub Pages)
    participant F as Edge Function
    participant DB as Supabase Postgres

    U->>P: Tap Dashboard in Telegram
    P->>F: Data signed by Telegram
    F->>F: Check the signature with the bot token
    F->>DB: Read this user's locations, rules and 3 days of times
    F-->>P: JSON
    P->>P: Work out the active location and count down, every second
```

The page uses the server's clock, so a phone with the wrong time still counts down correctly, and it reloads the data every 10 minutes to pick up changes made in the bot.

<sub>The animation is recorded by <code>tools/make_dashboard_media.py</code> from the real page, with Kemenag's real times and a clock that slows down around every change.</sub>

## The big picture

The bot and the scheduled jobs run on a small VPS in Jakarta. All data lives in Supabase Postgres and is modelled with dbt, so the server keeps no state and can be rebuilt from this repo.

```mermaid
flowchart LR
    U["Users<br/>Telegram app"] -- "messages" --> TG["Telegram servers"]
    KEM["Kemenag SIHAT<br/>schedules and regions"]

    subgraph vps["VPS, Jakarta (Ubuntu, 1 GB)"]
        BOT["Bot + reminder sender<br/>systemd service"]
        CRON["Cron jobs<br/>daily and monthly fetch"]
    end

    subgraph supa["Supabase Postgres"]
        RAW[("raw<br/>API responses as received")]
        GOLD[("bronze → silver → gold<br/>dbt models")]
        APP[("app<br/>subscriptions, rules, deliveries")]
    end

    TG -- "long polling" --> BOT
    KEM -- "JSON" --> CRON
    CRON -- "store as received" --> RAW
    RAW -- "dbt build" --> GOLD
    BOT -- "reads the schedule" --> GOLD
    BOT -- "writes" --> APP
    U -- "Dashboard button" --> DASH["Dashboard<br/>GitHub Pages + Edge Function"]
    DASH -- "reads" --> GOLD
    DASH -- "reads" --> APP

    classDef app fill:#fff4e0,stroke:#e08a00,color:#222
    classDef data fill:#e6f0ff,stroke:#0060af,color:#222
    classDef ext fill:#f1f1f1,stroke:#777,color:#222
    class U,BOT,CRON,DASH app
    class RAW,GOLD,APP data
    class KEM,TG ext
```

The bot also fetches a district's month from Kemenag the moment someone subscribes to it. Every job run is logged in the `ops` schema, a health check alerts me if the sender stops, and code reaches the server with `git pull` from this repo.

## Data source

[SIHAT Kemenag](https://sihat.kemenag.go.id/jadwal-salat) (Sistem Informasi Hisab Rukyat, Ditjen Bimas Islam). Its website uses internal JSON endpoints that are not documented, so the client is careful with them:

- **Throttled** to about 100 requests per minute, and it slows down further when the rate-limit headers say it is close to the limit.
- **Retries** server errors and timeouts, and turns an unknown region or an `ok: false` reply into a clear error.
- **Keeps every response unchanged** in the `raw` schema, append-only, with the time it was fetched.

| Endpoint | Used for |
|---|---|
| `/api/wilayah?semua=1`, `?kabupaten=<id>`, `?titik=1` | 514 regencies, their districts, and each district's coordinates |
| Page HTML | the 38 provinces |
| `/api/jadwal?wilayah=<id>&bulan=YYYY-MM` | a whole month, as a backup |
| `/api/jadwal?wilayah=<id>&tanggal=YYYY-MM-DD` | one day, fetched the day before |

Region IDs: 2 digits for a province, 4 for a regency/city (`3172` Jakarta Utara), 6 for a district (`317206` Kelapa Gading).

## Data pipeline

```mermaid
flowchart LR
    subgraph raw["raw: append-only JSON"]
        R1[("kemenag_wilayah")]
        R2[("kemenag_jadwal_bulanan<br/>monthly")]
        R3[("kemenag_jadwal_harian<br/>daily")]
    end

    subgraph bronze["bronze: views"]
        B1["stg_kemenag__wilayah"]
        B2["stg_kemenag__jadwal_bulanan"]
        B3["stg_kemenag__jadwal_harian"]
    end

    subgraph inter["intermediate"]
        I1["eph_wilayah_terbaru<br/>latest version of each region"]
        I2["int_jadwal_observasi<br/>every time seen, from both endpoints"]
    end

    subgraph silver["silver"]
        S1["dim_wilayah<br/>7,836 regions with parents and time zone"]
        S2["fact_jadwal<br/>daily value, else monthly"]
        S3["fact_jadwal_perubahan<br/>every time a value changed"]
    end

    subgraph gold["gold: contracts enforced"]
        G1["dm_wilayah<br/>region picker"]
        G2["dm_jadwal_salat<br/>schedule with an exact timestamp"]
    end

    SEED[("seeds<br/>time zones, order of the 8 times")]
    BOTR["Telegram bot"]

    R1 --> B1 --> I1 --> S1
    R2 --> B2 --> I2
    R3 --> B3 --> I2
    I2 --> S2
    I2 --> S3
    SEED --> S1
    SEED --> S2
    S1 --> G1
    S1 --> G2
    S2 --> G2
    G1 --> BOTR
    G2 --> BOTR

    classDef data fill:#e6f0ff,stroke:#0060af,color:#222
    classDef model fill:#fff4e0,stroke:#e08a00,color:#222
    classDef serve fill:#e3f6e8,stroke:#2e9d4f,color:#222
    class R1,R2,R3,SEED data
    class B1,B2,B3,I1,I2,S1,S2,S3 model
    class G1,G2,BOTR serve
```

### Daily beats monthly

Kemenag publishes a month at a time, but a single day can still be corrected later. So every subscribed district gets both, and `fact_jadwal` decides which value to use:

```mermaid
flowchart TD
    M["Monthly fetch on the 25th<br/>next month, as a backup"] --> OBS["int_jadwal_observasi<br/>every value ever fetched"]
    D["Daily fetch at 18:00<br/>tomorrow"] --> OBS
    OBS --> Q{"Daily value for this<br/>district, day and time?"}
    Q -- "yes" --> USE_D["Use the latest daily value"]
    Q -- "no" --> USE_M["Use the latest monthly value"]
    USE_D --> F["fact_jadwal<br/>keeps both values and an is_berbeda flag"]
    USE_M --> F
    OBS --> CH["fact_jadwal_perubahan<br/>logs any value that differs from the one before"]
    F --> GOLD["dm_jadwal_salat<br/>jadwal_at = date + time, in the district's time zone"]

    classDef inflow fill:#e3f6e8,stroke:#2e9d4f,color:#222
    classDef box fill:#fff4e0,stroke:#e08a00,color:#222
    classDef out fill:#ece8ff,stroke:#2f2590,color:#222
    class M,D inflow
    class OBS,Q,USE_D,USE_M,F,CH box
    class GOLD out
```

Because `jadwal_at` is an exact timestamp in the district's own time zone, it compares correctly across WIB, WITA and WIT.

### Only the last 30 days are kept

The schedule tables hold the past 30 days and everything ahead (`keep_days` in `dbt_project.yml`), so they stop growing with every month. With 500 districts and six months of data they take 188 MB instead of 523 MB. The raw responses are never deleted, so older days can be rebuilt, and `fact_jadwal_perubahan` is incremental, so it keeps every change it has logged.

### Tests

- **dbt unit tests** with made-up data: the daily value wins, monthly fills the gaps, the newest fetch wins, and only real changes are logged.
- **dbt data tests:** unique and valid region IDs, every district under a valid parent, every day has all 8 times in ascending order, and the gold contracts match. Failing rows are stored in `dbt_test__audit`.
- **Source freshness:** a warning if the schedule tables stop being updated.
- **node:test** for the dashboard's clock: the active location, what has passed and what is next, and the change to tomorrow.
- **pytest** for the bot: the region picker, paging, Telegram's 64-byte button limit, the message wording, and which district applies to each prayer (windows past midnight, overlaps, time zones).

## Telegram bot

### Subscribing

```mermaid
sequenceDiagram
    actor U as User
    participant TG as Telegram
    participant B as Bot on the VPS
    participant DB as Supabase
    participant K as Kemenag

    U->>TG: /location, then tap Province, Regency, District
    TG->>B: one callback per tap
    B->>DB: Read the choices from gold.dm_wilayah
    B-->>U: Next list of buttons
    U->>TG: Tap Kelapa Gading
    TG->>B: Selected district
    B->>DB: Save to app.subscriptions and log the event
    B->>DB: This month already stored?
    alt not stored yet
        B->>K: Fetch this month
        B->>DB: Save to raw, log the run in ops
        B->>B: Start dbt build in the background
    end
    B->>DB: Today's times, from gold, or raw if dbt has not run yet
    B-->>U: Home district saved, plus today's schedule
```

Sharing a location works the same way. The bot finds the nearest district point with a distance query on `gold.dm_wilayah`, and tells you how far away it is.

Every change is logged to `app.subscription_events` (`subscribe`, `change_region`, `resubscribe`, `unsubscribe`, `blocked`), so sign-ups and churn can be analysed later. `app.subscriptions` only holds the current state.

### Locations by day and time

`/schedule` adds a district with a set of weekdays and a time window, all with buttons (or a typed range such as `08:00-17:00`). For each prayer the bot picks exactly one district:

- A rule applies when that prayer's local time **in the rule's district** falls inside its window. The start is included, the end is not.
- Otherwise the **home district** is used, and the bot says so.
- Rules of one user can't overlap. A window may run past midnight, and belongs to the day it starts.

The bot sends a message when the district changes. Two windows back to back give one message, and changes between 21:00 and 05:00 arrive without a sound.

Rules are stored in `app.schedule_rules`. Removing one only sets `removed_at`, so the history is kept.

### Sending reminders

A job inside the bot runs at the start of every minute:

```mermaid
flowchart TD
    T(["Every minute"]) --> DUE["Find what is due<br/>reminders whose send time fell in the last 5 min,<br/>each from the district that applies then<br/>location changes in the last 5 min<br/>nightly schedules after 21:00 local time"]
    DUE --> SENT{"Already sent?<br/>app.deliveries"}
    SENT -- "yes" --> SKIP["Skip"]
    SENT -- "no" --> CLAIM["Claim it first<br/>insert into app.deliveries"]
    CLAIM --> SEND["Send the Telegram message<br/>25 a second"]
    SEND --> OK{"Result"}
    OK -- "sent" --> DONE["Mark sent<br/>sent_at - scheduled_for = delivery lag"]
    OK -- "user blocked the bot" --> BLK["Mark failed<br/>turn the subscription off, log blocked"]
    OK -- "other error" --> RETRY["Mark failed<br/>claimed again next minute"]
    DONE --> HB["When the run ends<br/>touch the heartbeat file"]

    classDef step fill:#fff4e0,stroke:#e08a00,color:#222
    classDef done fill:#e3f6e8,stroke:#2e9d4f,color:#222
    classDef bad fill:#fdeaea,stroke:#c0392b,color:#222
    class DUE,SENT,CLAIM,SEND,OK step
    class DONE,HB,SKIP done
    class BLK,RETRY bad
```

- **Never twice:** `app.deliveries` has a unique key on chat, kind and ref, and a message is claimed before it is sent. A restart, or two copies of the bot, cannot send the same reminder twice.
- **Never late:** if the bot was down, reminders more than 5 minutes old are skipped instead of arriving at the wrong time.
- **Many people at once:** in one city everybody's reminder is due in the same minute. Messages go out in parallel, 25 a second (Telegram allows about 30), and reminders go before nightly schedules. Subscribers and times are kept in memory and read again only when something changes. The sender has its own database connections, so a rush of sign-ups can't delay it.
- **Records:** `app.deliveries` keeps 7 days; announcements are kept.
- **Wording:** see [What the messages look like](#what-the-messages-look-like).

`tools/load_test.py` runs the real bot against a temporary Postgres and a fake Telegram that are as slow and as strict as the real ones, with everyone due in the same minute while others sign up and send commands:

| People | Last reminder after | Missing or sent twice |
|---|---|---|
| 1,000 | 42 s | 0 |
| 3,000 | 2 min | 0 |

### A day for one subscriber

```mermaid
sequenceDiagram
    participant C as Cron
    participant K as Kemenag
    participant DB as Supabase
    participant B as Bot
    actor U as User in Kelapa Gading

    Note over B,U: 03:29 to 19:19 WIB, two messages per time
    B-->>U: Imsak in 30 minutes, then Imsak
    B-->>U: Subuh, Sunrise, Duha, Dzuhur, Ashar, Maghrib, Isya
    C->>K: 18:00 fetch tomorrow for every subscribed district
    C->>DB: Save to raw, then dbt build and source freshness
    Note over C,DB: A failed step sends an alert to the admin
    B-->>U: 21:00 Tomorrow's schedule
```

## Deployment

A 1 vCPU, 1 GB Ubuntu 24.04 VPS in Jakarta. SSH accepts keys only, the firewall allows only SSH (the bot uses long polling, so nothing listens for the internet), and the app runs as an unprivileged `prayer` user.

```mermaid
flowchart LR
    subgraph vps["VPS"]
        subgraph sysd["systemd"]
            SVC["prayer-bot.service<br/>bot + sender<br/>Restart=always"]
        end
        subgraph cron["cron, user prayer, time zone Asia/Jakarta"]
            J1["18:00 daily<br/>fetch-daily, dbt build, freshness"]
            J2["03:00 on the 25th<br/>fetch-monthly, dbt build"]
            J3["every 5 min<br/>healthcheck.sh"]
        end
        LOCK{{"flock<br/>one dbt build at a time"}}
        HBF[("logs/sender.heartbeat")]
    end

    ADMIN["Admin's Telegram"]

    SVC -- "touches every minute" --> HBF
    J3 -- "checks age" --> HBF
    SVC --> LOCK
    J1 --> LOCK
    J2 --> LOCK
    J1 -- "on failure" --> ADMIN
    J2 -- "on failure" --> ADMIN
    J3 -- "down, then back up" --> ADMIN

    classDef app fill:#fff4e0,stroke:#e08a00,color:#222
    classDef data fill:#e6f0ff,stroke:#0060af,color:#222
    classDef ext fill:#f1f1f1,stroke:#777,color:#222
    class SVC,J1,J2,J3,LOCK app
    class HBF data
    class ADMIN ext
```

| File | What it does |
|---|---|
| `deploy/prayer-bot.service` | Runs the bot and sender, and restarts it if it stops |
| `deploy/run-job.sh` | Runs the daily or monthly job, logs to `logs/`, and sends a Telegram alert with the error lines if a step fails |
| `deploy/healthcheck.sh` | Alerts once when the sender has not run for 5 minutes (crashed, hung, or the database is unreachable), and once when it recovers |
| `deploy/crontab` | The three scheduled entries above |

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

To update: `su - prayer -c 'cd app && git pull && ~/.local/bin/uv sync --no-group dev && ~/.local/bin/uv run --no-sync --env-file .env prayer-reminder init-db' && systemctl restart prayer-bot`

### Dashboard

GitHub Pages serves `docs/` from the `main` branch, so a push updates the page. The function is deployed with the Supabase CLI:

```bash
npx supabase login
npx supabase secrets set PRAYER_BOT_TOKEN=<bot token> --project-ref <project ref>
npx supabase functions deploy prayer-dashboard --use-api --project-ref <project ref>
```

A fork also needs its own addresses: `API` in `docs/dashboard/app.js`, `ORIGIN` in the function, and `DASHBOARD_URL` in `bot.py`.

### Announcing an update

Write the note as plain text in `announcements/`, preview it, then send it:

```bash
uv run --env-file .env prayer-reminder announce announcements/<file>.txt          # only to ALERT_CHAT_ID
uv run --env-file .env prayer-reminder announce announcements/<file>.txt --send   # to every active subscriber
```

Each send is recorded in `app.deliveries` under the file name, so running it again never sends anyone the same note twice.

## Run it yourself

```bash
uv sync
cp .env.example .env          # Supabase connection, Telegram bot token, alert chat id
uv run --env-file .env prayer-reminder init-db
uv run --env-file .env prayer-reminder load-regions
uv run --env-file .env dbt deps && uv run --env-file .env dbt build
uv run --env-file .env prayer-reminder bot
uv run pytest
node --test tests/
```

| Command | What it does |
|---|---|
| `init-db` | Create the `raw`, `app` and `ops` schemas and tables (safe to re-run) |
| `load-regions` | Provinces, regencies, district coordinates, and the districts of every regency (about 520 requests, 5 minutes) |
| `fetch-monthly [--bulan YYYY-MM] [--wilayah ID ...]` | One month per district; defaults to next month and subscribed districts |
| `fetch-daily [--tanggal YYYY-MM-DD] [--wilayah ID ...]` | One day per district; defaults to tomorrow (WIB) and subscribed districts |
| `bot` | Run the Telegram bot and the reminder sender |
| `announce FILE [--send]` | Preview a release note, or send it to all subscribers |

Add `--dry-run --wilayah <id>` to call the API without a database. Every command records its run in `ops.ingestion_runs` and exits with code 1 if any request failed.

## How it is built

| Part | Tools |
|---|---|
| Language and environment | Python 3.12, uv |
| Data source | Kemenag SIHAT, httpx |
| Database | Supabase Postgres, psycopg 3, psycopg_pool |
| Transformations | dbt-core, dbt-postgres, dbt_utils |
| Bot | python-telegram-bot (JobQueue for the sender) |
| Dashboard | Telegram Mini App in plain JavaScript and SVG, Supabase Edge Function (Deno) |
| Hosting | Ubuntu VPS, systemd, cron, GitHub Pages |
| Tests | dbt unit and data tests, pytest, node:test, ruff |

## Project layout

```
src/prayer_reminder/
  kemenag.py      API client (throttling, retries, validation)
  cli.py          init-db, load-regions, fetch-monthly, fetch-daily, bot, announce
  db.py           all SQL used by the app
  bot.py          Telegram handlers and the region picker
  rules_bot.py    the /schedule button flow
  schedule.py     which district applies to which prayer
  announce.py     release notes to subscribers
  sender.py       the every-minute reminder job
  messages.py     every message the bot sends
  sql/            schema migrations for raw, app and ops
transform/        dbt project: bronze, intermediate, silver, gold, seeds, tests
docs/dashboard/   the dashboard page (GitHub Pages)
supabase/         the Edge Function that returns a user's times
deploy/           systemd unit, crontab, job and health-check scripts
announcements/    release notes sent through the bot
tests/            pytest and node:test
tools/            the load test, and scripts that draw the pictures in this README
docs/media/       those pictures
```

To redraw the README pictures after changing a message (needs Google Chrome): `uv run --with playwright --with pillow python tools/make_readme_media.py`. For the dashboard, run `tools/make_dashboard_media.py` the same way.

## License

The code is released under the [MIT License](LICENSE), © Mathew Darren Kusuma. It covers the code only, not the prayer schedules (© Kemenag RI), which belong to their owners and keep their own terms.
