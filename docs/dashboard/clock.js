// Time logic for the dashboard. Pure functions, tested in tests/dashboard.test.mjs.
// Which location applies must match _rule_at in src/prayer_reminder/schedule.py.

const DAY = 24 * 60;
const WEEK = 7 * DAY;

export const LABELS = { Terbit: "Sunrise" }; // Kemenag's names, except this one
const PRAYERS = ["Subuh", "Dzuhur", "Ashar", "Maghrib", "Isya"];

const minutes = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return h * 60 + m; };

/** Local date and time of a place. Indonesia has no daylight saving, so an offset is enough. */
export function localTime(nowMs, place) {
  const d = new Date(nowMs + place.offset * 60_000);
  return {
    date: d.toISOString().slice(0, 10),
    weekday: d.getUTCDay() || 7, // ISO, 1 = Monday
    seconds: d.getUTCHours() * 3600 + d.getUTCMinutes() * 60 + d.getUTCSeconds(),
  };
}

export function covers(rule, weekday, minute) {
  const start = minutes(rule.start);
  const length = (minutes(rule.end) - start + DAY) % DAY || DAY; // equal = 24 hours
  const at = (weekday - 1) * DAY + minute;
  return rule.days.some((d) => (at - ((d - 1) * DAY + start) + WEEK) % WEEK < length);
}

/** Id of the place that applies right now: a one-time rule, else a recurring one, else home. */
export function activePlace(data, nowMs) {
  for (const rule of [...data.rules].sort((a, b) => !!b.from - !!a.from || a.id - b.id)) {
    const { date, weekday, seconds } = localTime(nowMs, data.places.find((p) => p.id === rule.place));
    const now = `${date} ${hms(seconds).slice(0, 5)}`;
    if (rule.from ? rule.from <= now && now < rule.until : covers(rule, weekday, Math.floor(seconds / 60))) return rule.place;
  }
  return data.home;
}

const addDay = (date, n = 1) => new Date(Date.parse(date) + n * 86_400_000).toISOString().slice(0, 10);

/** What to show for a place: the day's times, the next one, and the seconds left.
 *  After the last time of the day it moves on to tomorrow. Null when there is no data. */
export function daySchedule(place, nowMs) {
  const { date, seconds } = localTime(nowMs, place);
  const today = place.days[date];
  const next = today ? today.findIndex(([, t]) => minutes(t) * 60 > seconds) : -1;
  const tomorrow = next < 0;
  const times = tomorrow ? place.days[addDay(date)] : today;
  if (!times) return null;
  const i = tomorrow ? 0 : next;
  // One turn of the clock is 12 hours, so 06:00 and 18:00 share a spot. What comes within
  // the next turn stands out. `other` marks what is further away, and once Dzuhur is next,
  // the morning that has passed.
  const noon = times.findIndex(([name]) => name === "Dzuhur");
  const until = (time) => minutes(time) * 60 + (tomorrow ? 86_400 : 0) - seconds;
  return {
    date, seconds, tomorrow, next: i,
    left: until(times[i][1]),
    times: times.map(([name, time], j) => ({
      name: LABELS[name] ?? name,
      prayer: PRAYERS.includes(name),
      time,
      angle: angle(minutes(time) * 60),
      other: j < i ? j < noon && i >= noon : until(time) > 43_200,
      state: j === i ? "next" : !tomorrow && j < i ? "past" : "later",
    })),
  };
}

/** Degrees on a 12-hour clock, 0 at the top. */
export const angle = (seconds) => (seconds % 43_200) / 120;

export function hms(seconds) {
  return [seconds / 3600, (seconds % 3600) / 60, seconds % 60]
    .map((n) => String(Math.floor(n)).padStart(2, "0")).join(":");
}

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Sat 26 Dec 18:00 – Sun 27 Dec 10:00". An end at midnight is shown as 24:00 of the day before. */
function stayText(from, until) {
  const day = (date) => {
    const d = new Date(date);
    return `${DAYS[(d.getUTCDay() + 6) % 7]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
  };
  const [first, start] = from.split(" ");
  let [last, end] = until.split(" ");
  if (end === "00:00") [last, end] = [addDay(last, -1), "24:00"];
  return `${day(first)} ${start} – ${first === last ? "" : `${day(last)} `}${end}`;
}

export function ruleText({ days, start, end, from, until }) {
  if (from) return `One-time: ${stayText(from, until)}`;
  const d = [...days].sort((a, b) => a - b);
  const run = d.length > 2 && d.at(-1) - d[0] === d.length - 1;
  const when = d.length === 7 ? "Every day" : run ? `${DAYS[d[0] - 1]}–${DAYS[d.at(-1) - 1]}` : d.map((x) => DAYS[x - 1]).join(", ");
  return `${when}, ${start === "00:00" && end === "00:00" ? "all day" : `${start}–${end}`}`;
}
