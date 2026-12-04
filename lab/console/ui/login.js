/* Login: answering the call opens the demo. Without this script the form still posts normally. */
"use strict";
(() => {
  const body = document.body;
  const form = document.querySelector("form.login");
  const input = document.getElementById("pw");
  const field = document.querySelector(".field");
  const err = document.getElementById("err");
  const submit = form.querySelector(".answer");
  const label = submit.querySelector(".answer-label");
  const reveal = form.querySelector(".reveal");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // the phone's clock shows the real time
  const clock = document.querySelector("[data-clock]");
  const setClock = () => { clock.textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit", hour12: false }); };
  setClock();
  setInterval(setClock, 15000);

  const shake = () => {
    if (reduced) return;
    field.classList.remove("shake");
    void field.offsetWidth;                       // restart the animation on repeated misses
    field.classList.add("shake");
  };
  field.addEventListener("animationend", () => field.classList.remove("shake"));

  // a server-rendered error (no-JS post, or rate limit) shakes once on arrival
  if (form.dataset.error === "1") { shake(); input.select(); }

  reveal.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    reveal.setAttribute("aria-pressed", String(show));
    reveal.textContent = show ? "Hide" : "Show";
    input.focus();
  });

  // tapping the phone's green button is a natural first move: send them to the field
  document.querySelector("[data-accept]")?.addEventListener("click", () => {
    input.focus();
    if (!input.value) { err.textContent = "Enter the password first, then answer."; shake(); }
  });

  input.addEventListener("input", () => { if (form.dataset.error) { form.dataset.error = ""; err.textContent = ""; } });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!input.value) { err.textContent = "Enter the password you were sent."; form.dataset.error = "1"; shake(); input.focus(); return; }
    body.dataset.state = "checking";
    submit.disabled = true;
    label.textContent = "Answering";
    let res;
    try {
      res = await fetch("/login", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
        body: new URLSearchParams({ password: input.value }),
        credentials: "same-origin",
      });
    } catch {
      res = null;
    }
    if (res && res.ok) {
      // answered: the phone connects, the timer starts, then hand off into the console
      body.dataset.state = "answered";
      label.textContent = "Connected";
      const timer = document.querySelector("[data-timer]");
      setTimeout(() => { if (timer) timer.textContent = "0:01"; }, 700);
      setTimeout(() => { body.dataset.state = "leaving"; }, reduced ? 0 : 1100);
      setTimeout(() => location.replace("/"), reduced ? 0 : 1450);
      return;
    }
    let message = "Can't reach the demo right now. The lab may have stopped.";
    if (res) { try { message = (await res.json()).error || message; } catch { /* keep default */ } }
    body.dataset.state = "ringing";
    submit.disabled = false;
    label.textContent = "Answer and open the demo";
    err.textContent = message;
    form.dataset.error = "1";
    shake();
    input.select();
  });
})();
