{{ config(
    materialized='incremental',
    unique_key='perubahan_key',
    tags=['fact'],
    indexes=[
      {'columns': ['perubahan_key'], 'unique': True},
      {'columns': ['terdeteksi_at']},
      {'columns': ['wilayah_id', 'tanggal']},
    ]
) }}

-- Change log: one row each time Kemenag reported a different time for the same
-- region, day and entry than the previous observation (from either endpoint).
-- A daily value that disagrees with the monthly one shows up here, and so does
-- a later re-fetch that differs from an earlier one.
-- Incremental, so changes stay here after their day has left int_jadwal_observasi.
with ordered as (

    select
        *,
        lag(jam)        over w as jam_sebelumnya,
        lag(sumber)     over w as sumber_sebelumnya,
        lag(fetched_at) over w as fetched_at_sebelumnya
    from {{ ref('int_jadwal_observasi') }}
    window w as (
        partition by wilayah_id, tanggal, waktu
        order by fetched_at, sumber, fetch_id
    )

)

select
    {{ dbt_utils.generate_surrogate_key(['wilayah_id', 'tanggal', 'waktu', 'sumber', 'fetch_id']) }} as perubahan_key,
    wilayah_id,
    tanggal,
    waktu,
    jam_sebelumnya,
    jam                                                         as jam_baru,
    (extract(epoch from (jam - jam_sebelumnya)) / 60)::integer  as selisih_menit,
    sumber_sebelumnya,
    sumber                                                      as sumber_baru,
    fetched_at_sebelumnya,
    fetched_at                                                  as terdeteksi_at
from ordered
where jam_sebelumnya is not null
  and jam <> jam_sebelumnya
