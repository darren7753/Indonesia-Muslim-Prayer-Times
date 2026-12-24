// Run with: node --test tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { activePlace, angle, covers, daySchedule, hms, localTime, ruleText } from "../docs/dashboard/clock.js";

const TIMES = [["Imsak", "04:04"], ["Subuh", "04:14"], ["Terbit", "05:34"], ["Duha", "06:03"],
  ["Dzuhur", "11:55"], ["Ashar", "15:21"], ["Maghrib", "18:09"], ["Isya", "19:25"]];
const place = (id, offset = 420) => ({ id, offset, zone: "WIB", days: { "2026-12-21": TIMES, "2026-12-22": TIMES } });
// 21 December 2026 is a Monday.
const wib = (time, day = "2026-12-21") => Date.parse(`${day}T${time}+07:00`);
const monday = { id: 1, place: 2, days: [1], start: "08:00", end: "17:00" };
const data = { home: 1, rules: [monday], places: [place(1), place(2)] };

test("the location changes exactly when its hours start and end", () => {
  assert.equal(activePlace(data, wib("07:59:59")), 1);
  assert.equal(activePlace(data, wib("08:00:00")), 2);
  assert.equal(activePlace(data, wib("16:59:59")), 2);
  assert.equal(activePlace(data, wib("17:00:00")), 1);
  assert.equal(activePlace(data, wib("08:00:00", "2026-12-22")), 1); // Tuesday
});

test("hours use the clock of the rule's own location", () => {
  const wita = { ...data, places: [place(1), place(2, 480)] };
  assert.equal(activePlace(wita, wib("06:59:59")), 1);
  assert.equal(activePlace(wita, wib("07:00:00")), 2); // 08:00 WITA
});

test("hours can run past midnight, past Sunday, or all day", () => {
  const night = { days: [7], start: "22:00", end: "06:00" };
  assert.ok(covers(night, 7, 22 * 60) && covers(night, 1, 5 * 60 + 59));
  assert.ok(!covers(night, 1, 6 * 60) && !covers(night, 7, 5 * 60));
  const all = { days: [1], start: "00:00", end: "00:00" };
  assert.ok(covers(all, 1, 0) && covers(all, 1, 1439) && !covers(all, 2, 0));
});

test("shows what has passed, what is next, and the time left", () => {
  const day = daySchedule(place(1), wib("14:41:20"));
  assert.deepEqual(day.times.map((t) => t.state), [...Array(5).fill("past"), "next", "later", "later"]);
  assert.equal(day.times[2].name, "Sunrise");
  assert.equal(hms(day.left), "00:39:40");
  // At the exact minute the prayer has started, so the next one takes over.
  assert.equal(daySchedule(place(1), wib("15:21:00")).next, 6);
});

test("moves on to tomorrow after Isya", () => {
  const day = daySchedule(place(1), wib("20:30:00"));
  assert.ok(day.tomorrow && day.times.every((t) => t.state !== "past"));
  assert.equal(hms(day.left), "07:34:00");
  assert.equal(daySchedule(place(1), wib("20:30:00", "2026-12-22")), null); // no data for the 23rd
});

test("clock positions and texts", () => {
  assert.equal(angle(15 * 3600), 90);
  assert.equal(angle(6 * 3600), 180);
  assert.equal(localTime(wib("00:30:00"), place(1)).date, "2026-12-21");
  assert.equal(ruleText(monday), "Mon, 08:00–17:00");
  assert.equal(ruleText({ days: [1, 2, 3, 4, 5], start: "08:00", end: "17:00" }), "Mon–Fri, 08:00–17:00");
  assert.equal(ruleText({ days: [1, 2, 3, 4, 5, 6, 7], start: "00:00", end: "00:00" }), "Every day, all day");
});

test("the ring brings out everything that comes in the next 12 hours", () => {
  const bold = (time) => daySchedule(place(1), wib(time)).times
    .filter((t) => !t.other && t.state !== "past").map((t) => t.name).join(" ");
  assert.equal(bold("02:00:00"), "Imsak Subuh Sunrise Duha Dzuhur");
  assert.equal(bold("04:30:00"), "Sunrise Duha Dzuhur Ashar");
  assert.equal(bold("08:27:00"), "Dzuhur Ashar Maghrib Isya");
  assert.equal(bold("13:00:00"), "Ashar Maghrib Isya");
  assert.equal(bold("22:14:00"), "Imsak Subuh Sunrise Duha"); // tomorrow's
  assert.equal(bold("23:54:59"), "Imsak Subuh Sunrise Duha");
  assert.equal(bold("23:55:00"), "Imsak Subuh Sunrise Duha Dzuhur");
});

test("passed morning times fade once Dzuhur is next", () => {
  const faded = (time) => daySchedule(place(1), wib(time)).times.filter((t) => t.other && t.state === "past").length;
  assert.equal(faded("06:02:59"), 0);
  assert.equal(faded("06:03:00"), 4);
});

test("a one-time location comes before the recurring ones, and only once", () => {
  const stay = { id: 2, place: 3, days: null, from: "2026-12-21 09:00", until: "2026-12-22 00:00" };
  const both = { home: 1, rules: [monday, stay], places: [place(1), place(2), place(3)] };
  assert.equal(activePlace(both, wib("08:59:59")), 2);
  assert.equal(activePlace(both, wib("09:00:00")), 3);
  assert.equal(activePlace(both, wib("23:59:59")), 3);
  assert.equal(activePlace(both, wib("00:00:00", "2026-12-22")), 1);
  assert.equal(activePlace(both, wib("09:00:00", "2026-12-28")), 2); // a week later
  const wita = { ...both, places: [place(1), place(2), place(3, 480)] };
  assert.equal(activePlace(wita, wib("08:00:00")), 3); // 09:00 WITA
  assert.equal(ruleText(stay), "One-time: Mon 21 Dec 09:00 – 24:00");
  assert.equal(ruleText({ from: "2026-12-26 18:00", until: "2027-01-03 10:00" }), "One-time: Sat 26 Dec 18:00 – Sun 3 Jan 10:00");
});
