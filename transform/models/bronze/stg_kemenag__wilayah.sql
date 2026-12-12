-- One row per region per fetch, flattened from the JSON list responses.
-- Every fetch is kept; picking the latest happens in intermediate.
with responses as (

    select *
    from {{ source('kemenag', 'kemenag_wilayah') }}
    where level in ('provinsi', 'kabupaten', 'kecamatan')

)

select
    r.id                                    as fetch_id,
    r.level,
    (item ->> 'id')::integer                as wilayah_id,
    item ->> 'nama'                         as nama,
    case when r.level = 'kecamatan' then r.parent_id end as kabupaten_id,
    (item ->> 'lat')::numeric(8, 5)         as lat,
    (item ->> 'lng')::numeric(8, 5)         as lng,
    (item ->> 'zona')::smallint             as zona,
    r.fetched_at
from responses as r
cross join lateral jsonb_array_elements(r.payload -> 'data') as item
