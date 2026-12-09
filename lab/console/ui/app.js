/* Clinic IVR lab console (LiveKit). Two WebRTC phones (JsSIP) + live state from server.py.
   Design system: DESIGN.md. No animation loops here: CSS transitions do the motion, and the
   intervals below only poll the lab and tick clocks. */
"use strict";

// Same origin as the page (demo_server proxies /ws), so one tunnel or one HTTPS name carries both.
const WS_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
// ICE servers (STUN, and a TURN relay when configured) arrive from /api/config before any call.
let PC_CONFIG = { iceServers: [] };
fetch("/api/config").then((r) => {
  if (r.status === 401) { location.href = "/"; return null; }
  return r.json();
}).then((c) => {
  if (c) PC_CONFIG = { iceServers: c.iceServers, iceTransportPolicy: c.relayOnly ? "relay" : "all" };
}).catch(() => {});
const SIP_DOMAIN = "lab.local";
// The lab Asterisk doesn't challenge these (local lab only); JsSIP still wants a password.
const ACCOUNTS = {
  patient: { user: "webpatient", password: "lab" },
  staff: { user: "webstaff", password: "lab" },
};
const TRACK = ["dial", "trunk", "language", "welcome", "menu", "ringing", "outcome"];
const STEP_TO_NODE = { routing: "trunk", language: "language", welcome: "welcome", menu: "menu",
  info: "menu", booking: "menu", booked: "outcome", ringing: "ringing", connected: "outcome", voicemail: "outcome", closed: "outcome",
  unknown: "outcome" };
// Call-log outcomes written by the agent.
const OUTCOME = {
  transferred: "Put through", booked: "Booked", voicemail: "Voicemail", missed: "Missed", all_busy: "Missed",
  closed: "Closed", unknown: "Unknown number", transfer_error: "Transfer failed",
  menu: "Hung up", info: "Hung up", welcome: "Hung up", language: "Hung up", abandoned: "Hung up",
  transfer: "Hung up",
};
const STAGE_TEXT = {
  abandoned: "before the menu", language: "at the language choice", welcome: "during the welcome",
  menu: "at the menu", info: "listening to information", transfer: "while being transferred",
  all_busy: "nobody answered, no message", closed: "clinic closed", transfer_error: "the transfer failed",
  unknown: "number not in service",
};
const PUT_THROUGH = new Set(["transferred"]);
const fmtSlot = (s) => (s ? new Date(`${s}:00`).toLocaleString("en-IN", { weekday: "short", hour: "numeric", minute: "2-digit" }) : "");
const KEYS = [["1", ""], ["2", "ABC"], ["3", "DEF"], ["4", "GHI"], ["5", "JKL"], ["6", "MNO"],
  ["7", "PQRS"], ["8", "TUV"], ["9", "WXYZ"], ["*", ""], ["0", "+"], ["#", ""]];
const ICON = {
  phone: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2c.3-.3.7-.4 1-.2 1.1.4 2.3.6 3.6.6.6 0 1 .4 1 1V20c0 .6-.4 1-1 1A17 17 0 0 1 3 4c0-.6.4-1 1-1h3.5c.6 0 1 .4 1 1 0 1.3.2 2.5.6 3.6.1.3 0 .7-.2 1z"/></svg>',
  missed: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3.6 14.6c-.5-.5-.5-1.3 0-1.8 4.6-4 12.2-4 16.8 0 .5.5.5 1.3 0 1.8l-1.6 1.5c-.4.4-1.1.5-1.6.1l-2-1.5a1.2 1.2 0 0 1-.5-1.1l.2-1.4a10.6 10.6 0 0 0-5.8 0l.2 1.4c.1.4-.1.9-.5 1.1l-2 1.5c-.5.4-1.2.3-1.6-.1z"/></svg>',
  voicemail: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 7a4.5 4.5 0 0 1 3.6 7.2h3.8A4.5 4.5 0 1 1 17.5 16h-11a4.5 4.5 0 0 1 0-9zm0 2a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zm11 0a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z"/></svg>',
  play: '<svg class="i-play" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 1.5v9l7.5-4.5z"/></svg><svg class="i-pause" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 1.5h2.5v9H2.5zm4.5 0h2.5v9H7z"/></svg>',
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const digits = (s) => String(s ?? "").replace(/\D/g, "");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

function prettyNumber(raw) {
  let d = digits(raw);
  if (d.length > 10) d = d.slice(-10);
  if (d.length !== 10) return raw || "Withheld";
  return /^[6-9]/.test(d) ? `+91 ${d.slice(0, 5)} ${d.slice(5)}` : `+91 ${d.slice(0, 3)} ${d.slice(3, 6)} ${d.slice(6)}`;
}
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
function ago(epoch) {
  const s = Math.max(0, Date.now() / 1000 - epoch);
  if (s < 60) return "Now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  return new Date(epoch * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}
// JSON from the console API; a lapsed login (server restarted) goes back to the password page.
async function api(path) {
  const r = await fetch(path);
  if (r.status === 401) { location.href = "/"; throw new Error("login required"); }
  return r.json();
}

/* ------------------------------------------------------------------ clocks on the devices */

function tickClocks() {
  const now = new Date();
  const hm = now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", hour12: false });
  $$("[data-clock]").forEach((el) => (el.textContent = hm));
  $$("[data-bigclock]").forEach((el) => (el.textContent = hm));
  $$("[data-date]").forEach((el) => (el.textContent = now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })));
}
tickClocks();
setInterval(tickClocks, 15000);

/* ------------------------------------------------------------------ ringtone */

// Indian-style double ring (400 Hz, 0.4 s on, 0.2 s off, 0.4 s on, 2 s off), made with Web Audio.
const Ringtone = {
  ctx: null, timer: null,
  start() {
    if (this.timer) return;
    try { this.ctx = this.ctx || new (window.AudioContext || window.webkitAudioContext)(); } catch { return; }
    const burst = (at) => {
      const osc = this.ctx.createOscillator(), gain = this.ctx.createGain();
      osc.frequency.value = 400;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.exponentialRampToValueAtTime(0.12, at + 0.02);
      gain.gain.setValueAtTime(0.12, at + 0.38);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.4);
      osc.connect(gain).connect(this.ctx.destination);
      osc.start(at); osc.stop(at + 0.41);
    };
    const cycle = () => { const t = this.ctx.currentTime; burst(t); burst(t + 0.6); };
    cycle();
    this.timer = setInterval(cycle, 3000);
  },
  stop() { clearInterval(this.timer); this.timer = null; },
};

/* ------------------------------------------------------------------ phones */

JsSIP.debug.disable("JsSIP:*");

class Phone {
  constructor(root, account) {
    this.root = root;
    this.session = null;
    this.startedAt = 0;
    this.audio = $("[data-audio]", root);
    this.buildKeypads();

    this.ua = new JsSIP.UA({
      sockets: [new JsSIP.WebSocketInterface(WS_URL)],
      uri: `sip:${account.user}@${SIP_DOMAIN}`,
      password: account.password,
      register: true,
      register_expires: 120,
      session_timers: false,
      user_agent: "clinic-ivr-demo",
    });
    this.ua.on("registered", () => this.setReg(true));
    ["unregistered", "registrationFailed", "disconnected"].forEach((ev) => this.ua.on(ev, () => this.setReg(false)));
    this.ua.on("newRTCSession", (e) => this.attach(e.session, e.originator));
    this.ua.start();

    $$("[data-hangup]", root).forEach((b) => b.addEventListener("click", () => this.hangup()));
    $$("[data-decline]", root).forEach((b) => b.addEventListener("click", () => this.session && this.session.terminate({ status_code: 486 })));
    $$("[data-answer]", root).forEach((b) => b.addEventListener("click", () => this.answer()));
    $$("[data-mute]", root).forEach((b) => b.addEventListener("click", () => this.toggleMute()));
    setInterval(() => this.session && this.startedAt && this.render(), 500);
  }

  setReg(on) {
    this.registered = on;
    this.root.classList.toggle("registered", on);
    document.dispatchEvent(new CustomEvent("phones-changed"));
  }

  buildKeypads() {
    $$("[data-keypad]", this.root).forEach((pad) => {
      for (const [k, letters] of KEYS) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "key";
        b.innerHTML = `<b>${k}</b><small>${letters}</small>`;
        b.setAttribute("aria-label", `Key ${k}`);
        b.addEventListener("click", () => this.dtmf(k));
        pad.append(b);
      }
    });
  }

  // mediaStream: send this instead of the microphone (the scripted call sends silence)
  call(target, label, extraHeaders = [], mediaStream = null) {
    if (this.session || !this.registered) return false;
    this.target = label;
    this.ua.call(`sip:${target}@${SIP_DOMAIN}`, {
      mediaConstraints: { audio: true, video: false },
      ...(mediaStream ? { mediaStream } : {}),
      pcConfig: PC_CONFIG,
      extraHeaders,
    });
    return true;
  }

  attach(session, originator) {
    if (this.session) { session.terminate({ status_code: 486 }); return; }
    this.session = session;
    this.direction = originator === "local" ? "out" : "in";
    this.muted = false;
    // Don't wait for every STUN/TURN candidate: send the offer 1.5 s after the first one.
    let iceTimer = null;
    session.on("icecandidate", (e) => { if (!iceTimer) iceTimer = setTimeout(() => e.ready(), 1500); });
    const bindAudio = (pc) => pc.addEventListener("track", (ev) => { this.audio.srcObject = ev.streams[0]; });
    if (session.connection) bindAudio(session.connection);
    session.on("peerconnection", (e) => bindAudio(e.peerconnection));
    session.on("progress", () => this.render());
    session.on("accepted", () => { this.startedAt = Date.now(); this.render(); });
    session.on("confirmed", () => this.render());
    const end = () => {
      this.session = null; this.startedAt = 0; this.audio.srcObject = null;
      Ringtone.stop();
      this.render();
      document.dispatchEvent(new CustomEvent("phones-changed"));
    };
    session.on("ended", end);
    session.on("failed", end);
    if (this.direction === "in") {
      this.incomingFrom = session.remote_identity.uri.user;
      // The lab line names the clinic in the caller name: "Clinic 3: 98765 00001".
      const m = /^Clinic (\d)/.exec(session.remote_identity.display_name || "");
      this.incomingClinic = m ? (CLINICS.clinics[Number(m[1]) - 1]?.name || "") : "";
      Ringtone.start();
      session.on("accepted", () => Ringtone.stop());
    }
    this.render();
    document.dispatchEvent(new CustomEvent("phones-changed"));
  }

  // End this browser's call, or (patient phone) a call it is only showing: a softphone or
  // lab test caller. The server hangs that caller up in the lab Asterisk.
  hangup() {
    if (this.session) { this.session.terminate(); return; }
    if (!this.mirrorCaller) return;
    const body = new URLSearchParams({ caller: this.mirrorCaller });
    fetch("/api/hangup", { method: "POST", body }).catch(() => {});
    this.flash("Ending the call…");
  }

  answer() {
    if (!this.session || this.direction !== "in") return;
    this.session.answer({ mediaConstraints: { audio: true, video: false }, pcConfig: PC_CONFIG });
  }

  dtmf(key, note) {
    if (!(this.session && this.session.isEstablished())) return false;
    try {
      this.session.sendDTMF(key, { transportType: JsSIP.C.DTMF_TRANSPORT.RFC2833, duration: 160 });
      this.flash(note || `Pressed ${key}`);
      return true;
    } catch {
      // WebRTC can't send keys until the audio path is up, a second or two after answer.
      this.flash(`Audio still connecting. Press ${key} again.`);
      return false;
    }
  }

  toggleMute() {
    if (!this.session) return;
    this.muted = !this.muted;
    this.muted ? this.session.mute({ audio: true }) : this.session.unmute({ audio: true });
    this.render();
  }

  flash(text) {
    this.flashText = text;
    clearTimeout(this.flashTimer);
    this.flashTimer = setTimeout(() => { this.flashText = ""; this.render(); }, 2600);
    this.render();
  }

  render() {
    const s = this.session;
    const up = !!(s && s.isEstablished());
    const view = !s ? "idle" : this.direction === "in" && !up ? "incoming" : "call";
    if (this.root.dataset.view !== view) {
      this.root.dataset.view = view;
      // keep keyboard users on the phone they're using
      const target = view === "incoming" ? $("[data-answer]", this.root) : view === "call" ? $(".view-call .key", this.root) : null;
      if (target && this.root.contains(document.activeElement)) target.focus({ preventScroll: true });
    }
    const name = this.direction === "in" ? prettyNumber(this.incomingFrom) : this.target || "";
    $$("[data-name]", this.root).forEach((el) => (el.textContent = name));
    $$("[data-line]", this.root).forEach((el) => (el.textContent =
      this.incomingClinic ? `${this.incomingClinic} staff line` : "Clinic staff line"));
    const status = !s ? "" : !up ? (this.direction === "in" ? "Incoming call" : "Calling…")
      : clock((Date.now() - this.startedAt) / 1000);
    $$("[data-status]", this.root).forEach((el) => (el.textContent = status));
    $$("[data-flash]", this.root).forEach((el) => (el.textContent = this.flashText ||
      (up && this.direction === "in" ? "You're talking to the patient" : "")));
    $$(".view-call .key", this.root).forEach((b) => (b.disabled = !up));
    // mirrorPatient() disables End while it shows another caller's call; give it back.
    $$("[data-hangup]", this.root).forEach((b) => (b.disabled = !s));
    $$("[data-mute]", this.root).forEach((b) => {
      b.disabled = !up;
      b.setAttribute("aria-pressed", String(!!this.muted && up));
      b.firstElementChild.textContent = this.muted && up ? "Unmute" : "Mute";
    });
  }
}

const patient = new Phone($("#phone-patient"), ACCOUNTS.patient);
const staff = new Phone($("#phone-staff"), ACCOUNTS.staff);

/* ------------------------------------------------------------------ clinics */

let CLINICS = { clinics: [], common: null };
const keyOrder = (k) => (k === "0" ? 10.5 : k === "*" ? 10 : Number(k)); // keypad order: 1 to 9, *, 0

function holiday(iso) {
  const d = new Date(`${iso}T00:00:00`);
  const today = new Date().toDateString() === d.toDateString();
  return d.toLocaleDateString([], { day: "numeric", month: "short" }) + (today ? " (today)" : "");
}
function menuText(action) {
  if (action === "staff" || action === "queue") return "Talk to staff";
  if (action === "voicemail") return "Leave a message";
  if (action.startsWith("info:")) return { timings: "Timings", directions: "Directions" }[action.slice(5)] || action.slice(5);
  if (action.startsWith("clinic:")) {
    const c = CLINICS.clinics.find((x) => x.id === action.slice(7));
    return c ? c.name : action;
  }
  return action;
}

async function loadClinics() {
  try { CLINICS = await api("/api/clinics"); } catch { return; }
  const list = $("#quick-dial");
  list.innerHTML = "";
  const entries = CLINICS.clinics.map((c) => ({ code: c.number, name: c.name, number: c.number }));
  for (const e of entries) {
    const li = document.createElement("li");
    // the spoken name starts with "Call" and still contains the visible text (WCAG 2.5.3)
    li.innerHTML = `<button type="button"><span><span class="visually-hidden">Call </span><b>${esc(e.name)}</b><small>${esc(prettyNumber(e.number))}</small></span>
      <span class="dial">${ICON.phone}</span></button>`;
    const btn = li.firstElementChild;
    btn.addEventListener("click", () => {
      const from = digits($("#caller-number").value);
      patient.call(e.code, e.name, from.length === 10 ? [`X-Demo-Caller: ${from}`] : []);
    });
    list.append(li);
  }
  syncDialButtons();
  renderClinics();
}
function syncDialButtons() {
  $$("#quick-dial button").forEach((b) => (b.disabled = !!patient.session || !patient.registered));
}
document.addEventListener("phones-changed", syncDialButtons);

function renderClinics() {
  $("#clinics").innerHTML = CLINICS.clinics.map((c) => `
    <article class="clinic">
      <div><h3>${esc(c.name)}</h3><p class="tel">${esc(prettyNumber(c.number))}</p></div>
      <dl class="kv">
        <dt>Open</dt><dd>${esc(c.hours.join(", ").replace(/(daily|mon-sun) 00:00-24:00/, "Every day, 24 hours"))}</dd>
        ${c.holidays.length ? `<dt>Closed</dt><dd>${esc(c.holidays.map(holiday).join(", "))}</dd>` : ""}
        <dt>Languages</dt><dd>${esc(c.languages.map((l) => ({ hi: "Hindi", en: "English" })[l] || l).join(" and "))}</dd>
        <dt>Rings</dt><dd>${esc(c.ring_seconds ? `Each staff phone for ${c.ring_seconds} s` : "")}</dd>
        <dt>Staff</dt><dd>${c.staff.map((s) => esc(s.name)).join("<br>")}</dd>
      </dl>
      <div class="keys">${Object.entries(c.menu).sort(([a], [b]) => keyOrder(a) - keyOrder(b))
        .map(([k, a]) => `<kbd>${esc(k)}</kbd><span>${esc(menuText(a))}</span>`).join("")}</div>
    </article>`).join("");
}

/* ------------------------------------------------------------------ the line: capsule + track */

let lastState = null;
async function pollState() {
  let st;
  try { st = await api("/api/state"); } catch { return; }
  lastState = st;
  $$("#status li").forEach((li) => li.classList.toggle("on", li.dataset.k === "ivr" ? !!st.ivr : !!st.phones[li.dataset.k]));

  const call = st.calls[0];
  mirrorPatient(call);
  const capsule = $("#capsule");
  capsule.dataset.open = String(!!call);
  const nodes = $$("#track li");
  if (!call) {
    nodes.forEach((li) => { li.classList.remove("now", "done"); li.querySelector(".pulse")?.remove(); });
    $("[data-legs]").textContent = "Transfer to the clinic's staff line";
    $("[data-outcome]").textContent = "Put through or voicemail";
    $("[data-outcome-sub]").textContent = "Logged, alerts sent";
    $('[data-node="menu"] span').textContent = "Staff, timings, directions, message";
    return;
  }
  $('[data-cap="clinic"]').textContent = call.clinic;
  $('[data-cap="caller"]').textContent = prettyNumber(call.caller);
  $('[data-cap="language"]').textContent = call.language || (call.source === "asterisk" ? "–" : "Choosing");
  $('[data-cap="time"]').textContent = clock(call.seconds);

  const idx = TRACK.indexOf(STEP_TO_NODE[call.step] || "trunk");
  nodes.forEach((li, i) => {
    li.classList.toggle("now", i === idx);
    li.classList.toggle("done", i < idx);
  });
  // the breathing ring lives on the current step only; don't restart it on every poll
  nodes.forEach((li, i) => { if (i !== idx) li.querySelector(".pulse")?.remove(); });
  const now = nodes[idx];
  if (now && !now.querySelector(".pulse")) {
    const p = document.createElement("i"); p.className = "pulse"; p.setAttribute("aria-hidden", "true"); now.append(p);
  }
  const legs = st.staff_legs.map((l) => `${l.staff} ${l.state === "Up" ? "answered" : "ringing"}`);
  $("[data-legs]").textContent = legs.length ? legs.join(", ") : (call.step === "ringing" ? call.label : "Transfer to the clinic's staff line");
  if (call.step === "connected") {
    $("[data-outcome]").textContent = "Put through to staff";
    $("[data-outcome-sub]").textContent = call.label;
  } else if (call.step === "booked") {
    $("[data-outcome]").textContent = "Appointment booked";
    $("[data-outcome-sub]").textContent = call.slot ? call.slot.replace("T", " ") : "";
  } else if (call.step === "voicemail") {
    $("[data-outcome]").textContent = "Voicemail";
    $("[data-outcome-sub]").textContent = "Recording the message";
  } else if (call.step === "closed" || call.step === "unknown") {
    $("[data-outcome]").textContent = call.label;
    $("[data-outcome-sub]").textContent = "";
  }
  const node = $('[data-node="menu"] span');
  if (node) node.textContent = call.keys && call.keys.length ? `Keys pressed: ${call.keys.join(" ")}` : "Staff, timings, directions, message";
}

// A call this browser didn't place (the scripted test, or a desktop softphone) still shows on the
// patient's phone, so the two phones and the line always tell the same story.
function mirrorPatient(call) {
  if (patient.session) return;
  const root = patient.root;
  root.dataset.view = call ? "call" : "idle";
  patient.mirrorCaller = call ? call.caller : "";
  if (!call) return;
  $$("[data-name]", root).forEach((el) => (el.textContent = call.clinic));
  $$("[data-status]", root).forEach((el) => (el.textContent = clock(call.seconds)));
  $$("[data-flash]", root).forEach((el) => (el.textContent = call.source === "asterisk"
    ? "Caller is with the staff line now." : "A softphone or test caller is on the line."));
  $$(".view-call .key, [data-mute]", root).forEach((b) => (b.disabled = true));
  $$("[data-hangup]", root).forEach((b) => (b.disabled = !call.caller));
}

/* ------------------------------------------------------------------ audio player (one at a time) */

const player = new Audio();
let playingSrc = "";
player.addEventListener("timeupdate", () => {
  const el = $(`.player[data-src="${CSS.escape(playingSrc)}"]`);
  if (el && player.duration) el.style.setProperty("--p", String(player.currentTime / player.duration));
});
player.addEventListener("ended", () => setPlaying(""));
function setPlaying(src) {
  playingSrc = src;
  $$(".player").forEach((p) => {
    const on = p.dataset.src === src && !!src;
    p.classList.toggle("playing", on);
    const b = p.querySelector(".play");
    b.setAttribute("aria-label", `${on ? "Pause" : "Play"} ${p.dataset.label}`);
    if (!on) p.style.setProperty("--p", "0");
  });
}
document.addEventListener("click", (e) => {
  const btn = e.target.closest(".play");
  if (!btn) return;
  const p = btn.closest(".player");
  if (playingSrc === p.dataset.src && !player.paused) { player.pause(); setPlaying(""); return; }
  player.src = p.dataset.src;
  player.play().catch(() => setPlaying(""));
  setPlaying(p.dataset.src);
});
function playerHtml(src, label, context) {
  const spoken = `${label}, ${context}`;
  return `<div class="player${src === playingSrc ? " playing" : ""}" data-src="${esc(src)}" data-label="${esc(spoken)}">
    <button class="play" type="button" aria-label="Play ${esc(spoken)}">${ICON.play}</button>
    <span class="progress"><i></i></span><small>${esc(label)}</small></div>`;
}

/* ------------------------------------------------------------------ calls + alerts */

const PAGE_SIZE = 6;
let lastCallIds = null;
let allCalls = [];
let callPage = 0;
let freshIds = new Set();

async function pollCalls() {
  let calls;
  try { calls = await api("/api/calls"); } catch { return; }
  const ids = calls.map((c) => c.call_id);
  freshIds = lastCallIds ? new Set(ids.filter((id) => !lastCallIds.includes(id))) : new Set();
  if (lastCallIds && !freshIds.size && ids.join() === lastCallIds.join()) return;
  lastCallIds = ids;
  allCalls = calls;
  renderCalls();
}

function renderCalls(focusPager) {
  const el = $("#calls");
  if (!allCalls.length) { el.innerHTML = `<p class="empty">Finished calls appear here, with their recordings.</p>`; return; }
  const pages = Math.ceil(allCalls.length / PAGE_SIZE);
  callPage = Math.min(callPage, pages - 1);
  const first = callPage * PAGE_SIZE;
  const calls = allCalls.slice(first, first + PAGE_SIZE);
  const pager = pages > 1 ? `<nav class="pager" aria-label="Call pages">
      <p class="pager-count" aria-live="polite">${first + 1} to ${first + calls.length} of ${allCalls.length}</p>
      <div class="pager-btns">
        <button type="button" class="pager-btn prev" data-page="${callPage - 1}" ${callPage === 0 ? "disabled" : ""} aria-label="Newer calls"><span aria-hidden="true">‹</span> Newer</button>
        <span class="pager-pos">Page ${callPage + 1} of ${pages}</span>
        <button type="button" class="pager-btn next" data-page="${callPage + 1}" ${callPage >= pages - 1 ? "disabled" : ""} aria-label="Older calls">Older <span aria-hidden="true">›</span></button>
      </div>
    </nav>` : "";
  const fresh = freshIds;
  el.innerHTML = `<ul aria-label="Recent calls">${calls.map((c) => {
    const started = Date.parse(c.start) / 1000;
    const keys = (c.keys || []).length ? ` · keys ${c.keys.join(" ")}` : "";
    const what = PUT_THROUGH.has(c.outcome) ? `To staff ${prettyNumber(c.transfer_to)}${keys}`
      : c.outcome === "voicemail" ? `${c.voicemail_seconds} s message${keys}`
      : c.outcome === "booked" ? `${fmtSlot(c.booking_slot)} · ${c.booking_id}${keys}`
      : `${esc(STAGE_TEXT[c.outcome] || c.outcome)}${keys}`;
    const kind = c.outcome === "voicemail" ? "voicemail" : PUT_THROUGH.has(c.outcome) || c.outcome === "booked" ? "answered" : "missed";
    const icon = kind === "voicemail" ? ICON.voicemail : kind === "answered" ? ICON.phone : ICON.missed;
    return `<li class="call-row o-${kind} ${fresh.has(c.call_id) ? "fresh" : ""}">
      <span class="badge-dot">${icon}</span>
      <div class="who"><b>${esc(c.clinic_name)}</b><span>${esc(prettyNumber(c.caller))} · ${esc(ago(started))}</span></div>
      <div class="what"><b>${esc(OUTCOME[c.outcome] || c.outcome)}</b><span>${esc(what)}</span></div>
      <span class="dur">${c.duration_s != null ? clock(c.duration_s) : ""}</span>
      ${c.recording_url ? playerHtml(c.recording_url, "Voicemail", `${c.clinic_name}, ${ago(started)}`) : `<span class="none">No audio</span>`}
    </li>`;
  }).join("")}</ul>${pager}`;
  // keep focus on the button just pressed; if it became disabled (first or last page), the other one
  if (focusPager) ($(`#calls .pager-btn.${focusPager}:not(:disabled)`) || $("#calls .pager-btn:not(:disabled)"))?.focus();
}

$("#calls").addEventListener("click", (e) => {
  const b = e.target.closest(".pager-btn");
  if (!b || b.disabled) return;
  callPage = Number(b.dataset.page);
  freshIds = new Set();
  renderCalls(b.classList.contains("next") ? "next" : "prev");
});

// The server returns the newest 40 alerts, so the count stops changing once there are 40:
// track which alerts have been seen, not how many.
let seenAlerts = null, alertSig = null;
const alertKey = (a) => `${a.event}|${(a.call && a.call.call_id) || ""}|${(a.call && a.call.end) || ""}`;
async function pollAlerts() {
  let alerts;
  try { alerts = await api("/api/alerts"); } catch { return; }
  const keys = alerts.map(alertKey), sig = keys.join("\n");
  if (sig === alertSig) return;
  const added = seenAlerts ? keys.filter((k) => !seenAlerts.has(k)).length : 0;
  seenAlerts = new Set(keys); alertSig = sig;
  if ($("#tab-alerts").getAttribute("aria-selected") !== "true" && added > 0) {
    $("#alert-count").textContent = String((+$("#alert-count").textContent || 0) + added);
    moveThumb();
  }
  const el = $("#alerts");
  if (!alerts.length) { el.innerHTML = `<p class="empty">Missed calls and voicemails raise an alert to the clinic. They appear here as they arrive.</p>`; return; }
  el.innerHTML = alerts.map((a) => {
    const c = a.call;
    const vm = a.event === "voicemail";
    return `<article class="n">
      <span class="n-icon" aria-hidden="true"></span>
      <b>${vm ? "Voicemail" : "Missed call"} · ${esc(c.clinic_name)}</b>
      <time>${esc(ago(a.received))}</time>
      <p>${vm ? `${esc(prettyNumber(c.caller))} left a message.` : `${esc(prettyNumber(c.caller))}: ${esc(STAGE_TEXT[c.outcome] || c.outcome)}.`}
        Call them back.</p>
      ${vm && c.recording_url ? playerHtml(c.recording_url, "Voicemail", `${c.clinic_name}, ${ago(a.received)}`) : ""}
    </article>`;
  }).join("");
}

/* ------------------------------------------------------------------ segmented control */

const tabs = $$("#tabs [role=tab]");
function moveThumb() {
  const sel = tabs.find((t) => t.getAttribute("aria-selected") === "true");
  const seg = $("#tabs");
  seg.style.setProperty("--x", `${sel.offsetLeft}px`);
  seg.style.setProperty("--w", `${sel.offsetWidth}px`);
}
function selectTab(tab, focus) {
  tabs.forEach((t) => {
    const on = t === tab;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
    $(`#${t.getAttribute("aria-controls")}`).hidden = !on;
  });
  if (tab.dataset.tab === "alerts") $("#alert-count").textContent = "";
  if (focus) tab.focus();
  moveThumb();
}
tabs.forEach((t, i) => {
  t.addEventListener("click", () => selectTab(t, false));
  t.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (step) { e.preventDefault(); selectTab(tabs[(i + step + tabs.length) % tabs.length], true); }
    if (e.key === "Home") { e.preventDefault(); selectTab(tabs[0], true); }
    if (e.key === "End") { e.preventDefault(); selectTab(tabs[tabs.length - 1], true); }
  });
});
addEventListener("resize", moveThumb, { passive: true });
document.fonts.ready.then(moveThumb);
moveThumb();

/* ------------------------------------------------------------------ misc */

/* Scripted test call, placed from the patient's phone in this browser so you hear every
   prompt. It sends silence instead of your microphone (no permission needed) and presses its
   own keys when the line shows the IVR is waiting for them: 1 for English, then 0 for staff. */
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitForStep(step, ms) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (!patient.session) return false;                  // hung up
    if (lastState?.calls[0]?.step === step) return true;
    await wait(250);
  }
  return false;
}
async function pressWhenReady(key, note) {
  for (let i = 0; i < 8 && patient.session; i++) {         // the audio path takes a moment
    if (patient.dtmf(key, note)) return true;
    await wait(600);
  }
  return false;
}
// Silence that actually flows: an empty audio graph sends no packets at all, and keypresses
// travel inside the audio packets. So a tone at zero volume keeps the stream (and the keys) moving.
async function silentStream() {
  const ctx = new AudioContext();
  const osc = ctx.createOscillator();
  const mute = ctx.createGain();
  mute.gain.value = 0;
  const dst = ctx.createMediaStreamDestination();
  osc.connect(mute).connect(dst);
  osc.start();
  // Chrome only starts audio after a real click; resume() would wait forever otherwise.
  if (ctx.state !== "running") {
    await Promise.race([ctx.resume().catch(() => {}), wait(2000)]);
    if (ctx.state !== "running") { ctx.close().catch(() => {}); return null; }
  }
  return dst.stream;
}

async function scriptedCall() {
  const silence = await silentStream();
  if (!silence) return false;
  const first = CLINICS.clinics[0];
  if (!first || !patient.call(first.number, first.name, ["X-Demo-Caller: 9876500001"], silence)) return false;
  if (await waitForStep("language", 20000)) {
    await wait(1800);                                       // let the language question start
    await pressWhenReady("1", "Test caller pressed 1 for English");
  }
  if (await waitForStep("menu", 45000)) {
    await wait(2500);                                       // hear the menu begin
    await pressWhenReady("0", "Test caller pressed 0 to talk to staff");
  }
  return true;
}

// The button stays in its "on a call" state until the call it started ends.
const testBtn = $("#selftest");
const setTestBtn = (busy, label) => { testBtn.disabled = busy; $(".pill-label", testBtn).textContent = label; };
testBtn.addEventListener("click", async () => {
  if (patient.registered && !patient.session) {
    setTestBtn(true, "Test call in progress");
    if (!(await scriptedCall())) {
      // the browser couldn't start its own call: let the lab place it (shown on the patient phone)
      try { await fetch("/api/selftest", { method: "POST" }); } catch {}
    }
    const done = () => { if (!patient.session) { setTestBtn(false, "Play a test call"); document.removeEventListener("phones-changed", done); } };
    document.addEventListener("phones-changed", done);
    done();
  } else {
    // patient phone busy or not connected: the lab places the call instead (no audio in the browser)
    setTestBtn(true, "Test call placed");
    try { await fetch("/api/selftest", { method: "POST" }); } catch {}
    setTimeout(() => setTestBtn(false, "Play a test call"), 9000);
  }
});
reduced.addEventListener?.("change", moveThumb);

loadClinics();
// One state request at a time: on a slow machine overlapping requests queued up behind each
// other and the live view fell further and further behind the call.
(async function loopState() {
  const started = Date.now();
  try { await pollState(); } catch (e) { console.error(e); }
  setTimeout(loopState, Math.max(600, 1000 - (Date.now() - started)));
})();
pollCalls(); pollAlerts();
setInterval(pollCalls, 2500);
setInterval(pollAlerts, 2500);
