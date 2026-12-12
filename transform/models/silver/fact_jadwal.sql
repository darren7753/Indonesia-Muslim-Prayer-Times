{{ config(
    tags=['fact'],
    indexes=[
      {'columns': ['jadwal_key'], 'unique': True},
      {'columns': ['wilayah_id', 'tanggal']},
      {'columns': ['tanggal']},
    ]
) }}

-- The schedule the bot should use: one row per region, day and time entry.
-- Rule: the latest daily value wins; if there is none, the latest monthly value.
-- Both values are kept so differences are visible.
with latest_per_source as (

    select
        *,
        row_number() over (
            partition by wilayah_id, tanggal, waktu, sumber
            order by fetched_at desc, fetch_id desc
        ) as rn
    from {{ ref('int_jadwal_observasi') }}

),

by_source as (

    select
        wilayah_id,
        tanggal,
        waktu,
        max(jam)        filter (where sumber = 'bulanan') as jam_bulanan,
        max(jam)        filter (where sumber = 'harian')  as jam_harian,
        max(fetched_at) filter (where sumber = 'bulanan') as bulanan_fetched_at,
        max(fetched_at) filter (where sumber = 'harian')  as harian_fetched_at
    from latest_per_source
    where rn = 1
    group by wilayah_id, tanggal, waktu

)

select
    {{ dbt_utils.generate_surrogate_key(['s.wilayah_id', 's.tanggal', 's.waktu']) }} as jadwal_key,
    s.wilayah_id,
    s.tanggal,
    s.waktu,
    ws.urutan,
    ws.is_fardhu,
    coalesce(s.jam_harian, s.jam_bulanan)                       as jam,
    case when s.jam_harian is not null then 'harian' else 'bulanan' end as sumber,
    s.jam_bulanan,
    s.jam_harian,
    coalesce(s.jam_harian <> s.jam_bulanan, false)              as is_berbeda,
    s.bulanan_fetched_at,
    s.harian_fetched_at
from by_source as s
left join {{ ref('ref_waktu_salat') }} as ws on ws.waktu = s.waktu
