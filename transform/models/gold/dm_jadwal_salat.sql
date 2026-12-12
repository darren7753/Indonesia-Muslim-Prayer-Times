{{ config(
    indexes=[
      {'columns': ['jadwal_key'], 'unique': True},
      {'columns': ['jadwal_at']},
      {'columns': ['wilayah_id', 'tanggal']},
    ]
) }}

-- What the Telegram bot reads: the final schedule with region names and an
-- absolute timestamp, so "what is due in the next minute?" is one range query:
--   where wilayah_id = any(...) and jadwal_at >= now() and jadwal_at < now() + interval '1 minute'
select
    j.jadwal_key,
    j.wilayah_id,
    w.label                                             as wilayah_label,
    w.nama                                              as wilayah_nama,
    w.kabupaten_nama,
    w.provinsi_nama,
    j.tanggal,
    j.waktu,
    j.urutan,
    j.is_fardhu,
    j.jam,
    ((j.tanggal + j.jam) at time zone w.timezone)       as jadwal_at,
    w.zona_kode,
    w.timezone,
    j.sumber,
    j.is_berbeda
from {{ ref('fact_jadwal') }} as j
inner join {{ ref('dim_wilayah') }} as w on w.wilayah_id = j.wilayah_id
