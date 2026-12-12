-- One row per region, day and time entry, per daily fetch.
-- Same shape as stg_kemenag__jadwal_bulanan so the two can be unioned.
select
    r.id                                            as fetch_id,
    r.wilayah_id,
    r.payload -> 'data' ->> 'sumberTitik'           as sumber_titik,
    (r.payload -> 'data' ->> 'tanggal')::date       as tanggal,
    waktu ->> 'nama'                                as waktu,
    waktu ->> 'jam'                                 as jam_teks,
    case
        when waktu ->> 'jam' ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            then (waktu ->> 'jam')::time
    end                                             as jam,
    (waktu ->> 'fardhu')::boolean                   as is_fardhu,
    r.fetched_at
from {{ source('kemenag', 'kemenag_jadwal_harian') }} as r
cross join lateral jsonb_array_elements(r.payload -> 'data' -> 'jadwal') as waktu
