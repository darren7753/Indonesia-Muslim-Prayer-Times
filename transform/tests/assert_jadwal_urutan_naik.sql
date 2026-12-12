-- Within a day, times must strictly increase in the official order
-- (Imsak < Subuh < Terbit < Duha < Dzuhur < Ashar < Maghrib < Isya).
-- Catches swapped or mistyped values, including after a daily override.
with ordered as (
    select
        wilayah_id,
        tanggal,
        waktu,
        jam,
        lag(waktu) over (partition by wilayah_id, tanggal order by urutan) as waktu_sebelumnya,
        lag(jam)   over (partition by wilayah_id, tanggal order by urutan) as jam_sebelumnya
    from {{ ref('fact_jadwal') }}
)
select *
from ordered
where jam_sebelumnya is not null
  and jam <= jam_sebelumnya
