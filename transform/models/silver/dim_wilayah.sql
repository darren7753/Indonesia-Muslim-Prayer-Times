{{ config(
    tags=['dim'],
    indexes=[
      {'columns': ['wilayah_id'], 'unique': True},
      {'columns': ['kabupaten_id']},
      {'columns': ['provinsi_id']},
    ]
) }}

-- All provinces, regencies and districts in one table, with the parent names
-- and time zone resolved, so the bot can show "Kelapa Gading, Jakarta Utara".
with wilayah as (

    select * from {{ ref('eph_wilayah_terbaru') }}

),

provinsi as (select * from wilayah where level = 'provinsi'),
kabupaten as (select * from wilayah where level = 'kabupaten'),

resolved as (

    select
        w.wilayah_id,
        w.level,
        w.nama,
        case w.level
            when 'kecamatan' then w.kabupaten_id
            when 'kabupaten' then w.wilayah_id
        end                                 as kabupaten_id,
        case w.level
            when 'kecamatan' then w.wilayah_id / 10000
            when 'kabupaten' then w.wilayah_id / 100
            else w.wilayah_id
        end                                 as provinsi_id,
        w.lat,
        w.lng,
        w.zona
    from wilayah as w

)

select
    r.wilayah_id,
    r.level,
    r.nama,
    r.kabupaten_id,
    k.nama                                  as kabupaten_nama,
    r.provinsi_id,
    p.nama                                  as provinsi_nama,
    concat_ws(', ', r.nama,
        case when r.level = 'kecamatan' then k.nama end,
        case when r.level <> 'provinsi' then p.nama end
    )                                       as label,
    r.lat,
    r.lng,
    r.zona,
    z.zona_kode,
    z.timezone
from resolved as r
left join kabupaten as k on k.wilayah_id = r.kabupaten_id
left join provinsi as p on p.wilayah_id = r.provinsi_id
left join {{ ref('ref_zona_waktu') }} as z on z.zona = r.zona
