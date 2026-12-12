{{ config(materialized='table') }}

-- Every time value Kemenag has ever told us, from either endpoint.
-- One row per (sumber, fetch, region, day, time entry). Invalid times are dropped
-- here, so they can never replace a valid value downstream.
with bulanan as (

    select
        'bulanan'::text as sumber,
        fetch_id, wilayah_id, tanggal, waktu, jam, is_fardhu, fetched_at
    from {{ ref('stg_kemenag__jadwal_bulanan') }}

),

harian as (

    select
        'harian'::text as sumber,
        fetch_id, wilayah_id, tanggal, waktu, jam, is_fardhu, fetched_at
    from {{ ref('stg_kemenag__jadwal_harian') }}

)

select * from bulanan where jam is not null
union all
select * from harian where jam is not null
