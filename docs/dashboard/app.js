import { activePlace } from "./clock.js";
import { createView } from "./view.js";

const API = "https://tkkdqsbsndoitvwsuwfr.supabase.co/functions/v1/prayer-dashboard";
const REFRESH_MS = 10 * 60_000; // picks up changes made in the bot while the page is open

const tg = window.Telegram?.WebApp;
const root = document.querySelector("main");
const view = createView(root);

let data;          // {now, home, rules, places}
let skew = 0;      // server clock minus this device's clock
let active;        // place that applies now
let shown;         // place on screen
let loadedAt = 0;
let loading = false;

const now = () => Date.now() + skew;

function tick() {
  if (!data) return;
  // When another location takes over, show it, even if the user was looking at a different one.
  const current = activePlace(data, now());
  if (current !== active) active = shown = current;
  view.update(data, shown, active, now());
}

function note(text, retry) {
  data = undefined;
  view.message(text + (retry ? '<button type="button" class="retry">Try again</button>' : ""));
}

async function load() {
  if (loading) return;
  loading = true;
  try {
    const sent = Date.now();
    const res = await fetch(API, { method: "POST", body: tg.initData, signal: AbortSignal.timeout(15_000) });
    if (res.status === 401) return note("This page has expired. Please close it and open it again from the bot.");
    if (res.status === 404) return note("You don’t have a location yet. Send /location to the bot to choose one.");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const fresh = await res.json();
    skew = fresh.now - (sent + Date.now()) / 2;
    data = fresh;
    loadedAt = Date.now();
    if (!data.places.some((p) => p.id === shown)) shown = active = undefined;
    tick();
  } catch (err) {
    console.error(err);
    // A failed refresh keeps the times already on screen.
    if (!data) note("Couldn’t load your prayer times. Please check your connection.", true);
  } finally {
    loading = false;
  }
}

root.addEventListener("click", (e) => {
  if (e.target.closest(".retry")) return load();
  const tab = e.target.closest("[data-place]");
  if (tab) { shown = Number(tab.dataset.place); tick(); }
});

if (tg?.initData) {
  const theme = () => document.documentElement.classList.toggle("dark", tg.colorScheme === "dark");
  theme();
  tg.onEvent("themeChanged", theme);
  tg.ready();
  tg.expand();
  load();
  setInterval(() => {
    tick();
    if (data && !document.hidden && Date.now() - loadedAt > REFRESH_MS) load();
  }, 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { tick(); load(); } });
} else {
  note('Open this page from <a href="https://t.me/darrens_prayer_times_bot">the bot</a> in Telegram.');
}
