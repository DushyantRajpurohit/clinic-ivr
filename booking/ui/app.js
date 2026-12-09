// Demo appointment book: polls the booking service once a second and follows the latest call.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const DAY = new Intl.DateTimeFormat("en-IN", { weekday: "short" });
const DATE = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short" });

let clinics = [];
let clinic = null;
let day = null;
let serverNow = null;
let lastEvent = 0;
let events = [];
let offered = new Map();   // "clinic|start" -> key the caller presses
let fresh = new Set();     // slot keys to animate once
let freshEvents = new Set();

function time12(hhmm) {
  let [h, m] = hhmm.split(":").map(Number);
  const ap = h < 12 ? "AM" : "PM";
  h = h % 12 || 12;
  return `${h}:${String(m).padStart(2, "0")} ${ap}`;
}
const masked = (p) => { const d = String(p || "").replace(/\D/g, ""); return d ? `••${d.slice(-4)}` : "withheld"; };
const nameOf = (id) => clinics.find((c) => c.id === id)?.name || id;
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const addDays = (iso, n) => { const d = new Date(`${iso}T12:00`); d.setDate(d.getDate() + n); return isoDay(d); };
function dayLabel(iso) {
  const d = new Date(`${iso}T12:00`);
  const today = serverNow.slice(0, 10);
  const tomorrow = addDays(today, 1);
  return iso === today ? "Today" : iso === tomorrow ? "Tomorrow" : DAY.format(d);
}
const slotText = (start) => `${dayLabel(start.slice(0, 10))} ${time12(start.slice(11, 16))}`;

async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

function renderClinics() {
  $("[data-clinics]").innerHTML = clinics.map((c) => `<li><button type="button" data-id="${esc(c.id)}"
    aria-current="${c.id === clinic}"><b>${esc(c.name)}</b><span>${esc(c.doctor)}</span></button></li>`).join("");
  const c = clinics.find((x) => x.id === clinic);
  $("[data-clinic-name]").textContent = c?.name || "";
  $("[data-doctor]").textContent = c ? `${c.doctor} · 15-minute appointments` : "";
}

function renderDays() {
  const days = Array.from({ length: 7 }, (_, i) => addDays(serverNow.slice(0, 10), i));
  $("[data-days]").innerHTML = days.map((iso) => {
    const d = new Date(`${iso}T12:00`);
    return `<button type="button" role="tab" data-day="${iso}" aria-selected="${iso === day}">
      <b>${esc(dayLabel(iso))}</b><span>${esc(DATE.format(d))}</span></button>`;
  }).join("");
}

async function renderGrid() {
  const { slots } = await get(`/api/slots?clinic=${encodeURIComponent(clinic)}&date=${day}`);
  const now = serverNow.slice(0, 16);
  const groups = { Morning: [], Afternoon: [], Evening: [] };
  for (const s of slots) {
    const h = Number(s.start.slice(11, 13));
    groups[h < 12 ? "Morning" : h < 16 ? "Afternoon" : "Evening"].push(s);
  }
  const chip = (s) => {
    const k = `${s.clinic}|${s.start}`;
    const key = offered.get(k);
    let cls, label;
    if (s.status === "booked" && s.source === "ivr") { cls = "phone"; label = `Phone ${masked(s.phone)}`; }
    else if (s.status === "booked") { cls = "desk"; label = "Booked"; }
    else if (key && s.start >= now) { cls = "offer"; label = `Offered: press ${key}`; }
    else if (s.start < now) { cls = "desk past"; label = "Past"; }
    else { cls = "free"; label = "Free"; }
    const badge = key && cls === "offer" ? `<i class="key" aria-hidden="true">${key}</i>` : "";
    return `<li class="slot ${cls} ${fresh.has(k) ? "fresh" : ""}" title="${esc(s.booking_id ? `Booking ${s.booking_id}` : "")}">
      ${badge}<b class="num">${time12(s.start.slice(11, 16))}</b><span>${esc(label)}</span></li>`;
  };
  const html = Object.entries(groups).filter(([, list]) => list.length).map(([name, list]) =>
    `<div class="session"><h3>${name}</h3><ul class="slots">${list.map(chip).join("")}</ul></div>`).join("");
  $("[data-grid]").innerHTML = html || `<p class="empty">The doctor has no appointments on this day.</p>`;
  fresh.clear();
}

function renderFeed() {
  const el = $("[data-feed]");
  if (!events.length) { el.innerHTML = `<li class="none">No calls yet. Call a clinic and press 1.</li>`; return; }
  el.innerHTML = events.slice(0, 14).map((e) => {
    const at = time12(e.at.slice(11, 16));
    let title, sub;
    if (e.kind === "offer") {
      title = `${masked(e.phone)} heard ${e.data.slots.length} free time${e.data.slots.length === 1 ? "" : "s"}`;
      sub = e.data.slots.length ? e.data.slots.map((s, i) => `${i + 1}: ${slotText(s)}`).join(" · ") : "No free times";
    } else if (e.kind === "booked") {
      title = `Booked ${slotText(e.data.start)}`;
      sub = `${masked(e.phone)} · ${e.data.booking_id}`;
    } else {
      title = `${slotText(e.data.start)} was just taken`;
      sub = `${masked(e.phone)} heard other times`;
    }
    return `<li class="ev ${e.kind} ${freshEvents.has(e.id) ? "fresh" : ""}"><b>${esc(title)}</b>
      <span>${esc(nameOf(e.clinic))} · ${at}</span><span>${esc(sub)}</span></li>`;
  }).join("");
  freshEvents.clear();
}

async function poll() {
  try {
    const info = await get("/api/clinics");
    serverNow = info.now;
    $("[data-clock]").textContent = `${dayLabel(serverNow.slice(0, 10))}, ${time12(serverNow.slice(11, 16))}`;
    if (!clinics.length) {
      clinics = info.clinics;
      clinic = clinics[0]?.id;
      day = serverNow.slice(0, 10);
    }
    const { events: newer } = await get(`/api/events?since=${lastEvent}`);
    if (newer.length) {
      const first = lastEvent === 0;
      lastEvent = Math.max(...newer.map((e) => e.id));
      events = [...newer, ...events].sort((a, b) => b.id - a.id).slice(0, 50);
      // the newest offer is what the caller is choosing from right now
      // (until that call books: then its offer is over)
      let lastOffer = events.find((e) => e.kind === "offer");
      if (lastOffer && events.some((e) => e.kind === "booked" && e.call_id === lastOffer.call_id)) lastOffer = null;
      offered = new Map((lastOffer?.data.slots || []).map((s, i) => [`${lastOffer.clinic}|${s}`, i + 1]));
      if (!first) {
        newer.forEach((e) => freshEvents.add(e.id));
        const top = newer[0];
        const focus = top.kind === "offer" ? top.data.slots[0] : top.data.start;
        if (focus) { clinic = top.clinic; day = focus.slice(0, 10); }
        if (top.kind === "booked") fresh.add(`${top.clinic}|${top.data.start}`);
        if (top.kind === "offer") top.data.slots.forEach((s) => fresh.add(`${top.clinic}|${s}`));
      }
    }
    renderClinics();
    renderDays();
    await renderGrid();
    renderFeed();
  } catch (err) {
    console.error(err);
  }
  setTimeout(poll, 1000);
}

document.addEventListener("click", async (e) => {
  const c = e.target.closest("[data-id]");
  if (c) { clinic = c.dataset.id; renderClinics(); await renderGrid(); return; }
  const d = e.target.closest("[data-day]");
  if (d) { day = d.dataset.day; renderDays(); await renderGrid(); return; }
  if (e.target.closest("[data-reset]")) {
    await fetch("/api/reset", { method: "POST", body: "{}" });
    events = []; lastEvent = 0; offered = new Map();
    renderFeed(); await renderGrid();
  }
});

poll();
