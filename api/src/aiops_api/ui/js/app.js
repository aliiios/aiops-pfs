// Démarrage : connexion, navigation entre les trois vues, sondage de l'API, cycle de la minute.
import { $, h, s, api, session, HttpError, errorText, store, fmt, ms, serverNow, hideTip } from "./core.js";
import { createArchView } from "./arch.js";
import { createMeasuresView } from "./metrics.js";
import { createScenariosView } from "./scenarios.js";

const TOKEN_KEY = "aiops.readToken";
const TOPO_EVERY = 5000, LIVE_EVERY = 10000, PAGE_EVERY = 60000;
const VIEWS = {
  architecture: { title: "Architecture en direct", sub: "Chaque minute, du serveur observé jusqu'à la notification." },
  mesures: { title: "Mesures", sub: "Ce que les capteurs ont relevé, minute par minute, avec les décisions du système." },
  scenarios: { title: "Scénarios", sub: "Chaque panne observée et le temps de réaction de la chaîne." },
};

const state = { view: "architecture", topo: null, live: null, error: null, lastOk: 0, timers: [], views: {} };

// ---------------------------------------------------------------- connexion
function showLogin(message) {
  for (const t of state.timers) clearInterval(t);
  state.timers = [];
  session.token = null;
  store("session", TOKEN_KEY, null);
  $("app").hidden = true;
  $("login").hidden = false;
  $("login-error").textContent = message || "";
  $("token").value = "";
  $("token").focus();
}
async function enter(token) {
  session.token = token;
  let live = null, topo = null;
  try {
    [live, topo] = await Promise.all([api("/live"), api("/topology")]);
  } catch (err) {
    if (err instanceof HttpError && (err.status === 401 || err.status === 403)) throw err;
    state.error = errorText(err);
  }
  store("session", TOKEN_KEY, token);
  $("login").hidden = true;
  $("app").hidden = false;
  if (!state.views.architecture) {
    state.views.architecture = createArchView($("view-architecture"), { cycleHit: () => drawCycle() });
    state.views.mesures = createMeasuresView($("view-mesures"));
    state.views.scenarios = createScenariosView($("view-scenarios"), {
      replay: (ep, target) => { select("architecture"); state.views.architecture.replay(ep, target); },
      targets: () => (state.live ? state.live.targets : []),
    });
  }
  if (live) state.live = live;
  if (topo) accept(topo);
  const fromHash = location.hash.replace("#", "");
  select(VIEWS[fromHash] ? fromHash : "architecture");
  state.timers.push(setInterval(pollTopo, TOPO_EVERY), setInterval(pollLive, LIVE_EVERY), setInterval(tick, 1000),
    setInterval(refreshPages, PAGE_EVERY));
}
function refreshPages() {
  if (document.hidden) return;
  state.views.mesures.refresh();
  state.views.scenarios.refresh();
}
function accept(topo) {
  state.topo = topo;
  state.lastOk = Date.now();
  state.error = null;
  if (state.live) state.views.architecture.update(topo, state.live);
  drawStatus();
}
async function pollTopo() {
  if (document.hidden) return;
  try { accept(await api("/topology")); } catch (err) { handle(err); }
}
async function pollLive() {
  if (document.hidden) return;
  try {
    state.live = await api("/live");
    if (state.topo) state.views.architecture.update(state.topo, state.live);
    state.views.mesures.setTargets(state.live.targets);
  } catch (err) { handle(err); }
}
function handle(err) {
  if (err instanceof HttpError && (err.status === 401 || err.status === 403)) { showLogin("Jeton refusé ou changé : reconnectez-vous."); return; }
  state.error = errorText(err);
  drawStatus();
}

// ---------------------------------------------------------------- navigation
function select(view) {
  state.view = view;
  hideTip();
  for (const b of document.querySelectorAll(".rail-item[data-view]")) {
    if (b.dataset.view === view) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  for (const v of Object.keys(VIEWS)) $(`view-${v}`).hidden = v !== view;
  $("view-title").textContent = VIEWS[view].title;
  $("view-sub").textContent = VIEWS[view].sub;
  history.replaceState(null, "", `#${view}`);
  if (view === "architecture") state.views.architecture.onShow();
  if (view === "mesures") state.views.mesures.show(state.live ? state.live.targets : []);
  if (view === "scenarios") state.views.scenarios.show();
}

// ---------------------------------------------------------------- en-tête : état et cycle de la minute
function drawStatus() {
  const box = $("top-status");
  const pill = h("span", { class: "state-pill" }, h("i"));
  if (state.error) {
    pill.classList.add("warn");
    pill.append(`Données figées : ${state.error}`);
  } else if (state.live && state.live.targets.some((t) => t.incident)) {
    pill.classList.add("crit");
    const n = state.live.targets.filter((t) => t.incident).length;
    pill.append(`${n} incident${n > 1 ? "s" : ""} en cours`);
  } else if (state.topo) {
    pill.classList.add("ok");
    pill.append("En direct");
  } else {
    pill.append("Connexion…");
  }
  box.replaceChildren(pill, h("span", { class: "clock", id: "clock", text: `${fmt.timeS(serverNow())} UTC` }));
}
function tick() {
  const c = $("clock");
  if (c) c.textContent = `${fmt.timeS(serverNow())} UTC`;
  drawCycle();
}
const CYCLE = [
  { sec: 0, label: "fenêtre fermée", kind: "metric", key: null },
  { sec: 18, label: "ETL", kind: "data", key: "last_feature" },
  { sec: 30, label: "modèle", kind: "ml", key: "last_result" },
  { sec: 40, label: "worker", kind: "alert", key: "worker_cursor" },
];
function drawCycle() {
  const host = $("cycle");
  if (!host || host.offsetParent === null) return;
  const W = host.clientWidth || 500, pad = 14, x = (sec) => pad + (sec / 60) * (W - 2 * pad);
  const now = serverNow(), minute = Math.floor(now / 60000) * 60000, sec = (now - minute) / 1000;
  const db = state.topo ? state.topo.database : null;
  const svg = s("svg", { viewBox: `0 0 ${W} 44`, role: "img", "aria-label": "Étapes de la minute en cours" });
  svg.append(s("line", { class: "cy-track", x1: pad, x2: W - pad, y1: 16, y2: 16 }));
  svg.append(s("line", { class: "cy-done", x1: pad, x2: x(sec), y1: 16, y2: 16 }));
  for (const m of CYCLE) {
    const done = m.key === null || (db && db[m.key] && ms(db[m.key]) >= minute);
    const due = sec >= m.sec + 25;
    const cls = `cy-mark m-${m.kind}${done ? " hit" : due ? " late" : ""}`;
    svg.append(s("g", { class: cls }, s("circle", { cx: x(m.sec), cy: 16, r: 6 })));
    svg.append(s("text", { class: `cy-label${done ? " hit" : ""}`, x: x(m.sec), y: 38, "text-anchor": m.sec === 0 ? "start" : "middle" },
      m.sec === 0 ? `${fmt.time(minute)} ${m.label}` : `+${m.sec} s ${m.label}`));
  }
  svg.append(s("path", { class: "cy-head", d: `M${x(sec) - 5},4 L${x(sec) + 5},4 L${x(sec)},11 Z` }));
  host.replaceChildren(svg);
}

// ---------------------------------------------------------------- démarrage
function start() {
  $("login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const token = $("token").value.trim();
    if (!token) { $("login-error").textContent = "Saisissez le jeton."; return; }
    $("login-btn").disabled = true;
    $("login-error").textContent = "";
    try { await enter(token); } catch (err) { session.token = null; $("login-error").textContent = errorText(err); }
    finally { $("login-btn").disabled = false; $("token").value = ""; }
  });
  $("logout-btn").addEventListener("click", () => showLogin("Déconnecté."));
  for (const b of document.querySelectorAll(".rail-item[data-view]")) b.addEventListener("click", () => select(b.dataset.view));
  document.addEventListener("visibilitychange", () => { if (!document.hidden && session.token) { pollTopo(); pollLive(); } });
  let rt = 0;
  addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { if (state.view === "mesures") state.views.mesures.redraw(); if (state.view === "scenarios") state.views.scenarios.redraw(); }, 150); });
  const saved = store("session", TOKEN_KEY);
  if (saved) enter(saved).catch((err) => showLogin(errorText(err))); else showLogin("");
}
start();
