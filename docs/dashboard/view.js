// Draws the dashboard. Every element is created once and then updated in place,
// so CSS can animate each change (see "Motion" in style.css).
import { angle, daySchedule, hms, localTime, ruleText } from "./clock.js";

const CX = 150, CY = 126, R = 80; // centre and radius of the ring, in SVG units
const calm = matchMedia("(prefers-reduced-motion: reduce)");

const apart = (a, b) => Math.min(Math.abs(a - b), 360 - Math.abs(a - b));
const esc = (s) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

const RING = `<svg viewBox="0 0 300 256" aria-hidden="true">
  <g class="marks">${Array.from({ length: 120 }, (_, i) =>
    `<line y1="${i % 10 ? -74 : -70}" y2="-86" stroke-width="${i % 10 ? 2.2 : 3}" transform="translate(${CX} ${CY}) rotate(${i * 3})"/>`).join("")}</g>
  <g class="dots"></g>
  <line class="hand" y1="-66" y2="-90"/>
  <circle class="target" cy="${-R}" r="6.5"/>
  <g class="count" text-anchor="middle"><text class="label" x="${CX}" y="113"></text><text class="left" x="${CX}" y="138"></text></g>
  <g class="labels"></g></svg>`;

export function createView(root) {
  root.innerHTML = `<div class="today"><span class="date"></span><b class="time"></b></div>
    <section class="card">
      <div class="tabs" role="group" aria-label="Locations" hidden></div>
      <div class="place" hidden>
        <div class="top"><div class="about"></div><span class="now">Now</span></div>
        <div class="day">${RING}<div class="tomorrow"><h2>Tomorrow’s times</h2></div><ul></ul></div>
        <p class="note none" hidden>There are no prayer times for this location yet. Please check again in a few minutes.</p>
      </div>
      <p class="note message">Loading…</p>
    </section>
    <p class="source">Source: Kemenag RI (sihat.kemenag.go.id)</p>`;
  const $ = (q) => root.querySelector(q);
  const el = Object.fromEntries(["date", "time", "tabs", "place", "about", "now", "day", "none", "message", "hand", "target", "count", "label", "left", "tomorrow"]
    .map((c) => [c, $(`.${c}`)]));
  const marks = [...root.querySelectorAll(".marks line")];
  const seen = {};   // the last value of everything that only changes now and then
  let rows = [];     // per prayer time: its dot, its label on the ring and its line in the list

  new ResizeObserver(() => { seen.shown = undefined; }).observe(el.tabs); // the marker is measured in pixels

  const changed = (key, value) => seen[key] !== value && ((seen[key] = value), true);
  const text = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const attr = (node, name, value) => { if (node.getAttribute(name) !== value) node.setAttribute(name, value); };
  const move = (node, transform) => { if (node.moved !== transform) node.style.transform = node.moved = transform; };

  /** Fade out, change, fade in. Runs `change` at once when nothing should move. */
  function swap(node, change) {
    node.getAnimations().forEach((a) => a.cancel());
    if (calm.matches || root.classList.contains("still")) return change();
    node.animate({ opacity: [1, 0] }, { duration: 220, easing: "ease-in", fill: "forwards" }).finished.then((a) => {
      const before = node.offsetHeight;
      change();
      a.cancel();
      node.animate({ opacity: [0, 1] }, { duration: 380, easing: "ease-out" });
      if (before && node.offsetHeight !== before) node.animate({ height: [`${before}px`, `${node.offsetHeight}px`] }, { duration: 380, easing: "ease-in-out" });
    }, () => {}); // cancelled by a newer change
  }

  /** Turn an element around the ring: the short way, or always clockwise. */
  function turn(node, deg, clockwise) {
    let by = (((deg - (node.deg ?? deg)) % 360) + 360) % 360;
    if (!clockwise && by > 180) by -= 360;
    node.deg = (node.deg ?? deg) + by;
    move(node, `translate(${CX}px, ${CY}px) rotate(${node.deg}deg)`);
  }

  function makeRows(times) {
    // Prayers are drawn over Imsak, Sunrise and Duha, which can nearly share their spot.
    const order = times.map((_, i) => i).sort((a, b) => times[a].prayer - times[b].prayer);
    $(".dots").innerHTML = order.map((i) => `<circle data-i="${i}" cy="${-R}" r="${times[i].prayer ? 4.5 : 3.2}"/>`).join("");
    $(".labels").innerHTML = times.map((t) => `<g><text>${esc(t.name)}</text><text class="at" y="14"></text></g>`).join("");
    $("ul").innerHTML = times.map((t) => `<li><span>${esc(t.name)}<span class="sr"></span></span><b></b></li>`).join("");
    rows = times.map((_, i) => ({ dot: $(`[data-i="${i}"]`), label: $(".labels").children[i], item: $("ul").children[i] }));
  }

  function drawTabs(places, shown) {
    if (changed("places", JSON.stringify(places.map((p) => [p.id, p.name])))) {
      el.tabs.hidden = places.length < 2;
      el.tabs.innerHTML = `<i></i>${places.map((p) => `<button type="button" data-place="${p.id}">${esc(p.name)}</button>`).join("")}`;
      seen.shown = undefined;
    }
    if (el.tabs.hidden || !changed("shown", shown)) return;
    for (const b of el.tabs.querySelectorAll("button")) b.setAttribute("aria-pressed", Number(b.dataset.place) === shown);
    const tab = el.tabs.querySelector("[aria-pressed=true]");
    Object.assign(el.tabs.firstChild.style, { width: `${tab.offsetWidth}px`, transform: `translateX(${tab.offsetLeft}px)` });
    el.tabs.scrollTo({ left: tab.offsetLeft - (el.tabs.clientWidth - tab.offsetWidth) / 2, behavior: calm.matches ? "auto" : "smooth" });
  }

  function drawPlace(data, place, isActive) {
    const several = data.places.length > 1;
    const rules = data.rules.filter((r) => r.place === place.id).map((r) => `📍 ${ruleText(r)}`);
    const when = !several ? [] : place.id === data.home ? ["🏠 Home"] : rules;
    const html = `<h1>${esc(place.name)}</h1><p class="area">${[esc(place.area), ...when].join("<br>")}</p>`;
    if (changed("about", html)) swap(el.about, () => { el.about.innerHTML = html; });
    el.now.classList.toggle("off", !(several && isActive));
  }

  function drawDay(day, placeId) {
    const { times, next } = day;
    if (changed("names", times.map((t) => t.name).join())) makeRows(times);

    // The hand, and gold for the time left until the next prayer time.
    const hand = angle(day.seconds);
    const ahead = (deg) => (deg - hand + 360) % 360;
    const span = ahead(times[next].angle);
    turn(el.hand, hand);
    marks.forEach((m, i) => {
      const gold = ahead(i * 3) <= span;
      if (m.gold === gold) return;
      m.gold = gold;
      m.style.transitionDelay = gold ? `${Math.round(ahead(i * 3) / span * 500)}ms` : "0ms"; // fills clockwise
      m.classList.toggle("gold", gold);
    });
    const step = (next - (seen.next ?? next) + times.length) % times.length === 1;
    turn(el.target, times[next].angle, step);
    seen.next = next;

    // A label is left out when a more important one is too close.
    const rank = (t) => (t.state === "next" ? 0 : t.other ? 3 : t.prayer ? 1 : 2);
    const labelled = [];
    for (const t of [...times].sort((a, b) => rank(a) - rank(b))) {
      if ((t.prayer || !t.other) && labelled.every((l) => apart(l.angle, t.angle) > 20)) labelled.push(t);
    }
    times.forEach((t, i) => {
      const { dot, label, item } = rows[i];
      const covered = t.other && times.some((o) => !o.other && apart(o.angle, t.angle) < 7);
      const dim = t.other ? " other" : "";
      turn(dot, t.angle);
      attr(dot, "class", `${t.state}${covered ? " off" : dim}`);

      const rad = t.angle * Math.PI / 180, r = R + 17;
      const x = CX + r * Math.sin(rad), y = CY - r * Math.cos(rad);
      move(label, `translate(${x}px, ${y < 60 ? y - 13 : y > 200 ? y + 9 : y}px)`);
      attr(label, "text-anchor", x > 172 ? "start" : x < 128 ? "end" : "middle");
      attr(label, "class", `${t.state}${labelled.includes(t) ? dim : " off"}`);
      text(label.lastChild, t.time);

      attr(item, "class", t.state);
      text(item.querySelector(".sr"), t.state === "past" ? " (passed)" : "");
      text(item.lastChild, t.time);
    });
    el.tomorrow.classList.toggle("open", day.tomorrow);

    const count = () => { text(el.label, `${times[next].name}${day.tomorrow ? " tomorrow" : ""} in`); text(el.left, hms(seen.left)); };
    seen.left = day.left;
    if (changed("count", [placeId, next, day.tomorrow].join())) {
      seen.swapping = true;
      swap(el.count, () => { seen.swapping = false; count(); });
    } else if (!seen.swapping) count();
  }

  return {
    update(data, shown, active, nowMs) {
      const first = el.place.hidden;
      if (first) root.classList.add("still"); // draw the first picture without moving
      el.place.hidden = false;
      el.message.hidden = true;

      const place = data.places.find((p) => p.id === shown);
      const local = localTime(nowMs, place), day = daySchedule(place, nowMs);
      if (changed("date", local.date)) {
        const date = new Date(local.date).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
        swap(el.date, () => { el.date.textContent = date; });
      }
      text(el.time, `${hms(local.seconds).slice(0, 5)} ${place.zone}`);
      drawTabs(data.places, shown);
      drawPlace(data, place, shown === active);
      el.day.hidden = !day;
      el.none.hidden = !!day;
      if (day) drawDay(day, place.id);

      if (first) { root.getBoundingClientRect(); root.classList.remove("still"); }
    },
    message(html) {
      el.message.innerHTML = html;
      el.message.hidden = false;
      el.place.hidden = el.tabs.hidden = true;
      seen.places = undefined;
    },
  };
}
