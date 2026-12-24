{{ config(materialized='table') }}

-- Every time value Kemenag has told us, from either endpoint, for days from
-- `keep_days` ago onwards. Everything downstream only sees those days.
-- One row per (sumber, fetch, region, day, time entry). Invalid times are dropped
-- here, so they can never replace a valid value downstream.
{% set first_day = "(current_date - " ~ var('keep_days') ~ ")" %}
with bulanan as (

    select
        'bulanan'::text as sumber,
        fetch_id, wilayah_id, tanggal, waktu, jam, is_fardhu, fetched_at
    from {{ ref('stg_kemenag__jadwal_bulanan') }}
    where bulan >= to_char({{ first_day }}, 'YYYY-MM')  -- skips old responses before unpacking them
      and tanggal >= {{ first_day }}

),

harian as (

    select
        'harian'::text as sumber,
        fetch_id, wilayah_id, tanggal, waktu, jam, is_fardhu, fetched_at
    from {{ ref('stg_kemenag__jadwal_harian') }}
    where tanggal >= {{ first_day }}

)

select * from bulanan where jam is not null
union all
select * from harian where jam is not null
