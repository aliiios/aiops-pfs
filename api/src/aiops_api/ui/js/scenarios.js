// Vue « Scénarios » : chaque panne observée dans les mesures, et la réaction de la chaîne
// (détection du modèle, incident, notification, résolution), avec les délais mesurés.
import { h, s, api, fmt, ms, METRICS, METHOD, metricValue, incidentLabel, targetLabel, targetWhere, lineChart, niceMax, showTip, hideTip, ttRow, errorText } from "./core.js";

const KIND = {
  cpu_pct: "CPU saturé", ram_pct: "Mémoire saturée", disk_pct: "Disque qui se remplit", latency_ms: "Réponses ralenties",
  err_pct: "Erreurs HTTP", availability: "Service arrêté", incident_only: "Incident sans écart de mesure",
};
const UNIT_FIELD = { cpu_pct: ["cpu_avg", "%"], ram_pct: ["ram_avg", "%"], disk_pct: ["disk_max", "%"], latency_ms: ["latency_avg", "ms"], err_pct: ["err_avg", "%"], availability: ["availability_min", ""] };

export function createScenariosView(root, ctx) {
  const st = { data: null, error: null, sel: null, zoom: null, zoomKey: null };

  async function load() {
    try { st.data = await api("/episodes?days=7"); st.error = null; } catch (err) { st.error = errorText(err); }
    if (st.data && !selected()) st.sel = st.data.episodes.length ? st.data.episodes[0].episode_id : null;
    draw();
    loadZoom();
  }
  async function loadZoom() {
    const ep = selected();
    if (!ep || ep.kind === "incident_only") { st.zoom = null; return; }
    const key = ep.episode_id;
    // une panne encore en cours s'allonge : sa courbe est relue à chaque actualisation
    const ongoing = ep.incident ? !ep.incident.resolved_at : Date.now() - ms(ep.end) < 5 * 60000;
    if (st.zoomKey === key && st.zoom && !ongoing) return;
    st.zoomKey = key;
    const span = (ms(ep.end) - ms(ep.start)) / 3600000;
    const hours = Math.min(24, Math.max(1, Math.ceil(span + 0.75)));
    const mid = (ms(ep.start) + ms(ep.end)) / 2;   // la panne au centre de la fenêtre
    const until = new Date(Math.min(Date.now(), mid + (hours * 3600000) / 2)).toISOString();
    try {
      const z = await api(`/history?target_id=${encodeURIComponent(ep.target_id)}&hours=${hours}&until=${encodeURIComponent(until)}`);
      if (st.zoomKey !== key) return;
      st.zoom = z;
      drawZoom();
    } catch (_e) { st.zoom = null; }
  }
  const selected = () => (st.data ? st.data.episodes.find((e) => e.episode_id === st.sel) : null);
  const targetOf = (id) => ctx.targets().find((t) => t.target_id === id) || { target_id: id, hostname: id, kind: id.endsWith(".host") ? "host" : "container" };

  function draw() {
    hideTip();
    const nodes = [];
    if (st.error) nodes.push(h("div", { class: "alert-box", role: "alert" }, h("b", { text: "Scénarios indisponibles. " }), st.error));
    if (!st.data) { nodes.push(h("div", { class: "empty-state", text: st.error ? "" : "Analyse des 7 derniers jours…" })); root.replaceChildren(h("div", { class: "page" }, nodes)); return; }
    const d = st.data, sm = d.summary;
    // la chaîne de réaction : vraie séquence, d'où la numérotation
    nodes.push(h("div", { class: "chain", "aria-label": "Temps de réaction, médianes sur 7 jours" },
      step("k-data", "1", "Pannes repérées", fmt.num(sm.episodes, 0), "déduites des mesures par l'API, 7 jours"),
      step("k-ml", "2", "Signalées par le modèle", sm.episodes ? `${sm.detected_by_ml}/${sm.episodes}` : "—", sm.median_detect_s !== null ? `en ${fmt.dur(sm.median_detect_s)} (médiane)` : "aucune détection mesurée"),
      step("k-alert", "3", "Devenues incident", sm.episodes ? `${sm.with_incident}/${sm.episodes}` : "—", sm.median_incident_s !== null ? `ouvert après ${fmt.dur(sm.median_incident_s)} (médiane)` : "aucun incident"),
      step("k-alert", "4", "Notifiées", sm.with_incident ? `${sm.notified}/${sm.with_incident}` : "—", sm.median_notify_s !== null ? `${fmt.dur(sm.median_notify_s)} après l'ouverture` : "aucune notification"),
      step("k-ok", "5", "Résolues", sm.with_incident ? `${sm.resolved}/${sm.with_incident}` : "—", sm.median_resolve_s !== null ? `durée médiane ${fmt.dur(sm.median_resolve_s)}` : "—")),
      h("p", { class: "note", text: `Repère opérationnel, pas une évaluation du modèle : la précision, le rappel et le F1 viennent des rapports d'évaluation qualifiés de M3.${sm.incidents_without_episode ? ` En plus : ${sm.incidents_without_episode} incident(s) sans écart de mesure visible, montré(s) en gris sur la frise.` : ""}` }));

    // frise des 7 jours
    const tl = h("div", { class: "tl" });
    nodes.push(h("section", { class: "timeline-card" },
      h("h3", { text: "Les 7 derniers jours, cible par cible" }),
      h("div", { class: "legend" }, Object.entries(KIND).map(([k, lab]) => h("span", null, h("i", { class: `sw k-${k}` }), lab)),
        h("span", null, "◆ détection du modèle"), h("span", null, "▲ incident ouvert")),
      tl));

    const ep = selected();
    if (ep) nodes.push(detail(ep));
    else nodes.push(h("div", { class: "empty-state", text: "Aucune panne observée sur 7 jours : lancez un scénario de M1 et revenez ici." }));

    // tableau de toutes les pannes
    nodes.push(h("div", { class: "table-wrap" }, h("table", null,
      h("thead", null, h("tr", null, ["Début (UTC)", "Cible", "Panne", "Durée", "Détection", "Incident", "Notification", "Résolution"].map((x) => h("th", { text: x })))),
      h("tbody", null, d.episodes.map((e) => h("tr", { class: e.episode_id === st.sel ? "sel" : "", tabindex: 0,
        onclick: () => pick(e.episode_id), onkeydown: (ev) => { if (ev.key === "Enter") pick(e.episode_id); } },
        h("td", { text: fmt.dateTime(ms(e.start)) }),
        h("td", { text: targetLabel(targetOf(e.target_id)) }),
        h("td", null, h("i", { class: `sw k-${e.kind}` }), " ", KIND[e.kind]),
        h("td", { text: fmt.dur(e.minutes * 60) }),
        delayCell(e.ml ? e.detect_s : null, e.ml ? METHOD[e.ml.method] || e.ml.method : null),
        delayCell(e.incident ? e.incident_s : null),
        delayCell(e.incident && e.incident.notified_at ? e.notify_s : null),
        delayCell(e.incident && e.incident.resolved_at ? e.resolve_s : null, null, e.incident && !e.incident.resolved_at ? "en cours" : null)))))));
    nodes.push(h("p", { class: "note", text: `Repérage : ${d.rule}. Ces pannes sont déduites des mesures par l'API (repère opérationnel) : ce n'est pas la vérité terrain approuvée des expériences, et ces chiffres ne sont ni une précision, ni un rappel, ni un F1. Les scores scientifiques du modèle viennent des rapports d'évaluation de M3. Délais : détection et incident depuis le début de la panne, notification depuis l'ouverture de l'incident, résolution = durée de l'incident.` }));
    root.replaceChildren(h("div", { class: "page" }, nodes));
    drawTimeline(tl);
    drawZoom();
  }

  function step(k, n, title, value, sub) {
    return h("div", { class: k }, h("div", { class: "ch-n", text: n }), h("div", { class: "ch-t", text: title }), h("div", { class: "ch-v", text: value }), h("div", { class: "ch-s", text: sub }));
  }
  function delayCell(sec, extra, missing) {
    if (sec === null || sec === undefined) return h("td", { class: "miss", text: missing || "non observée" });
    return h("td", { text: extra ? `+${fmt.dur(sec)} · ${extra}` : `+${fmt.dur(sec)}` });
  }
  function pick(id) { st.sel = id; st.zoom = null; draw(); loadZoom(); }

  function drawTimeline(host) {
    const d = st.data, eps = d.episodes;
    const W = Math.max(600, host.clientWidth || 1000), lanes = [...new Set([...ctx.targets().map((t) => t.target_id), ...eps.map((e) => e.target_id)])];
    const L = 150, R = 12, laneH = 34, top = 26, H = top + lanes.length * laneH + 6;
    const x0 = ms(d.start), x1 = ms(d.end), X = (t) => L + ((t - x0) / (x1 - x0)) * (W - L - R);
    const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Frise des pannes sur 7 jours" });
    for (let t = Math.ceil(x0 / 86400000) * 86400000; t <= x1; t += 86400000) {
      svg.append(s("line", { class: "day", x1: X(t), x2: X(t), y1: top - 6, y2: H }));
      svg.append(s("text", { class: "day-t", x: X(t) + 4, y: 14 }, fmt.day(t)));
    }
    lanes.forEach((id, k) => {
      const y = top + k * laneH;
      const t = targetOf(id);
      svg.append(s("text", { class: "lane-label", x: 0, y: y + laneH / 2 + 4 }, targetLabel(t)));
      svg.append(s("rect", { class: "lane-bg", x: L, y: y + 5, width: W - L - R, height: laneH - 10, rx: 4 }));
      for (const e of eps.filter((x) => x.target_id === id)) {
        const a = X(ms(e.start)), z = Math.max(a + 7, X(ms(e.end) + 60000));
        const r = s("rect", { class: `ep k-${e.kind}${e.episode_id === st.sel ? " sel" : ""}`, x: a, y: y + 7, width: z - a, height: laneH - 14, rx: 3, tabindex: 0,
          onclick: () => pick(e.episode_id), onkeydown: (ev) => { if (ev.key === "Enter") pick(e.episode_id); } });
        r.addEventListener("mousemove", (ev) => showTip(ev, [h("div", { class: "tt-h", text: `${fmt.dateTime(ms(e.start))} UTC` }),
          h("div", { text: KIND[e.kind] }), ttRow("durée", fmt.dur(e.minutes * 60)),
          ttRow("détection", e.ml ? `+${fmt.dur(e.detect_s)}` : "aucune"), ttRow("incident", e.incident ? `+${fmt.dur(e.incident_s)}` : "aucun")]));
        r.addEventListener("mouseleave", hideTip);
        svg.append(r);
        if (e.ml) svg.append(s("path", { class: "mk-ml", d: diamond(X(ms(e.ml.first_at)), y + 4, 4) }));
        if (e.incident) svg.append(s("path", { class: "mk-inc", d: tri(X(ms(e.incident.opened_at)), y + laneH - 4, 5) }));
      }
    });
    host.replaceChildren(svg);
  }
  const diamond = (x, y, r) => `M${x},${y - r} L${x + r},${y} L${x},${y + r} L${x - r},${y} Z`;
  const tri = (x, y, r) => `M${x},${y - r} L${x + r},${y + r * 0.7} L${x - r},${y + r * 0.7} Z`;

  function detail(ep) {
    const t = targetOf(ep.target_id);
    const main = ep.metrics.find((m) => m.metric === ep.kind) || ep.metrics[0];
    const start = ms(ep.start);
    const rel = (iso) => (iso ? `+${fmt.dur((ms(iso) - start) / 1000)}` : "");
    const inc = ep.incident;
    const items = [
      { k: "k-crit", done: ep.kind !== "incident_only", t: "La panne commence", d: main ? `${METRICS[main.metric] ? METRICS[main.metric].name : main.metric} : ${metricValue(main.metric, main.peak)} au pire, ${main.baseline !== null ? `habituellement ${metricValue(main.metric, main.baseline)}` : "sans référence"}` : "", time: fmt.timeS(start), rel: "" },
      { k: "k-ml", done: !!ep.ml, t: "Le modèle la détecte", d: ep.ml ? `${METHOD[ep.ml.method] || ep.ml.method} · ${ep.ml.minutes} minute(s) jugée(s) anormale(s) · ${ep.ml.metrics.map((m) => (METRICS[m] ? METRICS[m].name : m)).join(", ")}` : "aucune décision du modèle sur cette période", time: ep.ml ? fmt.timeS(ms(ep.ml.first_at)) : "", rel: ep.ml ? rel(ep.ml.first_at) : "" },
      { k: "k-alert", done: !!inc, t: "Le worker ouvre un incident", d: inc ? `${incidentLabel(inc.type)}, après trois minutes de confirmation` : "aucun incident ouvert", time: inc ? fmt.timeS(ms(inc.opened_at)) : "", rel: inc ? rel(inc.opened_at) : "" },
      { k: "k-alert", done: !!(inc && inc.notified_at), t: "L'alerte arrive", d: inc && inc.notified_at ? `Prometheus → Alertmanager → webhook de l'API, ${fmt.dur((ms(inc.notified_at) - ms(inc.opened_at)) / 1000)} après l'ouverture` : "aucun reçu de notification", time: inc && inc.notified_at ? fmt.timeS(ms(inc.notified_at)) : "", rel: inc && inc.notified_at ? rel(inc.notified_at) : "" },
      { k: "k-ok", done: !!(inc && inc.resolved_at), t: "L'incident est résolu", d: inc && inc.resolved_at ? `après trois minutes saines · incident de ${fmt.dur((ms(inc.resolved_at) - ms(inc.opened_at)) / 1000)}` : inc ? "toujours ouvert" : "—", time: inc && inc.resolved_at ? fmt.timeS(ms(inc.resolved_at)) : "", rel: inc && inc.resolved_at ? rel(inc.resolved_at) : "" },
    ];
    const chart = h("div", { class: "chart", id: "ep-zoom" });
    return h("div", { class: "ep-detail" },
      h("section", { class: "ep-panel" },
        h("h3", { text: `${KIND[ep.kind]} · ${targetLabel(t)}` }),
        h("div", { class: "ep-sub", text: `${fmt.dateTime(start)} UTC · ${fmt.dur(ep.minutes * 60)} · ${targetWhere(t)}` }),
        h("ol", { class: "steps" }, items.map((it, i) => h("li", { class: `${it.k}${it.done ? " done" : ""}` },
          h("span", { class: "s-dot", text: String(i + 1) }),
          h("div", null, h("div", { class: "s-t", text: it.t }), h("div", { class: "s-d", text: it.d })),
          h("div", { class: "s-time" }, it.time ? h("b", { text: it.time }) : null, it.rel)))),
        h("button", { class: "btn primary", type: "button", onclick: () => ctx.replay(ep, t) }, "Rejouer sur l'architecture")),
      h("section", { class: "ep-panel" },
        h("h3", { text: "Autour de la panne" }),
        h("div", { class: "ep-sub", text: main ? `${METRICS[main.metric] ? METRICS[main.metric].name : main.metric}, minute par minute` : "" }),
        chart,
        h("div", { class: "legend" }, h("span", null, h("b", { class: "box lg-inc" }), "incident"), h("span", null, h("b", { class: "box lg-band" }), "minute jugée anormale"))));
  }

  function drawZoom() {
    const host = document.getElementById("ep-zoom");
    const ep = selected();
    if (!host || !ep) return;
    const z = st.zoom;
    if (!z || z.target_id !== ep.target_id) { host.replaceChildren(h("div", { class: "empty-state", text: ep.kind === "incident_only" ? "Pas de courbe : aucun écart de mesure." : "Chargement…" })); return; }
    const [field, unit] = UNIT_FIELD[ep.kind] || ["cpu_avg", "%"];
    const step = z.step_s * 1000, times = z.points.map((p) => ms(p.t));
    const vals = z.points.map((p) => (field === "availability_min" ? (p[field] === null ? null : p[field] * 100) : p[field]));
    const peak = Math.max(0, ...vals.filter((v) => v !== null));
    const bands = z.anomalies.filter((a) => a.anomaly).map((a) => ({ t0: ms(a.t), t1: ms(a.t) + step }));
    const incidents = z.incidents.map((i) => ({ t0: ms(i.opened_at), t1: i.resolved_at ? ms(i.resolved_at) : ms(z.end) }));
    const u = field === "availability_min" ? "%" : unit;
    lineChart(host, {
      height: 240, x0: ms(z.start), x1: ms(z.end), times, stepMs: step, yMax: u === "%" ? (peak > 80 ? 100 : niceMax(peak, 1)) : niceMax(peak, 5),
      fmtY: (v) => `${fmt.num(v)} ${u}`, series: [{ cls: "c-metric", values: vals }], bands, incidents, label: "Mesure autour de la panne",
      tooltip: (i) => [h("div", { class: "tt-h", text: `${fmt.timeS(times[i])} UTC` }), ttRow("valeur", vals[i] === null ? "—" : `${fmt.num(vals[i])} ${u}`)],
    });
  }

  return {
    show() { draw(); load(); },
    refresh() { if (!root.hidden) load(); },
    redraw() { if (!root.hidden) draw(); },
  };
}
