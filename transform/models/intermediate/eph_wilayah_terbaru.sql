{{ config(materialized='ephemeral') }}

-- Latest known version of each region (regions are re-fetched occasionally).
with ranked as (

    select
        *,
        row_number() over (
            partition by wilayah_id
            order by fetched_at desc, fetch_id desc
        ) as rn
    from {{ ref('stg_kemenag__wilayah') }}

)

select
    wilayah_id,
    level,
    nama,
    kabupaten_id,
    lat,
    lng,
    zona,
    fetched_at
from ranked
where rn = 1
