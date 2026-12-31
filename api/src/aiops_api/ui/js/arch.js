// Vue « Architecture en direct » : le plan des trois serveurs, chaque composant avec son état réel,
// et des signaux qui circulent quand les données circulent vraiment :
//  - une collecte Prometheus = un signal, au rythme réel de chaque cible (heure du dernier scrape) ;
//  - une nouvelle fenêtre écrite par l'ETL, un nouveau résultat ML, une minute jugée par le worker,
//    une notification reçue = un signal sur le chemin concerné, au moment où la base l'a enregistré.
// Rien n'est animé « pour faire joli » : sans donnée, pas de signal.

import { h, s, fmt, ms, metricValue, metricName as METRICS_NAME, incidentLabel, targetLabel, METHOD, serverNow, reducedMotion, hideTip } from "./core.js";

const VB = { w: 1500, h: 960 };

// ---------------------------------------------------------------- plan
const ZONES = [
  { id: "node2", x: 20, y: 90, w: 360, h: 530, name: "node2 · laboratoire", role: "le système observé et ses pannes", tag: "10.10.1.3" },
  { id: "node1", x: 705, y: 90, w: 540, h: 192, name: "node1 · calcul", role: "les modèles de détection", tag: "10.10.1.2" },
  { id: "node0", x: 420, y: 310, w: 1070, h: 630, name: "node0 · socle stable", role: "collecte, données, alertes", tag: "10.10.1.1" },
];

const C = {
  lab: { x: 40, y: 150, w: 320, h: 232, name: "Application de lab", sub: "conteneur lab-api, port 8081", owner: "M1" },
  scen: { x: 40, y: 396, w: 320, h: 80, name: "Injecteur de scénarios", sub: "CPU, mémoire, disque, réseau, arrêt", owner: "M1" },
  host2: { x: 40, y: 490, w: 320, h: 112, name: "Serveur node2", sub: "node-exporter et cAdvisor", owner: "M1" },
  ml: { x: 725, y: 148, w: 290, h: 118, name: "Worker de détection", sub: "une analyse par fenêtre d'une minute", owner: "M3" },
  host1: { x: 1035, y: 148, w: 190, h: 118, name: "Serveur node1", sub: "node-exporter et cAdvisor", owner: "M1" },
  prom: { x: 445, y: 388, w: 230, h: 200, name: "Prometheus", sub: "collecte toutes les 15 s, sonde Blackbox", owner: "M1" },
  etl: { x: 445, y: 612, w: 230, h: 88, name: "ETL des fenêtres", sub: "une fenêtre par cible et par minute", owner: "M2" },
  host0: { x: 445, y: 724, w: 230, h: 84, name: "Serveur node0", sub: "node-exporter et cAdvisor", owner: "M1" },
  pg: { x: 715, y: 388, w: 290, h: 312, name: "PostgreSQL", sub: "la mémoire du pipeline", owner: "M2" },
  worker: { x: 1045, y: 388, w: 190, h: 96, name: "Worker d'incidents", sub: "ouvre, suit, résout", owner: "M4" },
  api: { x: 1045, y: 512, w: 190, h: 96, name: "API AIOps", sub: "lecture, /metrics, webhook", owner: "M4" },
  am: { x: 1275, y: 388, w: 190, h: 96, name: "Alertmanager", sub: "regroupe puis envoie", owner: "M4" },
  grafana: { x: 715, y: 836, w: 290, h: 80, name: "Grafana", sub: "tableaux de bord d'exploitation", owner: "M4" },
  ui: { x: 1045, y: 836, w: 190, h: 80, name: "Interface web", sub: "l'écran que vous regardez", owner: "M4" },
};
// tables de PostgreSQL : un tiroir chacune, dans la boite de la base
const SLABS = [
  { id: "features", label: "Mesures par minute", y: 438 },
  { id: "results", label: "Résultats du modèle", y: 500 },
  { id: "incidents", label: "Incidents", y: 562 },
  { id: "notifications", label: "Notifications reçues", y: 624 },
];
const slabY = (id) => SLABS.find((x) => x.id === id).y + 24;

// Chemins orthogonaux (coins arrondis), dans le sens réel de la donnée ; tracés pour ne pas se chevaucher.
const E = {
  scr_lab: { k: "metric", label: "/metrics", pts: [[360, 300], [404, 300], [404, 410], [445, 410]] },
  probe: { k: "metric", label: "sonde", pts: [[445, 440], [392, 440], [392, 352], [360, 352]] },
  scr_host2: { k: "metric", pts: [[360, 546], [414, 546], [414, 470], [445, 470]] },
  scr_host0: { k: "metric", pts: [[445, 766], [430, 766], [430, 500], [445, 500]] },
  scr_host1: { k: "metric", pts: [[1130, 266], [1130, 296], [620, 296], [620, 388]] },
  query_etl: { k: "metric", label: "chaque minute", pts: [[560, 588], [560, 612]] },
  etl_pg: { k: "data", pts: [[675, 656], [697, 656], [697, slabY("features")], [715, slabY("features")]] },
  pg_ml: { k: "data", label: "fenêtres", pts: [[800, 388], [800, 266]] },
  ml_pg: { k: "ml", label: "résultats", pts: [[925, 266], [925, 388]] },
  pg_worker: { k: "ml", pts: [[1005, slabY("results")], [1025, slabY("results")], [1025, 420], [1045, 420]] },
  worker_pg: { k: "alert", pts: [[1045, 452], [1033, 452], [1033, slabY("incidents")], [1005, slabY("incidents")]] },
  api_scrape: { k: "alert", label: "incidents actifs", labelAt: [1120, 364, "middle"], pts: [[1235, 540], [1252, 540], [1252, 370], [640, 370], [640, 388]] },
  rule_am: { k: "alert", label: "règle d'alerte", labelAt: [1362, 372, "end"], pts: [[660, 388], [660, 378], [1370, 378], [1370, 388]] },
  am_api: { k: "alert", label: "webhook", pts: [[1370, 484], [1370, 580], [1235, 580]] },
  api_pg: { k: "alert", pts: [[1045, 592], [1039, 592], [1039, slabY("notifications")], [1005, slabY("notifications")]] },
  graf_pg: { k: "view", pts: [[860, 700], [860, 836]] },
  graf_prom: { k: "view", pts: [[715, 876], [686, 876], [686, 560], [675, 560]] },
  api_ui: { k: "view", pts: [[1140, 608], [1140, 836]] },
};

// cible Prometheus (job, target_id) -> chemin parcouru par ses collectes
function edgeForTarget(t) {
  const id = t.target_id || "";
  if (t.job === "app") return "scr_lab";
  if (t.job === "blackbox") return id === "s3.lab-api" ? "probe" : null;
  if (t.job === "aiops-api") return "api_scrape";
  if (t.job === "node" || t.job === "cadvisor") {
    if (id.startsWith("s3")) return "scr_host2";
    if (id.startsWith("s2")) return "scr_host1";
    if (id.startsWith("s1")) return "scr_host0";
  }
  return null;
}

function roundedPath(pts, r = 10) {
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], [x2, y2] = pts[i + 1];
    const d1 = Math.hypot(x1 - x0, y1 - y0), d2 = Math.hypot(x2 - x1, y2 - y1);
    const rr = Math.min(r, d1 / 2, d2 / 2);
    const ax = x1 - ((x1 - x0) / d1) * rr, ay = y1 - ((y1 - y0) / d1) * rr;
    const bx = x1 + ((x2 - x1) / d2) * rr, by = y1 + ((y2 - y1) / d2) * rr;
    d += ` L${ax},${ay} Q${x1},${y1} ${bx},${by}`;
  }
  const last = pts[pts.length - 1];
  return `${d} L${last[0]},${last[1]}`;
}

// ---------------------------------------------------------------- textes de l'inspecteur et de la visite
const INFO = {
  lab: { what: "Une petite application web qui joue le rôle du service en production. C'est elle que les scénarios mettent en difficulté.", minute: "Prometheus lit ses compteurs et Blackbox l'interroge toutes les 15 s." },
  scen: { what: "Les expériences de M1 : pression CPU et mémoire, remplissage du disque, dégradation réseau, arrêt du conteneur. Chaque expérience est bornée dans le temps et annulée automatiquement.", minute: "Rien quand aucune expérience ne tourne ; sinon l'effet apparaît dans les mesures dès la minute suivante." },
  host2: { what: "Les capteurs de la machine node2 : node-exporter (CPU, mémoire, disque, réseau de la machine) et cAdvisor (ressources de chaque conteneur).", minute: "Ils répondent à Prometheus toutes les 15 s." },
  host1: { what: "Les capteurs de la machine node1, qui héberge le calcul ML.", minute: "Ils répondent à Prometheus toutes les 15 s." },
  host0: { what: "Les capteurs de la machine node0, le socle stable qui porte la collecte, la base et les services M4.", minute: "Ils répondent à Prometheus toutes les 15 s." },
  prom: { what: "Le collecteur. Il interroge chaque capteur toutes les 15 s, garde 7 jours d'historique et évalue les règles d'alerte M4. Sa sonde Blackbox vérifie de l'extérieur que lab-api répond.", minute: "Environ 4 collectes et 4 sondes par cible et par minute. Trois minutes de sonde en échec ouvrent un incident « service indisponible »." },
  etl: { what: "Transforme les séries Prometheus en une fenêtre fermée d'une minute par cible. Une mesure absente reste absente, jamais un zéro.", minute: "La fenêtre W est écrite vers W + 18 s." },
  pg: { what: "La mémoire du pipeline : les fenêtres, les résultats du modèle, les incidents et les reçus de notification. Chaque service n'a que les droits dont il a besoin.", minute: "Une ligne par cible et par minute, puis les résultats et les décisions qui en découlent." },
  ml: { what: "Analyse chaque fenêtre : par métrique (seuil statique, MAD), sur la cible entière (Isolation Forest, un signal global à part), et prévision du disque à +5 min. Une donnée manquante donne « inconnu », jamais « normal ».", minute: "La fenêtre W est analysée vers W + 30 s." },
  worker: { what: "Transforme les résultats en incidents : pour chaque métrique, la méthode prioritaire exploitable (MAD, puis seuil) ; le signal global d'Isolation Forest donne son propre type d'incident. Trois minutes de confirmation pour ouvrir comme pour résoudre, jamais résolu sans preuve.", minute: "La fenêtre W est jugée vers W + 40 s ; il attend le modèle jusqu'à 3 minutes." },
  am: { what: "Reçoit les alertes de Prometheus, les regroupe par cible et par type, et les envoie au webhook privé de l'API.", minute: "Attend 30 s pour regrouper, puis renvoie au plus toutes les 5 min." },
  api: { what: "Le point d'accès : lecture protégée par jeton, /metrics pour Prometheus, et webhook qui enregistre chaque notification une seule fois.", minute: "Prometheus la lit toutes les 15 s." },
  grafana: { what: "Les tableaux de bord pour l'exploitation : vue globale, détail d'un serveur, incidents et ML.", minute: "Relit Prometheus et PostgreSQL toutes les 30 s." },
  ui: { what: "Cette interface. Elle lit l'API avec le jeton de lecture et ne peut rien modifier.", minute: "Rafraîchie toutes les 5 s." },
};

const TOUR = [
  { on: ["lab", "scen"], edges: [], title: "Le système observé", text: "Une application web sur node2. Les scénarios de M1 la poussent à bout : CPU, mémoire, disque, réseau, arrêt." },
  { on: ["host2", "host1", "host0", "lab", "prom"], edges: ["probe"], title: "Les capteurs", text: "Sur chaque serveur, node-exporter et cAdvisor mesurent la machine et les conteneurs. La sonde Blackbox vérifie de l'extérieur que lab-api répond." },
  { on: ["prom"], edges: ["scr_lab", "scr_host2", "scr_host0", "scr_host1"], title: "La collecte", text: "Prometheus interroge chaque capteur toutes les 15 s et garde 7 jours d'historique. Chaque point bleu qui circule est une collecte réelle." },
  { on: ["etl", "pg"], edges: ["query_etl", "etl_pg"], title: "Une fenêtre par minute", text: "L'ETL résume chaque minute en une fenêtre par cible et l'écrit dans PostgreSQL. Une mesure absente reste absente." },
  { on: ["ml", "pg"], edges: ["pg_ml", "ml_pg"], title: "La détection", text: "Sur node1, le worker ML analyse chaque fenêtre : seuil et MAD par métrique, Isolation Forest sur la cible entière, prévision du disque. Ses résultats retournent dans la base." },
  { on: ["worker", "pg"], edges: ["pg_worker", "worker_pg"], title: "La décision", text: "Le worker d'incidents prend la méthode prioritaire de chaque métrique, traite le signal global à part, demande trois minutes de confirmation, puis ouvre ou résout l'incident." },
  { on: ["prom", "am", "api", "pg"], edges: ["api_scrape", "rule_am", "am_api", "api_pg"], title: "L'alerte", text: "L'API publie les incidents actifs, Prometheus déclenche la règle, Alertmanager regroupe et appelle le webhook : chaque notification est enregistrée une seule fois." },
  { on: ["grafana", "ui"], edges: ["graf_prom", "graf_pg", "api_ui"], title: "La visualisation", text: "Grafana pour l'exploitation au quotidien, et cette interface pour voir toute la chaîne d'un coup d'œil." },
];

// ---------------------------------------------------------------- vue
export function createArchView(root, ctx) {
  const st = { topo: null, live: null, prev: null, selected: null, tour: -1, replay: null, particles: [], scrapeNext: new Map(), raf: 0 };
  const svg = s("svg", { viewBox: `0 0 ${VB.w} ${VB.h}`, preserveAspectRatio: "xMidYMid meet", role: "img", "aria-label": "Architecture du projet AIOps, en direct" });
  const defs = s("defs", null,
    s("pattern", { id: "hatch", width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
      s("rect", { width: 8, height: 8, fill: "#10223b" }), s("line", { x1: 0, y1: 0, x2: 0, y2: 8, stroke: "#213a5c", "stroke-width": 3 })),
    s("filter", { id: "glow", x: "-50%", y: "-50%", width: "200%", height: "200%" },
      s("feGaussianBlur", { stdDeviation: 2.5, result: "b" }), s("feMerge", null, s("feMergeNode", { in: "b" }), s("feMergeNode", { in: "SourceGraphic" }))));
  svg.append(defs);
  const gZones = s("g"), gEdges = s("g"), gComps = s("g"), gParticles = s("g", { filter: "url(#glow)" });
  svg.append(gZones, gEdges, gComps, gParticles);

  for (const z of ZONES) {
    const tagW = z.tag.length * 7 + 18;
    gZones.append(s("g", { class: "zone" },
      s("rect", { class: "zone-box", x: z.x, y: z.y, width: z.w, height: z.h, rx: 14 }),
      s("text", { class: "zone-name", x: z.x + 18, y: z.y + 28 }, z.name),
      s("text", { class: "zone-role", x: z.x + 18, y: z.y + 46 }, z.role),
      s("rect", { class: "zone-tag", x: z.x + z.w - tagW - 14, y: z.y + 14, width: tagW, height: 20, rx: 10 }),
      s("text", { class: "zone-tag-t", x: z.x + z.w - tagW / 2 - 14, y: z.y + 28, "text-anchor": "middle" }, z.tag)));
  }

  const edgeEls = {};
  for (const [id, e] of Object.entries(E)) {
    const d = roundedPath(e.pts);
    const path = s("path", { class: `edge k-${e.k}`, d, id: `edge-${id}` });
    const [ax, ay] = e.pts[e.pts.length - 1], [bx, by] = e.pts[e.pts.length - 2];
    const ang = Math.atan2(ay - by, ax - bx);
    const arrow = s("path", { class: `edge-arrow k-${e.k}`, d: "M0,0 L-8,-4 L-8,4 Z", transform: `translate(${ax},${ay}) rotate(${(ang * 180) / Math.PI})` });
    const g = s("g", { class: `edge-g` }, path, arrow);
    if (e.label && e.labelAt) {
      g.append(s("text", { class: "edge-label", x: e.labelAt[0], y: e.labelAt[1], "text-anchor": e.labelAt[2] }, e.label));
    } else if (e.label) {
      const [x0, y0] = e.pts[0], [x1, y1] = e.pts[1];
      const horiz = Math.abs(y1 - y0) < 1;
      g.append(s("text", { class: "edge-label", x: horiz ? (x0 + x1) / 2 : x0 + 6, y: horiz ? y0 - 6 : (y0 + y1) / 2 + 4, "text-anchor": horiz ? "middle" : "start" }, e.label));
    }
    gEdges.append(g);
    edgeEls[id] = { path, len: path.getTotalLength ? 0 : 0, k: e.k, g };
  }

  // composants
  const compEls = {};
  const valNodes = {};
  function comp(id) {
    const c = C[id];
    const g = s("g", { class: "comp st-unknown", tabindex: 0, role: "button", "aria-label": `${c.name} : détails` });
    g.append(s("rect", { class: "c-hot-ring", x: c.x - 4, y: c.y - 4, width: c.w + 8, height: c.h + 8, rx: 12 }));
    g.append(s("rect", { class: "c-box", x: c.x, y: c.y, width: c.w, height: c.h, rx: 9 }));
    g.append(s("circle", { class: "c-led", cx: c.x + 14, cy: c.y + 19, r: 4.5 }));
    g.append(s("text", { class: "c-name", x: c.x + 26, y: c.y + 24 }, c.name));
    if (c.owner) {
      const ow = 26;
      g.append(s("rect", { class: "c-owner", x: c.x + c.w - ow - 8, y: c.y + 10, width: ow, height: 17, rx: 4 }));
      g.append(s("text", { class: "c-owner-t", x: c.x + c.w - ow / 2 - 8, y: c.y + 22, "text-anchor": "middle" }, c.owner));
    }
    g.append(s("text", { class: "c-sub", x: c.x + 14, y: c.y + 42 }, c.sub));
    const rp = s("text", { class: "c-rp", x: c.x + 14, y: c.y + 66 }, "");
    const rp2 = s("text", { class: "c-rp2", x: c.x + 14, y: c.y + 84 }, "");
    g.append(rp, rp2);
    valNodes[`rp_${id}`] = rp;
    valNodes[`rp2_${id}`] = rp2;
    g.addEventListener("click", () => select(id));
    g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); select(id); } });
    gComps.append(g);
    compEls[id] = g;
    return g;
  }
  const text = (g, key, x, y, cls, anchor) => {
    const t = s("text", { class: cls, x, y, "text-anchor": anchor || "start" }, "—");
    g.append(t);
    valNodes[key] = t;
    return t;
  };

  // lab-api : quatre jauges + mini-courbe
  {
    const g = comp("lab"), c = C.lab;
    const gauges = [["cpu_pct", "CPU"], ["ram_pct", "Mémoire"], ["latency_ms", "Réponse"], ["availability", "Dispo."]];
    gauges.forEach(([m, lab], i) => {
      const x = c.x + 14 + i * 71, y = c.y + 58;
      g.append(s("text", { class: "c-val-s", x, y: y + 12 }, lab));
      text(g, `lab_${m}`, x, y + 32, "c-val");
      g.append(s("rect", { class: "c-gauge-bg", x, y: y + 40, width: 62, height: 5, rx: 2.5 }));
      const bar = s("rect", { class: "c-gauge", x, y: y + 40, width: 0, height: 5, rx: 2.5 });
      g.append(bar);
      valNodes[`labbar_${m}`] = bar;
    });
    g.append(s("text", { class: "c-val-s", x: c.x + 14, y: c.y + 132 }, "CPU sur les 60 dernières minutes"));
    g.append(s("rect", { class: "c-gauge-bg", x: c.x + 14, y: c.y + 140, width: c.w - 28, height: 60, rx: 4 }));
    const sp = s("path", { class: "c-spark", d: "" });
    g.append(sp);
    valNodes.lab_spark = sp;
    text(g, "lab_state", c.x + 14, c.y + 220, "c-val-s");
  }
  { const g = comp("scen"), c = C.scen; text(g, "scen_state", c.x + 14, c.y + 66, "c-val"); }
  for (const id of ["host2", "host0", "host1"]) {
    const g = comp(id), c = C[id];
    if (id === "host1") {
      text(g, `${id}_cpu`, c.x + 14, c.y + 70, "c-val");
      text(g, `${id}_ram`, c.x + 100, c.y + 70, "c-val");
      text(g, `${id}_scr`, c.x + 14, c.y + 100, "c-val-s");
    } else if (id === "host2") {
      text(g, `${id}_cpu`, c.x + 14, c.y + 68, "c-val");
      text(g, `${id}_ram`, c.x + 110, c.y + 68, "c-val");
      text(g, `${id}_disk`, c.x + 206, c.y + 68, "c-val");
      text(g, `${id}_scr`, c.x + 14, c.y + 96, "c-val-s");
    } else {
      text(g, `${id}_cpu`, c.x + 14, c.y + 64, "c-val");
      text(g, `${id}_ram`, c.x + 120, c.y + 64, "c-val");
      text(g, `${id}_scr`, c.x + 14, c.y + 78, "c-val-s");
    }
  }
  {
    const g = comp("prom"), c = C.prom;
    text(g, "prom_targets", c.x + 14, c.y + 78, "c-big");
    text(g, "prom_targets_s", c.x + 100, c.y + 78, "c-val-s");
    text(g, "prom_series", c.x + 14, c.y + 106, "c-val");
    text(g, "prom_rate", c.x + 14, c.y + 124, "c-val-s");
    text(g, "prom_rules", c.x + 14, c.y + 150, "c-val-s");
    text(g, "bb_res", c.x + 14, c.y + 176, "c-val");
  }
  { const g = comp("etl"), c = C.etl; text(g, "etl_last", c.x + 14, c.y + 64, "c-val"); text(g, "etl_lag", c.x + 14, c.y + 79, "c-val-s"); }
  {
    const g = comp("pg"), c = C.pg;
    for (const sl of SLABS) {
      const r = s("rect", { class: "c-slab", x: c.x + 12, y: sl.y, width: c.w - 24, height: 50, rx: 6 });
      g.append(r);
      valNodes[`slab_${sl.id}`] = r;
      g.append(s("text", { class: "c-val-s", x: c.x + 24, y: sl.y + 19 }, sl.label));
      text(g, `slab_${sl.id}_v`, c.x + 24, sl.y + 39, "c-val");
      text(g, `slab_${sl.id}_t`, c.x + c.w - 24, sl.y + 39, "c-val-s", "end");
    }
  }
  {
    const g = comp("ml"), c = C.ml;
    const chips = [["static", "Seuil statique"], ["mad", "MAD"], ["isolation_forest", "Isolation Forest"], ["forecast", "Prévision disque"]];
    chips.forEach(([k, lab], i) => {
      const x = c.x + 14 + (i % 2) * 134, y = c.y + 52 + Math.floor(i / 2) * 25;
      const r = s("rect", { class: "c-chip", x, y, width: 126, height: 20, rx: 10 });
      g.append(r, s("text", { class: "c-chip-t", x: x + 63, y: y + 14, "text-anchor": "middle" }, lab));
      valNodes[`chip_${k}`] = r;
    });
    text(g, "ml_state", c.x + 14, c.y + 108, "c-val-s");
  }
  { const g = comp("worker"), c = C.worker; text(g, "w_cursor", c.x + 14, c.y + 66, "c-val"); text(g, "w_inc", c.x + 14, c.y + 82, "c-val-s"); }
  { const g = comp("am"), c = C.am; text(g, "am_alerts", c.x + 14, c.y + 66, "c-val"); text(g, "am_names", c.x + 14, c.y + 82, "c-val-s"); }
  { const g = comp("api"), c = C.api; text(g, "api_state", c.x + 14, c.y + 66, "c-val"); text(g, "api_scr", c.x + 14, c.y + 82, "c-val-s"); }
  { const g = comp("grafana"), c = C.grafana; text(g, "graf_state", c.x + 14, c.y + 66, "c-val"); text(g, "graf_v", c.x + 14, c.y + 80, "c-val-s"); }
  { const g = comp("ui"), c = C.ui; text(g, "ui_state", c.x + 14, c.y + 66, "c-val"); }

  // bandeau, légende, actions, inspecteur
  const banner = h("div", { class: "banner ok", role: "status" });
  const legend = h("div", { class: "arch-legend", "aria-label": "Légende des signaux" },
    h("span", null, h("b", { class: "lg-metric" }), "collecte (15 s)"),
    h("span", null, h("b", { class: "lg-data" }), "fenêtre d'une minute"),
    h("span", null, h("b", { class: "lg-ml" }), "résultat du modèle"),
    h("span", null, h("b", { class: "lg-alert" }), "incident et alerte"));
  const tourBtn = h("button", { class: "btn primary", type: "button", onclick: () => startTour() },
    svgIcon("M5 4l14 8-14 8z"), "Visite guidée");
  const actions = h("div", { class: "arch-actions" }, tourBtn);
  const inspector = h("aside", { class: "inspector", hidden: true, "aria-label": "Détails du composant" });
  const tourCard = h("div", { class: "tour", hidden: true, role: "dialog", "aria-live": "polite" });
  const replayBar = h("div", { class: "replay-bar", hidden: true, role: "status" });
  const wrap = h("div", { class: "arch" }, svg, banner, legend, actions, inspector, tourCard, replayBar);
  root.replaceChildren(wrap);

  document.addEventListener("keydown", (ev) => {
    if (root.hidden) return;
    if (ev.key === "Escape") { if (st.tour >= 0) endTour(); else if (st.selected) select(null); }
    if (st.tour >= 0 && ev.key === "ArrowRight") tourGo(st.tour + 1);
    if (st.tour >= 0 && ev.key === "ArrowLeft") tourGo(st.tour - 1);
  });

  // ---------------------------------------------------------------- états
  const P = () => (st.topo ? st.topo.prometheus : null);
  const targetsOf = (job, tid) => (P() && P().targets ? P().targets.filter((t) => t.job === job && (!tid || t.target_id === tid)) : []);
  const health = (list) => (!list.length ? "unknown" : list.every((t) => t.health === "up") ? "up" : list.some((t) => t.health === "up") ? "partial" : "down");
  const ageS = (iso) => (iso ? (serverNow() - ms(iso)) / 1000 : null);
  const liveTarget = (id) => (st.live ? st.live.targets.find((t) => t.target_id === id) : null);
  const promLive = (id) => (P() && P().live ? P().live[id] || {} : {});

  function setState(id, state) {
    const g = compEls[id];
    g.classList.remove("st-ok", "st-warn", "st-crit", "st-unknown", "st-idle");
    g.classList.add(`st-${state}`);
    g.dataset.state = state;
  }
  const set = (key, v) => { if (valNodes[key]) valNodes[key].textContent = v; };

  function labState() {
    const lt = liveTarget("s3.lab-api"), pl = promLive("s3.lab-api");
    const v = (m) => (pl[m] !== undefined && pl[m] !== null ? pl[m] : lt ? lt.values[m] : null);
    const probe = P() && P().probe_success ? P().probe_success["s3.lab-api"] : null;
    const down = probe === 0 || v("availability") === 0;
    const inc = lt && lt.incident;
    const hot = v("cpu_pct") >= 80 || v("ram_pct") >= 80 || v("latency_ms") >= 200;
    const state = down || inc ? "crit" : hot ? "warn" : v("cpu_pct") === null ? "unknown" : "ok";
    return { v, down, inc, hot, state };
  }

  function render() {
    const topo = st.topo, live = st.live;
    if (!topo || !live) return;
    if (st.replay) return; // le rejeu pilote l'affichage
    const prom = topo.prometheus, db = topo.database;

    // lab-api
    const L = labState();
    setState("lab", L.state);
    for (const m of ["cpu_pct", "ram_pct", "latency_ms", "availability"]) {
      const val = L.v(m);
      set(`lab_${m}`, m === "availability" ? (val === null ? "—" : val >= 1 ? "oui" : "non") : metricValue(m, val));
      const bar = valNodes[`labbar_${m}`];
      const frac = val === null ? 0 : m === "latency_ms" ? Math.min(1, val / 300) : m === "availability" ? val : Math.min(1, val / 100);
      bar.setAttribute("width", (62 * frac).toFixed(1));
      bar.setAttribute("class", `c-gauge${(m === "availability" && val === 0) || (m !== "availability" && frac >= 0.8) ? " hot" : frac >= 0.6 && m !== "availability" ? " warm" : ""}`);
    }
    const lt = liveTarget("s3.lab-api");
    if (lt) {
      const pts = lt.series.cpu_pct || [];
      const c = C.lab, x0 = c.x + 18, w = c.w - 36, y0 = c.y + 196, hgt = 52;
      let d = "", pen = false;
      pts.forEach((p, i) => {
        if (p.v === null) { pen = false; return; }
        const x = x0 + (i / Math.max(1, pts.length - 1)) * w, y = y0 - (Math.min(100, p.v) / 100) * hgt;
        d += `${pen ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
        pen = true;
      });
      valNodes.lab_spark.setAttribute("d", d);
      valNodes.lab_spark.setAttribute("class", `c-spark${L.state === "crit" || L.hot ? " hot" : ""}`);
    }
    set("lab_state", L.inc ? `Incident en cours : ${incidentLabel(L.inc.type)}` : L.down ? "La sonde échoue : service injoignable" : L.hot ? "Sous pression, sans incident pour l'instant" : "Répond normalement");

    // scenarios : effet visible maintenant ?
    const effect = L.down ? "arrêt du service" : L.v("cpu_pct") >= 80 ? "CPU saturé" : L.v("ram_pct") >= 75 ? "mémoire saturée" : L.v("latency_ms") >= 200 ? "réseau ralenti" : null;
    setState("scen", effect ? "warn" : "ok");
    set("scen_state", effect ? `Effet visible : ${effect}` : "Aucun effet visible en ce moment");

    // serveurs
    const hosts = { host2: "s3", host1: "s2", host0: "s1" };
    for (const [id, pre] of Object.entries(hosts)) {
      const ts = [...targetsOf("node", `${pre}.host`), ...(P() ? P().targets.filter((t) => t.job === "cadvisor" && (t.target_id || "").startsWith(pre)) : [])];
      const hh = health(ts);
      const pl = promLive(`${pre}.host`), lv = liveTarget(`${pre}.host`);
      const get = (m) => (pl[m] !== undefined ? pl[m] : lv ? lv.values[m] : null);
      setState(id, hh === "up" ? "ok" : hh === "partial" ? "warn" : hh === "down" ? "crit" : "unknown");
      set(`${id}_cpu`, `CPU ${metricValue("cpu_pct", get("cpu_pct"))}`);
      set(`${id}_ram`, `Mém. ${metricValue("ram_pct", get("ram_pct"))}`);
      if (id === "host2") set(`${id}_disk`, `Disque ${metricValue("disk_pct", get("disk_pct"))}`);
      set(`${id}_scr`, ts.length ? `${ts.filter((t) => t.health === "up").length}/${ts.length} capteurs répondent` : "capteurs inconnus");
    }

    // sonde Blackbox
    const probe = prom.probe_success ? prom.probe_success["s3.lab-api"] : null;
    const pms = prom.probe_ms && prom.probe_ms["s3.lab-api"] !== undefined ? ` en ${fmt.num(prom.probe_ms["s3.lab-api"])} ms` : "";
    set("bb_res", probe === null || probe === undefined ? "Sonde lab-api : pas de résultat" : probe >= 1 ? `Sonde : lab-api répond${pms}` : "Sonde : lab-api ne répond pas");

    // prometheus
    const tg = prom.targets || [];
    const up = tg.filter((t) => t.health === "up").length;
    setState("prom", !prom.reachable ? "crit" : up === tg.length ? "ok" : "warn");
    set("prom_targets", prom.reachable ? `${up}/${tg.length}` : "hors ligne");
    set("prom_targets_s", prom.reachable ? "cibles collectées" : prom.error || "");
    set("prom_series", prom.head_series ? `${fmt.num(prom.head_series, 0)} séries` : "—");
    set("prom_rate", prom.samples_per_s ? `${fmt.num(prom.samples_per_s, 0)} mesures par seconde` : "");
    const m4rules = (prom.rules || []).filter((r) => r.group === "aiops-incidents");
    const firing = m4rules.filter((r) => r.state === "firing");
    set("prom_rules", m4rules.length ? `${m4rules.length} règles M4${firing.length ? ` · ${firing.length} en alerte` : ", aucune en alerte"}` : "règles M4 absentes");

    // etl
    const fAge = ageS(db.last_feature);
    const etlT = targetsOf("etl");
    setState("etl", fAge === null ? "unknown" : fAge <= 150 && prom.etl_stale !== 1 ? "ok" : fAge <= 300 ? "warn" : "crit");
    set("etl_last", db.last_feature ? `dernière fenêtre ${fmt.time(ms(db.last_feature))}` : "aucune fenêtre");
    set("etl_lag", prom.etl_cursor_age_s !== null && prom.etl_cursor_age_s !== undefined ? `curseur à ${fmt.dur(prom.etl_cursor_age_s)}${etlT.length ? (health(etlT) === "up" ? ", métriques lues" : ", métriques injoignables") : ""}` : "");

    // postgres
    setState("pg", db.reachable ? "ok" : "crit");
    set("slab_features_v", db.features_last_hour !== null ? `${fmt.num(db.features_last_hour, 0)} dans l'heure` : "—");
    set("slab_features_t", db.features_7d !== null ? `${fmt.num(db.features_7d, 0)} sur 7 j` : "");
    set("slab_results_v", db.results_last_hour !== null ? `${fmt.num(db.results_last_hour, 0)} dans l'heure` : "—");
    set("slab_results_t", db.results_7d ? `${fmt.num(db.results_7d, 0)} sur 7 j` : "aucun pour l'instant");
    set("slab_incidents_v", db.incidents_active !== null ? (db.incidents_active ? `${db.incidents_active} en cours` : "aucun en cours") : "—");
    set("slab_incidents_t", db.incidents_7d !== null ? `${db.incidents_7d} sur 7 j` : "");
    set("slab_notifications_v", db.notifications_24h !== null ? `${db.notifications_24h} sur 24 h` : "—");
    set("slab_notifications_t", db.last_notification ? `dernière ${fmt.time(ms(db.last_notification))}` : "");

    // ML
    const rAge = ageS(db.last_result);
    setState("ml", db.last_result === null ? "idle" : rAge <= 150 ? "ok" : rAge <= 300 ? "warn" : "crit");
    set("ml_state", db.last_result === null ? "En attente du déploiement : aucun résultat en base" : `Dernière fenêtre analysée ${fmt.time(ms(db.last_result))} (${fmt.ago(rAge)})`);
    const methods = new Set();
    for (const t of live.targets) for (const d of [...t.ml, ...(t.ml_global ? [t.ml_global] : [])]) if (d.method && d.decision !== "missing") methods.add(d.method);
    for (const k of ["static", "mad", "isolation_forest"]) valNodes[`chip_${k}`].setAttribute("class", `c-chip${methods.has(k) ? " on" : ""}`);
    valNodes.chip_forecast.setAttribute("class", `c-chip${db.results_last_hour ? " on" : ""}`);

    // worker
    const wAge = ageS(db.worker_cursor);
    setState("worker", wAge === null ? "unknown" : wAge <= 240 ? "ok" : wAge <= 420 ? "warn" : "crit");
    set("w_cursor", db.worker_cursor ? `a jugé ${fmt.time(ms(db.worker_cursor))}` : "pas encore démarré");
    set("w_inc", db.incidents_active ? `${db.incidents_active} incident${db.incidents_active > 1 ? "s" : ""} suivi${db.incidents_active > 1 ? "s" : ""}` : "aucun incident ouvert");

    // alertmanager
    const am = topo.alertmanager;
    setState("am", !am.reachable ? "crit" : "ok");
    set("am_alerts", !am.reachable ? "injoignable" : am.active_alerts ? `${am.active_alerts} alerte${am.active_alerts > 1 ? "s" : ""} active${am.active_alerts > 1 ? "s" : ""}` : "aucune alerte");
    set("am_names", am.reachable && am.started_at ? `démarré ${fmt.ago(ageS(am.started_at))}` : "");

    // api
    const apiT = targetsOf("aiops-api");
    setState("api", health(apiT) === "down" ? "crit" : "ok");
    set("api_state", "répond");
    set("api_scr", apiT.length ? (health(apiT) === "up" ? "lue par Prometheus" : "Prometheus ne la lit plus") : "");

    // grafana, interface
    const gr = topo.grafana;
    setState("grafana", !gr.reachable ? (gr.error && gr.error.includes("configure") ? "unknown" : "crit") : gr.database_ok ? "ok" : "warn");
    set("graf_state", gr.reachable ? "répond" : "injoignable");
    set("graf_v", gr.version ? `version ${gr.version}` : "");
    setState("ui", "ok");
    set("ui_state", `actualisée ${fmt.time(serverNow())}`);

    // chemins : panne visible, modèle absent
    const setEdge = (id, cls) => { const p = edgeEls[id].path; p.classList.toggle("down", cls === "down"); p.classList.toggle("idle", cls === "idle"); };
    setEdge("scr_lab", health(targetsOf("app")) === "down" ? "down" : "");
    setEdge("probe", probe === 0 ? "down" : "");
    setEdge("pg_ml", db.last_result === null ? "idle" : "");
    setEdge("ml_pg", db.last_result === null ? "idle" : "");
    setEdge("rule_am", firing.length ? "" : "idle");
    setEdge("am_api", am.active_alerts ? "" : "idle");

    renderBanner(L);
    if (st.selected) fillInspector(st.selected);
  }

  function renderBanner(L) {
    const live = st.live, topo = st.topo;
    const incs = live.targets.filter((t) => t.incident);
    let cls = "ok", strong = "Tout le pipeline est à jour", rest = "chaque signal affiché est une vraie collecte ou écriture.";
    if (incs.length) {
      const t = incs[0], inc = t.incident;
      // seul l'état calculé par l'API fait foi : « reçue » uniquement si une notification est attestée
      const note = { received: `notification reçue à ${inc.notified_at ? fmt.time(ms(inc.notified_at)) : "—"}`,
        pending: "notification attendue (délai normal 3 min)", late: "aucune notification après 3 min : à vérifier" }[inc.notification] || "état de notification inconnu";
      cls = "crit";
      strong = `${incidentLabel(inc.type)} sur ${targetLabel(t)}`;
      const reopened = inc.last_opened_at && ms(inc.last_opened_at) > ms(inc.opened_at);
      rest = `${reopened ? `rouvert à ${fmt.time(ms(inc.last_opened_at))}` : `ouvert à ${fmt.time(ms(inc.opened_at))}`} · ${note}${incs.length > 1 ? ` · ${incs.length - 1} autre(s)` : ""}`;
    } else if (!topo.prometheus.reachable) {
      cls = "warn"; strong = "Prometheus ne répond pas à l'API"; rest = "Les états affichés viennent seulement de la base.";
    } else if (topo.database.last_result === null) {
      cls = "warn"; strong = "Le modèle n'est pas encore déployé"; rest = "Collecte, base et chaîne d'alerte fonctionnent ; les décisions ML restent « inconnues », jamais « normales ».";
    } else if (L.hot) {
      cls = "warn"; strong = "lab-api est sous pression"; rest = "Le worker attend la confirmation du modèle avant d'ouvrir un incident.";
    }
    banner.className = `banner ${cls}`;
    banner.replaceChildren(h("i", { class: "b-led" }), h("div", { title: `${strong} — ${rest}` }, h("strong", { text: strong }), " — ", rest));
  }

  // ---------------------------------------------------------------- signaux
  const reduce = reducedMotion();
  function edgeLen(id) {
    const e = edgeEls[id];
    if (!e.len) e.len = e.path.getTotalLength();
    return e.len;
  }
  function launch(id, opts = {}) {
    if (reduce || document.hidden || st.particles.length > 140) { flashEdge(id); if (opts.then) setTimeout(opts.then, 300); return; }
    const k = edgeEls[id].k;
    const dot = s("circle", { class: `particle k-${k}`, r: opts.r || (k === "metric" ? 3 : 4.5) });
    gParticles.append(dot);
    st.particles.push({ id, dot, t0: performance.now(), dur: opts.dur || Math.max(700, edgeLen(id) * 2.6), then: opts.then });
  }
  function chain(ids, opts = {}) {
    if (!ids.length) { if (opts.end) opts.end(); return; }
    launch(ids[0], { ...opts, then: () => { if (opts.each) opts.each(ids[0]); chain(ids.slice(1), opts); } });
  }
  function flashEdge(id) {
    const p = edgeEls[id].path;
    p.classList.add("lit");
    setTimeout(() => p.classList.remove("lit"), 600);
  }
  function pulseSlab(id, kind) {
    const r = valNodes[`slab_${id}`];
    if (!r) return;
    r.classList.remove("pulse-data", "pulse-ml", "pulse-alert");
    void r.getBBox();
    r.classList.add(`pulse-${kind}`);
  }
  function frame(now) {
    st.raf = requestAnimationFrame(frame);
    if (root.hidden) return;
    // collectes Prometheus au rythme réel de chaque cible
    if (!st.replay && P() && P().reachable) {
      const t = serverNow();
      for (const tg of P().targets) {
        if (tg.health !== "up" || !tg.last_scrape || !tg.interval_s) continue;
        const key = `${tg.job}|${tg.instance}`;
        let next = st.scrapeNext.get(key);
        const iv = tg.interval_s * 1000, last = ms(tg.last_scrape);
        if (next === undefined || next < last) next = last + Math.ceil((t - last) / iv) * iv;
        if (t >= next) {
          const e = edgeForTarget(tg);
          if (Array.isArray(e)) chain(e); else if (e) launch(e);
          next += iv;
        }
        st.scrapeNext.set(key, next);
      }
    }
    // déplacement
    for (let i = st.particles.length - 1; i >= 0; i--) {
      const p = st.particles[i];
      const f = Math.min(1, (now - p.t0) / p.dur);
      const ease = f < 0.5 ? 2 * f * f : 1 - Math.pow(-2 * f + 2, 2) / 2;
      const pt = edgeEls[p.id].path.getPointAtLength(ease * edgeLen(p.id));
      p.dot.setAttribute("cx", pt.x);
      p.dot.setAttribute("cy", pt.y);
      if (f >= 1) { p.dot.remove(); st.particles.splice(i, 1); if (p.then) p.then(); }
    }
  }
  st.raf = requestAnimationFrame(frame);

  // événements réels de la base -> signaux sur le bon chemin
  function diffEvents(prev, cur) {
    if (!prev || st.replay) return;
    const a = prev.database, b = cur.database;
    if (b.last_feature && b.last_feature !== a.last_feature) {
      ctx.cycleHit("data");
      chain(["query_etl", "etl_pg"], { each: (id) => id === "etl_pg" && pulseSlab("features", "data") });
    }
    if (b.last_result && b.last_result !== a.last_result) {
      ctx.cycleHit("ml");
      chain(["pg_ml", "ml_pg"], { each: (id) => id === "ml_pg" && pulseSlab("results", "ml") });
    }
    if (b.worker_cursor && b.worker_cursor !== a.worker_cursor) {
      ctx.cycleHit("alert");
      chain(["pg_worker", "worker_pg"], { each: (id) => id === "worker_pg" && pulseSlab("incidents", "alert") });
    }
    if (b.last_notification && b.last_notification !== a.last_notification) {
      chain(["rule_am", "am_api", "api_pg"], { each: (id) => id === "api_pg" && pulseSlab("notifications", "alert") });
    }
  }
  // tant qu'une règle est en alerte : un signal d'alerte toutes les 5 s (rythme de rafraîchissement)
  function alertPulse() {
    const prom = P();
    if (!st.replay && prom && (prom.rules || []).some((r) => r.group === "aiops-incidents" && r.state === "firing")) launch("rule_am", { dur: 1600 });
  }

  // ---------------------------------------------------------------- inspecteur
  function select(id) {
    if (st.tour >= 0) return;
    for (const g of Object.values(compEls)) g.classList.remove("selected");
    st.selected = id;
    if (!id) { inspector.hidden = true; return; }
    compEls[id].classList.add("selected");
    inspector.hidden = false;
    fillInspector(id);
  }
  function fillInspector(id) {
    const c = C[id], info = INFO[id];
    const state = compEls[id].dataset.state || "unknown";
    const stateTxt = { ok: "Fonctionne", warn: "À surveiller", crit: "En panne ou en alerte", unknown: "État inconnu", idle: "Pas encore déployé" }[state];
    inspector.replaceChildren(
      h("button", { class: "btn i-close", type: "button", "aria-label": "Fermer", onclick: () => select(null) }, svgIcon("M6 6l12 12M18 6L6 18")),
      h("div", { class: "i-owner", text: `${c.owner === "M1" ? "Infrastructure (M1)" : c.owner === "M2" ? "Données (M2)" : c.owner === "M3" ? "Machine learning (M3)" : "Incidents et visualisation (M4)"}` }),
      h("h2", { text: c.name }),
      h("div", { class: `i-state ${state}` }, h("i"), stateTxt),
      h("p", { text: info.what }),
      h("h3", { text: "Chaque minute" }),
      h("p", { text: info.minute }),
      h("h3", { text: "Maintenant" }),
      h("dl", { class: "facts" }, facts(id).flatMap(([k, v]) => [h("dt", { text: k }), h("dd", { text: v })])),
    );
  }
  function facts(id) {
    const topo = st.topo, db = topo ? topo.database : {}, prom = topo ? topo.prometheus : {};
    const L = st.live ? labState() : null;
    switch (id) {
      case "lab": return L ? [["CPU (% de sa limite)", metricValue("cpu_pct", L.v("cpu_pct"))], ["Mémoire (% de sa limite)", metricValue("ram_pct", L.v("ram_pct"))], ["Temps de réponse", metricValue("latency_ms", L.v("latency_ms"))], ["Sonde", L.down ? "échec" : "réussie"], ["Incident", L.inc ? incidentLabel(L.inc.type) : "aucun"]] : [];
      case "prom": return [["Cibles", `${(prom.targets || []).filter((t) => t.health === "up").length} sur ${(prom.targets || []).length} répondent`],
        ["Sonde de lab-api", prom.probe_success && prom.probe_success["s3.lab-api"] === 1 ? `réussie${prom.probe_ms && prom.probe_ms["s3.lab-api"] !== undefined ? `, ${fmt.num(prom.probe_ms["s3.lab-api"])} ms` : ""}` : "en échec ou absente"], ["Séries en mémoire", fmt.num(prom.head_series, 0)], ["Mesures par seconde", fmt.num(prom.samples_per_s, 0)],
        ...(prom.rules || []).filter((r) => r.group === "aiops-incidents").map((r) => [r.name, r.state === "firing" ? "en alerte" : r.state === "pending" ? "en attente" : "au repos"])];
      case "etl": return [["Dernière fenêtre", db.last_feature ? fmt.timeS(ms(db.last_feature)) : "—"], ["Âge du curseur", fmt.dur(prom.etl_cursor_age_s)], ["Fenêtres dans l'heure", fmt.num(db.features_last_hour, 0)]];
      case "pg": return [["Mesures (7 j)", fmt.num(db.features_7d, 0)], ["Résultats ML (7 j)", fmt.num(db.results_7d, 0)], ["Incidents (7 j)", fmt.num(db.incidents_7d, 0)], ["Notifications (24 h)", fmt.num(db.notifications_24h, 0)]];
      case "ml": return [["Dernière fenêtre analysée", db.last_result ? fmt.timeS(ms(db.last_result)) : "aucune"], ["Résultats dans l'heure", fmt.num(db.results_last_hour, 0)],
        ...(st.live ? st.live.targets.flatMap((t) => [
          [`${targetLabel(t)} · par métrique`, t.ml.filter((d) => d.decision === "anomaly").length ? `anomalie : ${t.ml.filter((d) => d.decision === "anomaly").map((d) => METRICS_NAME(d.metric)).join(", ")}` : t.ml.some((d) => d.decision === "normal") ? "normal" : "pas de décision"],
          ...(t.ml_global ? [[`${targetLabel(t)} · comportement global`, t.ml_global.decision === "anomaly" ? "anormal (Isolation Forest)" : t.ml_global.decision === "normal" ? "normal (Isolation Forest)" : "pas de décision"]] : [])]) : [])];
      case "worker": return [["Dernière minute jugée", db.worker_cursor ? fmt.timeS(ms(db.worker_cursor)) : "—"], ["Incidents en cours", fmt.num(db.incidents_active, 0)], ["Incidents (7 j)", fmt.num(db.incidents_7d, 0)]];
      case "am": return [["Joignable", topo.alertmanager.reachable ? "oui" : "non"], ["Alertes actives", fmt.num(topo.alertmanager.active_alerts, 0)], ["Alertes", topo.alertmanager.alert_names.join(", ") || "—"]];
      case "api": return [["Lue par Prometheus", health(targetsOf("aiops-api")) === "up" ? "oui" : "non"], ["Notifications (24 h)", fmt.num(db.notifications_24h, 0)], ["Dernière notification", db.last_notification ? fmt.timeS(ms(db.last_notification)) : "—"]];
      case "grafana": return [["Joignable", topo.grafana.reachable ? "oui" : "non"], ["Version", topo.grafana.version || "—"], ["Accès à sa base", topo.grafana.database_ok ? "oui" : "—"]];
      case "host2": case "host1": case "host0": {
        const pre = { host2: "s3", host1: "s2", host0: "s1" }[id];
        const lv = st.live.targets.find((t) => t.target_id === `${pre}.host`);
        return lv ? [["CPU", metricValue("cpu_pct", lv.values.cpu_pct)], ["Mémoire", metricValue("ram_pct", lv.values.ram_pct)], ["Disque", metricValue("disk_pct", lv.values.disk_pct)], ["Trafic entrant", metricValue("net_rx_bps", lv.values.net_rx_bps)]] : [];
      }
      default: return [["Actualisée", fmt.timeS(serverNow())]];
    }
  }

  // ---------------------------------------------------------------- visite guidée
  function startTour() { select(null); st.tour = 0; tourGo(0); }
  function endTour() {
    st.tour = -1;
    svg.classList.remove("dim");
    for (const g of Object.values(compEls)) g.classList.remove("focus-on");
    for (const e of Object.values(edgeEls)) e.path.classList.remove("focus-on", "lit");
    tourCard.hidden = true;
    tourBtn.focus();
  }
  function tourGo(i) {
    if (i < 0) return;
    if (i >= TOUR.length) { endTour(); return; }
    st.tour = i;
    const step = TOUR[i];
    svg.classList.add("dim");
    for (const [id, g] of Object.entries(compEls)) g.classList.toggle("focus-on", step.on.includes(id));
    for (const [id, e] of Object.entries(edgeEls)) { const on = step.edges.includes(id); e.path.classList.toggle("focus-on", on); e.path.classList.toggle("lit", on); }
    for (const id of step.edges) launch(id, { dur: 1400 });
    tourCard.hidden = false;
    tourCard.replaceChildren(
      h("div", { class: "t-step", text: `Étape ${i + 1} sur ${TOUR.length}` }),
      h("h3", { text: step.title }),
      h("p", { text: step.text }),
      h("div", { class: "t-nav" },
        h("button", { class: "btn", type: "button", onclick: () => endTour() }, "Quitter"),
        h("div", { class: "t-dots" }, TOUR.map((_, k) => h("i", { class: k === i ? "on" : "" }))),
        h("div", { class: "t-move" },
          i > 0 ? h("button", { class: "btn", type: "button", onclick: () => tourGo(i - 1) }, "Précédent") : null,
          h("button", { class: "btn primary", type: "button", onclick: () => tourGo(i + 1) }, i === TOUR.length - 1 ? "Terminer" : "Suivant"))));
    // la carte occupe toujours l'espace libre sous le laboratoire : elle ne cache aucun composant
    const box = svg.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
    const k = Math.min(box.width / VB.w, box.height / VB.h);
    const ox = box.left - wr.left + (box.width - VB.w * k) / 2, oy = box.top - wr.top + (box.height - VB.h * k) / 2;
    const x = Math.max(12, ox + 20 * k), y = Math.max(70, Math.min(oy + 640 * k, wr.height - 290));
    tourCard.style.width = `${Math.max(390, Math.min(440, 420 * k))}px`;
    tourCard.style.left = `${x}px`;
    tourCard.style.top = `${y}px`;
    tourCard.querySelector(".btn.primary").focus();
  }

  // ---------------------------------------------------------------- rejeu d'un épisode
  // Le plan passe en mode « scène » : les valeurs en direct sont masquées et chaque composant
  // n'affiche que ce qu'il a fait pendant la panne, à l'heure réelle où il l'a fait.
  const TARGET_COMP = { "s3.lab-api": "lab", "s3.host": "host2", "s2.host": "host1", "s1.host": "host0" };
  function say(id, line1, line2) { set(`rp_${id}`, line1 || ""); set(`rp2_${id}`, line2 || ""); compEls[id].classList.toggle("active", Boolean(line1)); }
  function replay(ep, target) {
    stopReplay(false);
    select(null);
    if (st.tour >= 0) endTour();
    const at = (iso) => ms(iso);
    const tc = TARGET_COMP[ep.target_id] || "lab";
    const main = ep.metrics.find((m) => m.metric === ep.kind) || ep.metrics[0];
    const scrapeEdge = { lab: "scr_lab", host2: "scr_host2", host1: "scr_host1", host0: "scr_host0" }[tc];
    const inc = ep.incident;
    const steps = [];
    steps.push({ t: at(ep.start), title: "Écart observé", run: () => {
      setState(tc, "crit");
      say(tc, main ? `${METRICS_NAME(main.metric)} : ${metricValue(main.metric, main.peak)}` : "écart de mesure",
        main && main.baseline !== null ? `habituellement ${metricValue(main.metric, main.baseline)}` : "");
      say("prom", `${fmt.time(at(ep.start))} : écart collecté`, "à la collecte suivante (15 s)");
      chain(ep.kind === "availability" ? ["probe"] : [scrapeEdge]);
    } });
    steps.push({ t: at(ep.start) + 18000, title: "Fenêtre écrite", run: () => {
      setState("etl", "ok");
      say("etl", `${fmt.time(at(ep.start))} : fenêtre écrite`, "18 s après la fin de la minute");
      say("pg", "Fenêtre de la panne enregistrée", "");
      chain(["query_etl", "etl_pg"], { each: (id) => id === "etl_pg" && pulseSlab("features", "data") });
    } });
    steps.push(ep.ml ? { t: at(ep.ml.first_at) + 30000, title: "Détection du modèle", run: () => {
      setState("ml", "warn");
      say("ml", `${fmt.time(at(ep.ml.first_at))} : anomalie (${METHOD[ep.ml.method] || ep.ml.method})`, `${ep.ml.minutes} minute(s) jugée(s) anormale(s)`);
      say("pg", "Résultat du modèle enregistré", "");
      chain(["pg_ml", "ml_pg"], { each: (id) => id === "ml_pg" && pulseSlab("results", "ml") });
    } } : { t: null, title: "Détection du modèle", skip: true, text: "aucune décision" });
    steps.push(inc ? { t: at(inc.opened_at) + 40000, title: "Incident ouvert", run: () => {
      setState("worker", "crit");
      say("worker", `${fmt.time(at(inc.opened_at))} : incident ouvert`, incidentLabel(inc.type));
      say("pg", "Incident enregistré", "");
      chain(["pg_worker", "worker_pg"], { each: (id) => id === "worker_pg" && pulseSlab("incidents", "alert") });
    } } : { t: null, title: "Incident ouvert", skip: true, text: "aucun incident" });
    steps.push(inc && inc.notified_at ? { t: at(inc.notified_at), title: "Notification", run: () => {
      setState("am", "warn");
      say("api", "publie l'incident actif", `${fmt.timeS(at(inc.notified_at))} : reçu enregistré`);
      say("am", "alerte reçue, regroupée", "envoyée au webhook");
      say("pg", "Notification enregistrée", "");
      chain(["api_scrape", "rule_am", "am_api", "api_pg"], { each: (id) => id === "api_pg" && pulseSlab("notifications", "alert") });
    } } : { t: null, title: "Notification", skip: true, text: "aucune" });
    steps.push(inc && inc.resolved_at ? { t: at(inc.resolved_at), title: "Résolution", run: () => {
      setState(tc, "ok"); setState("worker", "ok"); setState("am", "ok"); if (ep.ml) setState("ml", "ok");
      say(tc, "Retour à la normale", "");
      say("worker", `${fmt.time(at(inc.resolved_at))} : incident résolu`, `après ${fmt.dur((at(inc.resolved_at) - at(inc.opened_at)) / 1000)}`);
    } } : { t: null, title: "Résolution", skip: true, text: inc ? "toujours ouvert" : "—" });
    st.replay = { ep, target, steps, i: -1, timer: 0 };
    svg.classList.add("replaying");
    replayBar.hidden = false;
    banner.hidden = true;
    legend.hidden = true;
    actions.hidden = true;
    for (const id of Object.keys(compEls)) { setState(id, "ok"); say(id, "", ""); }
    setState("ml", ep.ml ? "ok" : "idle");
    nextStep();
  }
  function drawReplayBar() {
    const r = st.replay;
    replayBar.replaceChildren(
      h("div", { class: "r-title" }, h("b", { text: "Rejeu" }), h("span", { text: `${fmt.dateTime(ms(r.ep.start))} UTC` })),
      h("div", { class: "replay-steps" }, r.steps.map((stp, k) => h("div", { class: `${k <= r.i && !stp.skip ? "done" : ""}${stp.skip ? " skip" : ""}${k === r.i ? " now" : ""}` },
        h("b", { text: stp.title }),
        stp.skip ? stp.text : stp.t ? `${fmt.timeS(stp.t)}${k > 0 && r.steps[0].t ? ` · +${fmt.dur((stp.t - r.steps[0].t) / 1000)}` : ""}` : ""))),
      h("div", { class: "r-actions" },
        h("button", { class: "btn", type: "button", onclick: () => replay(r.ep, r.target) }, "Rejouer"),
        h("button", { class: "btn primary", type: "button", onclick: () => stopReplay(true) }, "Revenir au direct")));
  }
  function nextStep() {
    const r = st.replay;
    if (!r) return;
    r.i += 1;
    if (r.i >= r.steps.length) { r.i = r.steps.length - 1; drawReplayBar(); return; }
    const stp = r.steps[r.i];
    if (!stp.skip && stp.run) stp.run();
    drawReplayBar();
    r.timer = setTimeout(nextStep, stp.skip ? 700 : 2800);
  }
  function stopReplay(redraw) {
    if (st.replay) clearTimeout(st.replay.timer);
    st.replay = null;
    svg.classList.remove("replaying");
    replayBar.hidden = true;
    banner.hidden = false;
    legend.hidden = false;
    actions.hidden = false;
    for (const id of Object.keys(compEls)) say(id, "", "");
    if (redraw) render();
  }

  function svgIcon(d) { const x = s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }); x.append(s("path", { d })); return x; }

  return {
    update(topo, live) {
      const prev = st.topo;
      st.topo = topo;
      st.live = live;
      diffEvents(prev, topo);
      render();
      alertPulse();
    },
    replay(ep, target) { replay(ep, target); },
    onShow() { hideTip(); render(); },
  };
}
