-- Every region-day in the final schedule must have all 8 entries
-- (Imsak, Subuh, Terbit, Duha, Dzuhur, Ashar, Maghrib, Isya).
-- A missing one means a partial API response slipped through.
select
    wilayah_id,
    tanggal,
    count(*) as jumlah_waktu
from {{ ref('fact_jadwal') }}
group by wilayah_id, tanggal
having count(*) <> 8
