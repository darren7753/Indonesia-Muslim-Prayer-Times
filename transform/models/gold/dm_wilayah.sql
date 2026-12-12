{{ config(
    indexes=[
      {'columns': ['wilayah_id'], 'unique': True},
      {'columns': ['level', 'provinsi_id']},
      {'columns': ['level', 'kabupaten_id']},
    ]
) }}

-- Region picker for the Telegram bot: province -> regency -> district, plus
-- coordinates for "share location -> nearest district".
select
    wilayah_id,
    level,
    nama,
    kabupaten_id,
    kabupaten_nama,
    provinsi_id,
    provinsi_nama,
    label,
    lat,
    lng,
    zona_kode,
    timezone
from {{ ref('dim_wilayah') }}
