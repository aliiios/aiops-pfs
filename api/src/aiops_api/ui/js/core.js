// Outils partages : DOM, SVG, formats, API, infobulle, catalogue des mesures, petits graphiques.
// Regle : les donnees sont toujours inserees comme texte (textContent), jamais comme HTML.

export const SVGNS = "http://www.w3.org/2000/svg";

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  setProps(el, props);
  append(el, kids);
  return el;
}
export function s(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  append(el, kids);
  return el;
}
function setProps(el, props) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
}
function append(el, kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
}
export const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------- formats (fr-FR, UTC comme le pipeline)
const nf = (d) => new Intl.NumberFormat("fr-FR", { maximumFractionDigits: d });
const NF0 = nf(0), NF1 = nf(1), NF2 = nf(2);
export const TZ = "UTC";
const TF = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: TZ });
const TFS = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: TZ });
const DTF = new Intl.DateTimeFormat("fr-FR", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: TZ });
const DF = new Intl.DateTimeFormat("fr-FR", { weekday: "short", day: "numeric", timeZone: TZ });
export const fmt = {
  time: (t) => TF.format(t),
  timeS: (t) => TFS.format(t),
  dateTime: (t) => DTF.format(t),
  day: (t) => DF.format(t),
  num(v, digits) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    const a = Math.abs(v);
    if (digits !== undefined) return nf(digits).format(v);
    return a !== 0 && a < 1 ? NF2.format(v) : a < 100 ? NF1.format(v) : NF0.format(v);
  },
  bytes(v) {
    if (v === null || v === undefined) return "—";
    const u = ["o/s", "Ko/s", "Mo/s", "Go/s"];
    let i = 0;
    while (Math.abs(v) >= 1000 && i < u.length - 1) { v /= 1000; i++; }
    return `${fmt.num(v)} ${u[i]}`;
  },
  dur(sec) {
    if (sec === null || sec === undefined) return "—";
    sec = Math.round(sec);
    if (sec < 60) return `${sec} s`;
    if (sec < 3600) { const m = Math.floor(sec / 60), r = sec % 60; return r ? `${m} min ${String(r).padStart(2, "0")}` : `${m} min`; }
    if (sec < 86400) return `${Math.floor(sec / 3600)} h ${String(Math.floor((sec % 3600) / 60)).padStart(2, "0")}`;
    return `${Math.floor(sec / 86400)} j ${Math.floor((sec % 86400) / 3600)} h`;
  },
  ago(sec) {
    if (sec === null || sec === undefined) return "jamais";
    return `il y a ${fmt.dur(Math.max(0, sec))}`;
  },
};
export const ms = (iso) => (iso ? Date.parse(iso) : null);

// ---------------------------------------------------------------- catalogue des mesures (noms lisibles)
export const METRICS = {
  cpu_pct: { name: "Utilisation CPU", unit: "%", what: { host: "part de tous les cœurs de la machine", container: "part de la limite du conteneur (1 CPU)" } },
  ram_pct: { name: "Mémoire utilisée", unit: "%", what: { host: "part de la RAM de la machine", container: "part de la limite du conteneur (256 Mo)" } },
  disk_pct: { name: "Disque occupé", unit: "%", what: { host: "volume /srv/aiops" } },
  net: { name: "Trafic réseau", unit: "o/s", what: { host: "entrant et sortant, carte principale" } },
  net_err: { name: "Erreurs réseau", unit: "/s", what: { host: "paquets en erreur ou rejetés" } },
  latency_ms: { name: "Temps de réponse HTTP", unit: "ms", what: { container: "sonde /health toutes les 15 s" } },
  err_pct: { name: "Réponses HTTP en erreur", unit: "%", what: { container: "codes 5xx sur toutes les réponses" } },
  availability: { name: "Disponibilité du service", unit: "", what: { container: "la sonde réussit-elle ?" } },
  multivariate: { name: "Comportement global", unit: "", what: {} },
};
export const metricName = (m) => (METRICS[m] ? METRICS[m].name : m);
export function metricValue(metric, v) {
  if (v === null || v === undefined) return "—";
  if (metric === "availability") return v >= 1 ? "disponible" : v <= 0 ? "indisponible" : `${fmt.num(v * 100)} %`;
  if (metric === "net_rx_bps" || metric === "net_tx_bps") return fmt.bytes(v);
  const u = (METRICS[metric] || {}).unit;
  return u ? `${fmt.num(v)} ${u}` : fmt.num(v);
}
export const METHOD = { isolation_forest: "Isolation Forest", mad: "MAD", static: "seuil statique", linear: "régression linéaire", persistence: "persistance" };
export function incidentLabel(type) {
  if (!type) return "Incident";
  if (type === "availability") return "Service indisponible";
  const [kind, metric] = type.split(":");
  if (metric === "multivariate") return kind === "forecast" ? "Prévision globale" : "Anomalie de comportement global";
  return `${kind === "forecast" ? "Prévision" : "Anomalie"} · ${metricName(metric)}`;
}
export function targetLabel(t) {
  if (!t) return "";
  if (t.kind === "host") return t.hostname;
  const i = t.target_id.indexOf(".");
  return i > 0 ? t.target_id.slice(i + 1) : t.target_id;
}
export const targetWhere = (t) => (t.kind === "host" ? "serveur entier" : `conteneur sur ${t.hostname}`);

// ---------------------------------------------------------------- API
export class HttpError extends Error { constructor(status) { super(`HTTP ${status}`); this.status = status; } }
export const session = { token: null, serverOffset: 0 };
export async function api(path) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 15000);
  try {
    const r = await fetch(`/api/v1${path}`, {
      headers: { Authorization: `Bearer ${session.token}`, Accept: "application/json" },
      cache: "no-store", credentials: "omit", signal: ctl.signal,
    });
    if (!r.ok) throw new HttpError(r.status);
    const date = Date.parse(r.headers.get("date") || "");
    if (!Number.isNaN(date)) session.serverOffset = date - Date.now();
    return await r.json();
  } finally {
    clearTimeout(timer);
  }
}
export const serverNow = () => Date.now() + session.serverOffset;
export function errorText(err) {
  if (err instanceof HttpError) {
    if (err.status === 503) return "La base de données ne répond pas.";
    if (err.status === 401 || err.status === 403) return "Jeton refusé.";
    return `L'API a répondu ${err.status}.`;
  }
  return "L'API est injoignable (réseau ou tunnel SSH coupé).";
}

// ---------------------------------------------------------------- infobulle
export function showTip(evt, nodes) {
  const tip = $("tooltip");
  tip.replaceChildren(...nodes);
  tip.hidden = false;
  const r = tip.getBoundingClientRect(), pad = 14;
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + r.width > innerWidth - 8) x = evt.clientX - r.width - pad;
  if (y + r.height > innerHeight - 8) y = evt.clientY - r.height - pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
export const hideTip = () => { $("tooltip").hidden = true; };
export const ttRow = (label, value) => h("div", { class: "tt-r" }, h("span", { text: label }), h("b", { text: value }));

// ---------------------------------------------------------------- graphiques
export function niceMax(v, floor) {
  const x = Math.max(v || 0, floor);
  const p = Math.pow(10, Math.floor(Math.log10(x)));
  for (const m of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * p >= x * 1.08) return m * p;
  return 10 * p;
}
export function timeTicks(x0, x1) {
  const span = (x1 - x0) / 3600000;
  const stepH = span <= 1.1 ? 1 / 6 : span <= 6.5 ? 1 : span <= 25 ? 3 : span <= 75 ? 12 : 24;
  const step = stepH * 3600000;
  const out = [];
  for (let t = Math.ceil(x0 / step) * step; t <= x1; t += step) out.push(t);
  const f = stepH >= 24 ? fmt.day : span > 25 ? (t) => (new Date(t).getUTCHours() === 0 ? fmt.day(t) : fmt.time(t)) : fmt.time;
  return out.map((t) => [t, f(t)]);
}
function runs(times, values, stepMs) {
  const out = [];
  let cur = [];
  for (let i = 0; i < times.length; i++) {
    const v = values[i];
    if (v === null || v === undefined || (i > 0 && times[i] - times[i - 1] > stepMs * 1.5)) { if (cur.length) out.push(cur); cur = []; }
    if (v !== null && v !== undefined) cur.push([times[i], v, i]);
  }
  if (cur.length) out.push(cur);
  return out;
}

/**
 * Courbes sur un seul axe. opts : height, x0, x1, times, stepMs, yMax, fmtY, series[{cls, values, low?, thin?}],
 * bands[{t0,t1}], incidents[{t0,t1}], tooltip(i), onHover(t|null), compact.
 * Retourne { setCursor(t) } pour synchroniser plusieurs graphiques.
 */
export function lineChart(host, o) {
  const W = Math.max(240, host.clientWidth || 600), H = o.height;
  const m = o.compact ? { l: 0, r: 0, t: 4, b: 2 } : { l: 52, r: 14, t: 10, b: 24 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const X = (t) => m.l + ((t - o.x0) / (o.x1 - o.x0)) * iw;
  const Y = (v) => m.t + ih - (Math.min(Math.max(v, 0), o.yMax) / o.yMax) * ih;
  const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": o.label || "graphique" });
  if (!o.compact) {
    for (const f of [0, 0.5, 1]) {
      const y = Math.round(Y(o.yMax * f)) + 0.5;
      svg.append(s("line", { class: f === 0 ? "base" : "grid", x1: m.l, x2: W - m.r, y1: y, y2: y }));
      svg.append(s("text", { class: "tick", x: m.l - 8, y: y + 4, "text-anchor": "end" }, o.fmtY(o.yMax * f)));
    }
    for (const [t, lab] of timeTicks(o.x0, o.x1)) svg.append(s("text", { class: "tick", x: X(t), y: H - 6, "text-anchor": "middle" }, lab));
  }
  for (const b of o.incidents || []) {
    const a = Math.max(m.l, X(b.t0)), z = Math.min(W - m.r, X(b.t1));
    if (z > a) {
      svg.append(s("rect", { class: "inc", x: a, y: m.t, width: Math.max(2, z - a), height: ih }));
      svg.append(s("line", { class: "inc-edge", x1: a, x2: a, y1: m.t, y2: m.t + ih }));
    }
  }
  for (const b of o.bands || []) {
    const a = Math.max(m.l, X(b.t0)), z = Math.min(W - m.r, X(b.t1));
    if (z > a) {
      svg.append(s("rect", { class: "band-tint", x: a, y: m.t, width: Math.max(3, z - a), height: ih }));
      svg.append(s("rect", { class: "band", x: a, y: m.t + ih - 6, width: Math.max(3, z - a), height: 6 }));
    }
  }
  let any = false;
  for (const se of o.series) {
    for (const run of runs(o.times, se.values, o.stepMs)) {
      any = true;
      if (se.low) {
        const top = run.map(([t, v]) => `${X(t).toFixed(1)},${Y(v).toFixed(1)}`);
        const bot = [...run].reverse().map(([t, , i]) => `${X(t).toFixed(1)},${Y(se.low[i] ?? 0).toFixed(1)}`);
        svg.append(s("polygon", { class: `area ${se.cls}`, points: top.concat(bot).join(" ") }));
        continue;
      }
      if (run.length === 1) { svg.append(s("circle", { class: se.cls, cx: X(run[0][0]), cy: Y(run[0][1]), r: 2.2 })); continue; }
      svg.append(s("path", { class: `line ${se.cls}${se.thin ? " thin" : ""}`, d: run.map(([t, v], k) => `${k ? "L" : "M"}${X(t).toFixed(1)},${Y(v).toFixed(1)}`).join("") }));
    }
  }
  if (!any) svg.append(s("text", { class: "empty", x: m.l + iw / 2, y: m.t + ih / 2, "text-anchor": "middle" }, o.empty || "Aucune mesure sur la période"));
  const cross = s("line", { class: "cross", y1: m.t, y2: m.t + ih, visibility: "hidden" });
  svg.append(cross);
  const hov = o.series.filter((se) => !se.low && !se.thin);
  const dots = hov.map((se) => { const c = s("circle", { class: `dot ${se.cls}`, r: 4, visibility: "hidden" }); svg.append(c); return c; });
  const nearest = (t) => {
    let best = -1, bd = Infinity;
    for (let i = 0; i < o.times.length; i++) { const d = Math.abs(o.times[i] - t); if (d < bd) { bd = d; best = i; } }
    return bd <= Math.max(o.stepMs, 60000) * 1.5 ? best : -1;
  };
  const place = (t) => {
    const i = t === null ? -1 : nearest(t);
    if (i < 0) { cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); return -1; }
    const x = X(o.times[i]);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    hov.forEach((se, k) => {
      const v = se.values[i];
      if (v === null || v === undefined) { dots[k].setAttribute("visibility", "hidden"); return; }
      dots[k].setAttribute("cx", x); dots[k].setAttribute("cy", Y(v)); dots[k].setAttribute("visibility", "visible");
    });
    return i;
  };
  const hit = s("rect", { x: m.l, y: 0, width: iw, height: H, fill: "transparent" });
  svg.append(hit);
  hit.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const t = o.x0 + ((ev.clientX - r.left - m.l) / iw) * (o.x1 - o.x0);
    const i = place(t);
    if (o.onHover) o.onHover(i < 0 ? null : o.times[i]);
    if (i < 0) { hideTip(); return; }
    if (o.tooltip) showTip(ev, o.tooltip(i));
  });
  hit.addEventListener("mouseleave", () => { place(null); hideTip(); if (o.onHover) o.onHover(null); });
  host.replaceChildren(svg);
  return { setCursor: (t) => place(t) };
}

/** Bande d'etat (disponibilite, decisions ML...) alignee sur le meme axe du temps. */
export function stateStrip(host, o) {
  const W = Math.max(240, host.clientWidth || 600), H = o.height || 26;
  const m = { l: 52, r: 14 };
  const iw = W - m.l - m.r;
  const X = (t) => m.l + ((Math.min(Math.max(t, o.x0), o.x1) - o.x0) / (o.x1 - o.x0)) * iw;
  const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}` });
  svg.append(s("rect", { x: m.l, y: 3, width: iw, height: H - 6, rx: 3, class: "c-unknown", opacity: 0.25 }));
  const segs = [];
  for (const g of o.segs) {
    const a = X(g.t0), z = X(g.t1);
    if (z <= a) continue;
    svg.append(s("rect", { x: a, y: 3, width: Math.max(2, z - a), height: H - 6, class: g.cls }));
    segs.push({ a, z, g });
  }
  svg.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect(), px = ev.clientX - r.left;
    const f = segs.find((x) => px >= x.a - 1 && px <= x.z + 1);
    if (f) showTip(ev, f.g.tip()); else hideTip();
  });
  svg.addEventListener("mouseleave", hideTip);
  host.replaceChildren(svg);
}

// ---------------------------------------------------------------- stockage tolerant
export function store(kind, key, value) {
  try {
    const st = kind === "session" ? sessionStorage : localStorage;
    if (value === undefined) return st.getItem(key);
    if (value === null) st.removeItem(key); else st.setItem(key, value);
  } catch (_e) { /* stockage indisponible */ }
  return null;
}
export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
