-- One row per region, day and time entry, per monthly fetch.
-- `jam` is null when the API sends something that is not a valid HH:MM,
-- so a bad value can never override a good one downstream.
select
    r.id                                            as fetch_id,
    r.wilayah_id,
    r.bulan,
    r.payload -> 'data' ->> 'sumberTitik'           as sumber_titik,
    (hari ->> 'tanggal')::date                      as tanggal,
    waktu ->> 'nama'                                as waktu,
    waktu ->> 'jam'                                 as jam_teks,
    case
        when waktu ->> 'jam' ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            then (waktu ->> 'jam')::time
    end                                             as jam,
    (waktu ->> 'fardhu')::boolean                   as is_fardhu,
    r.fetched_at
from {{ source('kemenag', 'kemenag_jadwal_bulanan') }} as r
cross join lateral jsonb_array_elements(r.payload -> 'data' -> 'hari') as hari
cross join lateral jsonb_array_elements(hari -> 'waktu') as waktu
