// Vue « Mesures » : toutes les mesures d'une cible, alignées sur le même axe du temps, avec les
// minutes jugées anormales par le modèle et les incidents. Le curseur est partagé entre graphiques.
import { h, api, fmt, ms, METRICS, metricValue, incidentLabel, targetLabel, targetWhere, lineChart, stateStrip, niceMax, ttRow, errorText, hideTip, METHOD, metricName } from "./core.js";

const PERIODS = [[1, "1 h"], [6, "6 h"], [24, "24 h"], [72, "3 jours"], [168, "7 jours"]];

// une carte = une unité ; jamais deux unités sur un même axe
const CARDS = {
  host: [
    { id: "cpu", metric: "cpu_pct", avg: "cpu_avg", max: "cpu_max", unit: "%", pct: true },
    { id: "ram", metric: "ram_pct", avg: "ram_avg", max: "ram_max", unit: "%", pct: true },
    { id: "disk", metric: "disk_pct", avg: "disk_avg", max: "disk_max", unit: "%", pct: true },
    { id: "net", metric: "net", valueKey: "net_rx_bps", altMetric: "net_tx_bps", avg: "net_rx_avg", alt: "net_tx_avg", unit: "o/s", bytes: true },
    { id: "net_err", metric: "net_err", valueKey: "net_err_ps", avg: "net_err_avg", max: "net_err_max", unit: "/s", wide: true },
  ],
  container: [
    { id: "cpu", metric: "cpu_pct", avg: "cpu_avg", max: "cpu_max", unit: "%", pct: true },
    { id: "ram", metric: "ram_pct", avg: "ram_avg", max: "ram_max", unit: "%", pct: true },
    { id: "lat", metric: "latency_ms", avg: "latency_avg", max: "latency_max", unit: "ms" },
    { id: "err", metric: "err_pct", avg: "err_avg", max: "err_max", unit: "%", pct: true },
  ],
};

export function createMeasuresView(root) {
  const st = { targets: [], target: null, hours: 24, hist: null, key: null, error: null, charts: [] };

  function setTargets(targets) {
    st.targets = targets;
    if (!st.target && targets.length) st.target = (targets.find((t) => t.kind !== "host") || targets[0]).target_id;
  }

  async function load() {
    const key = `${st.target}|${st.hours}`;
    st.key = key;
    try {
      const data = await api(`/history?target_id=${encodeURIComponent(st.target)}&hours=${st.hours}`);
      if (st.key !== key) return;
      st.hist = data;
      st.error = null;
    } catch (err) {
      if (st.key !== key) return;
      st.error = errorText(err);
    }
    draw();
  }

  function draw() {
    hideTip();
    const t = st.targets.find((x) => x.target_id === st.target);
    const pick = h("div", { class: "targets-pick", role: "group", "aria-label": "Cible" },
      st.targets.map((x) => {
        const inc = x.incident, anomaly = x.ml.some((d) => d.decision === "anomaly") || (x.ml_global && x.ml_global.decision === "anomaly");
        return h("button", { class: "tpick", type: "button", "aria-pressed": String(x.target_id === st.target),
          onclick: () => { st.target = x.target_id; st.hist = null; draw(); load(); } },
          h("span", { class: "tp-name" }, targetLabel(x),
            h("span", { class: `tag ${inc ? "crit" : anomaly ? "warn" : x.window_end ? "ok" : ""}` }, h("i"), inc ? "incident" : anomaly ? "anomalie" : x.window_end ? "normal" : "sans mesure")),
          h("span", { class: "tp-sub", text: `${x.target_id} · ${targetWhere(x)}` }),
          h("span", { class: "tp-val", text: x.kind === "host"
            ? `CPU ${metricValue("cpu_pct", x.values.cpu_pct)} · mémoire ${metricValue("ram_pct", x.values.ram_pct)} · disque ${metricValue("disk_pct", x.values.disk_pct)}`
            : `CPU ${metricValue("cpu_pct", x.values.cpu_pct)} · réponse ${metricValue("latency_ms", x.values.latency_ms)}` }));
      }));
    const seg = h("div", { class: "seg", role: "group", "aria-label": "Période" },
      PERIODS.map(([hrs, lab]) => h("button", { type: "button", "aria-pressed": String(hrs === st.hours), text: lab,
        onclick: () => { st.hours = hrs; st.hist = null; draw(); load(); } })));
    const nodes = [pick, h("div", { class: "toolbar" }, h("span", { class: "t-label", text: "Période" }), seg,
      h("span", { class: "t-label", text: "Heures en UTC, comme tout le pipeline." }))];
    if (st.error) nodes.push(h("div", { class: "alert-box", role: "alert" }, h("b", { text: "Mesures indisponibles. " }), st.error));
    if (!st.hist || st.hist.target_id !== st.target || st.hist.hours !== st.hours) {
      nodes.push(h("div", { class: "empty-state", text: st.error ? "Nouvel essai au prochain changement de période." : "Chargement des mesures…" }));
      root.replaceChildren(h("div", { class: "page" }, nodes));
      return;
    }
    const hist = st.hist, kind = t && t.kind === "host" ? "host" : "container";
    const x0 = ms(hist.start), x1 = ms(hist.end), step = hist.step_s * 1000;
    const times = hist.points.map((p) => ms(p.t) + (step > 60000 ? step / 2 : 0));
    const col = (k) => hist.points.map((p) => p[k]);

    // ML : décisions par métrique (bande de sa courbe) et signal global à part (Isolation Forest)
    const GLOBAL = "multivariate";
    const mlBy = new Map();      // intervalle -> métriques jugées anormales (infobulle)
    const bandsOf = new Map();   // métrique -> intervalles anormaux
    const globalBy = new Map();  // intervalle -> { anomaly, normal, missing } du signal global
    for (const a of hist.anomalies) {
      const k = ms(a.t);
      if (a.metric === GLOBAL) { globalBy.set(k, a); continue; }
      if (!a.anomaly) continue;
      const cur = mlBy.get(k) || [];
      cur.push(metricName(a.metric));
      mlBy.set(k, cur);
      if (!bandsOf.has(a.metric)) bandsOf.set(a.metric, []);
      bandsOf.get(a.metric).push({ t0: k, t1: k + step });
    }
    const incidents = hist.incidents.map((i) => ({ t0: ms(i.opened_at), t1: i.resolved_at ? ms(i.resolved_at) : x1, inc: i }));

    const s = hist.stats;
    const cov = s.minutes_expected ? (100 * s.minutes_received) / s.minutes_expected : null;
    const summary = h("div", { class: "chain" },
      cell("k-data", "Minutes mesurées", cov === null ? "—" : `${fmt.num(cov, 1)} %`, `${fmt.num(s.minutes_received, 0)} sur ${fmt.num(s.minutes_expected, 0)}`),
      cell("k-data", "Mesures complètes", s.minutes_received ? `${fmt.num((100 * s.minutes_valid) / s.minutes_received, 1)} %` : "—", "sans capteur manquant"),
      cell("k-ml", "Minutes anormales", fmt.num(s.anomaly_minutes, 0), "au moins une décision anormale (métrique ou global)"),
      cell("k-alert", "Incidents", fmt.num(s.incidents, 0), s.incidents ? `${s.incidents_resolved} résolu(s), durée moyenne ${fmt.dur(s.mean_incident_duration_s)}` : "aucun sur la période"),
      cell("k-alert", "Notifications", fmt.num(s.notifications, 0), "reçues par le webhook"));

    const grid = h("div", { class: "chart-grid" });
    const hosts = [];
    st.charts = [];
    const sync = (tm) => st.charts.forEach((c) => c.setCursor(tm));
    for (const card of CARDS[kind]) {
      const meta = METRICS[card.metric];
      const avg = col(card.avg), max = card.max ? col(card.max) : null, alt = card.alt ? col(card.alt) : null;
      const lastIdx = (() => { for (let i = avg.length - 1; i >= 0; i--) if (avg[i] !== null) return i; return -1; })();
      const fmtV = (v) => (card.bytes ? fmt.bytes(v) : v === null || v === undefined ? "—" : `${fmt.num(v)} ${card.unit}`);
      const peak = Math.max(0, ...[...avg, ...(max || []), ...(alt || [])].filter((v) => v !== null));
      const chartHost = h("div", { class: "chart" });
      // la valeur en tête est celle de la dernière minute, comme sur la carte de la cible
      const live = t && t.values ? t.values[card.valueKey || card.metric] : undefined;
      const liveAlt = t && t.values && card.altMetric ? t.values[card.altMetric] : undefined;
      const nowText = live !== undefined && live !== null
        ? `${fmtV(live)}${liveAlt !== undefined && liveAlt !== null ? ` / ${fmtV(liveAlt)}` : ""}`
        : lastIdx < 0 ? "—" : fmtV(avg[lastIdx]);
      grid.append(h("section", { class: `chart-card${card.wide ? " wide" : ""}` },
        h("div", { class: "cc-head" },
          h("div", null, h("h3", { text: meta.name }), h("div", { class: "cc-what", text: (meta.what || {})[kind] || "" })),
          h("div", { class: "cc-now" }, h("b", { text: nowText }),
            h("span", { text: `dernière minute${max ? ` · pic ${fmtV(Math.max(0, ...max.filter((v) => v !== null)))} sur la période` : ""}` }))),
        chartHost,
        h("div", { class: "legend" },
          h("span", null, h("b", { class: "c-metric", style: null }), card.alt ? "entrant" : max ? "moyenne de l'intervalle" : "valeur"),
          alt ? h("span", null, h("b", { class: "lg-alt" }), "sortant") : null,
          max ? h("span", null, h("b", { class: "lg-max" }), "maximum de l'intervalle") : null,
          h("span", null, h("b", { class: "box lg-band" }), "minute jugée anormale"),
          h("span", null, h("b", { class: "box lg-inc" }), "incident"))));
      hosts.push(() => {
        const yMax = card.pct ? (peak > 80 ? 100 : niceMax(peak, 1)) : niceMax(peak, card.unit === "ms" ? 5 : 1);
        const series = [];
        if (max) series.push({ cls: "c-metric", values: max, thin: true });
        if (alt) series.push({ cls: "c-alt", values: alt });
        series.push({ cls: "c-metric", values: avg });
        st.charts.push(lineChart(chartHost, {
          height: 190, x0, x1, times, stepMs: step, yMax, fmtY: (v) => (card.bytes ? fmt.bytes(v) : `${fmt.num(v)} ${card.unit}`),
          label: meta.name, series, bands: bandsOf.get(card.metric) || [], incidents, onHover: sync,
          tooltip: (i) => {
            const ml = mlBy.get(ms(hist.points[i].t));
            const incHere = incidents.filter((x) => times[i] >= x.t0 && times[i] <= x.t1);
            return [h("div", { class: "tt-h", text: `${fmt.dateTime(ms(hist.points[i].t))} UTC` }),
              ttRow(card.alt ? "entrant" : "moyenne", fmtV(avg[i])),
              alt ? ttRow("sortant", fmtV(alt[i])) : null,
              max ? ttRow("maximum", fmtV(max[i])) : null,
              ml ? h("div", { class: "tt-n", text: `Anomalie (par métrique) : ${[...new Set(ml)].join(", ")}` }) : null,
              ...incHere.map((x) => h("div", { class: "tt-n", text: incidentLabel(x.inc.type) }))].filter(Boolean);
          },
        }));
      });
    }
    // disponibilité (conteneur) : une bande d'état, pas une courbe
    if (kind === "container") {
      const strip = h("div", { class: "chart" });
      grid.append(h("section", { class: "chart-card wide" },
        h("div", { class: "cc-head" }, h("div", null, h("h3", { text: METRICS.availability.name }), h("div", { class: "cc-what", text: METRICS.availability.what.container })),
          h("div", { class: "cc-now" }, h("b", { text: (() => { const v = col("availability_min").filter((x) => x !== null); return v.length ? (v[v.length - 1] >= 1 ? "disponible" : "indisponible") : "—"; })() }))),
        strip,
        h("div", { class: "legend" },
          h("span", null, h("b", { class: "box lg-ok" }), "toutes les sondes réussissent"),
          h("span", null, h("b", { class: "box lg-ko" }), "au moins un échec"),
          h("span", null, h("b", { class: "box lg-none" }), "pas de sonde"))));
      hosts.push(() => {
        const segs = [];
        hist.points.forEach((p, i) => {
          const v = p.availability_min, t0 = ms(p.t);
          const cls = v === null ? "c-unknown" : v >= 1 ? "c-ok" : "c-crit";
          const last = segs[segs.length - 1];
          if (last && last.cls === cls && Math.abs(last.t1 - t0) < 1000) { last.t1 = t0 + step; return; }
          segs.push({ cls, t0, t1: t0 + step, tip: null });
        });
        for (const g of segs) g.tip = () => [h("div", { class: "tt-h", text: `${fmt.dateTime(g.t0)} → ${fmt.time(g.t1)}` }),
          h("div", { text: g.cls === "c-ok" ? "Service disponible" : g.cls === "c-crit" ? "Service indisponible" : "Pas de sonde" })];
        stateStrip(strip, { x0, x1, segs, height: 30 });
      });
    }

    // signal global de la cible (Isolation Forest) : sa propre bande, jamais recopié sur une métrique
    {
      const strip = h("div", { class: "chart" });
      const decided = [...globalBy.values()].filter((a) => a.anomaly || a.normal);
      const lastG = (() => { const ks = [...globalBy.keys()].sort((a, b) => a - b); return ks.length ? globalBy.get(ks[ks.length - 1]) : null; })();
      grid.append(h("section", { class: "chart-card wide" },
        h("div", { class: "cc-head" }, h("div", null, h("h3", { text: "Comportement global de la cible" }),
          h("div", { class: "cc-what", text: `${METHOD.isolation_forest} juge toutes les mesures ensemble : un signal à part, qui ouvre son propre type d'incident.` })),
          h("div", { class: "cc-now" }, h("b", { text: !lastG ? "aucune décision" : lastG.anomaly ? "anormal" : lastG.normal ? "normal" : "sans décision" }),
            h("span", { text: decided.length ? "dernier intervalle analysé" : "le modèle global n'a rien écrit sur la période" }))),
        strip,
        h("div", { class: "legend" },
          h("span", null, h("b", { class: "box lg-ko" }), "au moins une minute anormale"),
          h("span", null, h("b", { class: "box lg-ok" }), "normal"),
          h("span", null, h("b", { class: "box lg-none" }), "pas de décision (jamais « normal »)"))));
      hosts.push(() => {
        const segs = [];
        hist.points.forEach((p) => {
          const t0 = ms(p.t), a = globalBy.get(t0);
          const cls = !a ? "c-unknown" : a.anomaly ? "c-crit" : a.normal ? "c-ok" : "c-unknown";
          const last = segs[segs.length - 1];
          if (last && last.cls === cls && Math.abs(last.t1 - t0) < 1000) { last.t1 = t0 + step; return; }
          segs.push({ cls, t0, t1: t0 + step, tip: null });
        });
        for (const g of segs) g.tip = () => [h("div", { class: "tt-h", text: `${fmt.dateTime(g.t0)} → ${fmt.time(g.t1)}` }),
          h("div", { text: g.cls === "c-crit" ? "Comportement global anormal" : g.cls === "c-ok" ? "Comportement global normal" : "Pas de décision du modèle global" })];
        stateStrip(strip, { x0, x1, segs, height: 30 });
      });
    }

    // incidents de la période
    const incList = hist.incidents.length
      ? h("div", { class: "table-wrap" }, h("table", null,
        h("thead", null, h("tr", null, ["Incident", "Ouvert", "Résolu", "Durée", "État"].map((x) => h("th", { text: x })))),
        h("tbody", null, [...hist.incidents].reverse().map((i) => h("tr", null,
          h("td", { text: incidentLabel(i.type) }), h("td", { text: fmt.dateTime(ms(i.opened_at)) }),
          h("td", { class: i.resolved_at ? "" : "miss", text: i.resolved_at ? fmt.time(ms(i.resolved_at)) : "en cours" }),
          h("td", { text: i.resolved_at ? fmt.dur((ms(i.resolved_at) - ms(i.opened_at)) / 1000) : "—" }),
          h("td", { text: i.status === "resolved" ? "résolu" : i.status === "unknown" ? "inconnu" : "ouvert" }))))))
      : h("div", { class: "empty-state", text: "Aucun incident sur cette période." });

    nodes.push(summary, grid, h("h3", { class: "section-h", text: "Incidents de la période" }), incList,
      h("p", { class: "note", text: `Un point = ${hist.step_s >= 120 ? `la moyenne de ${Math.round(hist.step_s / 60)} minutes` : "une minute"}. Une minute sans mesure est un trou, jamais un zéro. Bandes violettes d'une courbe : décisions de cette métrique seulement (méthode prioritaire exploitable, comme le worker). Le signal global d'${METHOD.isolation_forest} juge la cible entière : il a sa propre bande et n'est jamais recopié sur une métrique.` }));
    root.replaceChildren(h("div", { class: "page" }, nodes));
    for (const f of hosts) f();
  }

  function cell(k, title, value, sub) {
    return h("div", { class: k }, h("div", { class: "ch-t", text: title }), h("div", { class: "ch-v", text: value }), h("div", { class: "ch-s", text: sub }));
  }

  return {
    setTargets,
    show(targets) { setTargets(targets); draw(); if (st.target) load(); },
    redraw() { if (!root.hidden) draw(); },
    refresh() { if (!root.hidden && st.target) load(); },
  };
}
