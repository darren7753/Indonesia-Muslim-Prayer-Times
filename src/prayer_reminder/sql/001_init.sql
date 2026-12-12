-- Raw layer: API responses stored exactly as received, append-only.
-- Never update or delete here; dbt builds clean tables on top.

create schema if not exists raw;
create schema if not exists app;
create schema if not exists ops;

create table if not exists raw.kemenag_wilayah (
    id           bigint generated always as identity primary key,
    level        text        not null check (level in ('provinsi', 'kabupaten', 'kecamatan', 'titik_kecamatan')),
    parent_id    integer,                 -- regency id when level = 'kecamatan'
    request_url  text        not null,
    payload      jsonb       not null,
    fetched_at   timestamptz not null default now()
);

create table if not exists raw.kemenag_jadwal_bulanan (
    id           bigint generated always as identity primary key,
    wilayah_id   integer     not null,
    bulan        text        not null check (bulan ~ '^\d{4}-\d{2}$'),
    request_url  text        not null,
    payload      jsonb       not null,
    fetched_at   timestamptz not null default now()
);
create index if not exists kemenag_jadwal_bulanan_lookup
    on raw.kemenag_jadwal_bulanan (wilayah_id, bulan, fetched_at desc);

create table if not exists raw.kemenag_jadwal_harian (
    id           bigint generated always as identity primary key,
    wilayah_id   integer     not null,
    tanggal      date        not null,
    request_url  text        not null,
    payload      jsonb       not null,
    fetched_at   timestamptz not null default now()
);
create index if not exists kemenag_jadwal_harian_lookup
    on raw.kemenag_jadwal_harian (wilayah_id, tanggal, fetched_at desc);

-- App layer: written by the Telegram bot. One region per chat for now.
create table if not exists app.subscriptions (
    chat_id      bigint      primary key,
    wilayah_id   integer     not null,
    is_active    boolean     not null default true,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now()
);

-- Ops layer: one row per job run, for monitoring.
create table if not exists ops.ingestion_runs (
    id            bigint generated always as identity primary key,
    job           text        not null,
    args          jsonb       not null default '{}',
    started_at    timestamptz not null default now(),
    finished_at   timestamptz,
    status        text        not null default 'running' check (status in ('running', 'success', 'partial', 'failed')),
    n_ok          integer     not null default 0,
    n_failed      integer     not null default 0,
    errors        jsonb       not null default '[]'
);
