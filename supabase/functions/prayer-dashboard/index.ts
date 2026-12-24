// Data for the dashboard (docs/dashboard): the caller's own locations, rules
// and prayer times. Read-only.
import postgres from "npm:postgres@3.4.7";
import { telegramUser } from "./auth.ts";

const TOKEN = Deno.env.get("PRAYER_BOT_TOKEN");
const ORIGIN = "https://darren7753.github.io";

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, {
  max: 2,
  idle_timeout: 20,
  prepare: false,
});

const headers = { "Access-Control-Allow-Origin": ORIGIN, "Cache-Control": "no-store", Vary: "Origin" };
const reply = (status: number, body: unknown) => Response.json(body, { status, headers });

// Home first, then the other locations in the order they were added. Three days
// of times, so the page still works when it stays open past midnight. Times come
// from gold, or from the raw monthly payload until dbt has picked it up (same as
// db.times_for_day in the bot).
const dashboard = (chatId: number) => sql.begin("read only", (tx) => tx`
  with me as (
      select wilayah_id as home from app.subscriptions where chat_id = ${chatId} and is_active
  ), rules as (
      select r.* from me join app.schedule_rules r on r.chat_id = ${chatId} and r.removed_at is null
      join gold.dm_wilayah w on w.wilayah_id = r.wilayah_id
      where r.ends_at is null or r.ends_at > now() at time zone w.timezone
  ), places as (
      select home as id, 0::bigint as sort from me
      union all
      select wilayah_id, min(id) from rules where wilayah_id <> (select home from me) group by wilayah_id
  )
  select me.home,
         (select coalesce(json_agg(json_build_object(
                     'id', id, 'place', wilayah_id, 'days', days,
                     'start', to_char(start_time, 'HH24:MI'), 'end', to_char(end_time, 'HH24:MI'),
                     -- one-time rules have these two instead, in the district's local time
                     'from', to_char(starts_at, 'YYYY-MM-DD HH24:MI'),
                     'until', to_char(ends_at, 'YYYY-MM-DD HH24:MI')) order by id), '[]')
          from rules) as rules,
         (select json_agg(json_build_object(
                     'id', w.wilayah_id,
                     'name', w.nama,
                     'area', substr(w.label, length(w.nama) + 3),
                     'zone', w.zona_kode,
                     'offset', extract(epoch from (now() at time zone w.timezone) - (now() at time zone 'UTC'))::int / 60,
                     'days', d.days) order by p.sort)
          from places p
          join gold.dm_wilayah w on w.wilayah_id = p.id
          cross join lateral (
              select json_object_agg(day.date, day.times) filter (where day.times is not null) as days
              from (
                  select g::date::text as date,
                         coalesce(
                             (select json_agg(json_build_array(waktu, to_char(jam, 'HH24:MI')) order by urutan)
                              from gold.dm_jadwal_salat where wilayah_id = w.wilayah_id and tanggal = g::date),
                             (select (select json_agg(json_build_array(t->>'nama', t->>'jam') order by n)
                                      from jsonb_array_elements(h->'waktu') with ordinality as x(t, n))
                              from raw.kemenag_jadwal_bulanan b, jsonb_array_elements(b.payload->'data'->'hari') as h
                              where b.wilayah_id = w.wilayah_id and b.bulan = to_char(g, 'YYYY-MM')
                                and h->>'tanggal' = g::date::text
                              order by b.fetched_at desc limit 1)
                         ) as times
                  from generate_series((now() at time zone w.timezone)::date::timestamp,
                                       (now() at time zone w.timezone)::date::timestamp + interval '2 days',
                                       interval '1 day') as g
              ) as day
          ) as d) as places
  from me`);

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { headers: { ...headers, "Access-Control-Allow-Methods": "POST" } });
  }
  if (req.method !== "POST") return reply(405, { error: "method" });
  if (!TOKEN) return reply(500, { error: "PRAYER_BOT_TOKEN is not set" });
  try {
    const user = await telegramUser((await req.text()).slice(0, 8192), TOKEN);
    if (user === null) return reply(401, { error: "signature" });
    const [row] = await dashboard(user);
    if (!row) return reply(404, { error: "no location" });
    for (const place of row.places) place.days ??= {};
    return reply(200, { now: Date.now(), ...row });
  } catch (err) {
    console.error(err);
    return reply(500, { error: "server" });
  }
});
