# Maquettes Grafana — v0 (M4)

> Plan des ecrans **avant** construction. Valide par M4 le 19/12/2026 (J2).
> Sources : **Prometheus** (M1, metriques brutes) et **PostgreSQL** (M2/M3/M4, resultats ML et incidents, via vues en lecture seule).
> Regle : une donnee absente ou perimee s'affiche **"No data / UNKNOWN"**, jamais comme un etat sain.

---

## Ecran 1 — Vue globale ("est-ce que tout va bien ?")

```
+--------------------------------------------------------------------------+
|  AIOps — Vue globale                         [Derniere heure v] [Auto 30s]|
+------------------+------------------+------------------+-----------------+
|  node0  [VERT]   |  node1  [VERT]   |  node2  [ROUGE]  | Incidents ouverts|
|  UP              |  UP              |  DOWN            |        2         |
+------------------+------------------+------------------+-----------------+
|  CPU % par serveur (courbes)        |  RAM % par serveur (courbes)       |
|                                     |                                    |
+-------------------------------------+------------------------------------+
|  Disque % par serveur (courbes, ligne de seuil 80 %)                     |
+--------------------------------------------------------------------------+
|  Derniers incidents : serveur | type | gravite | statut | ouvert a       |
+--------------------------------------------------------------------------+
```

| Panneau | Type Grafana | Source |
|---|---|---|
| Etat des serveurs | Stat (vert UP / rouge DOWN) | Prometheus `up` |
| Incidents ouverts | Stat (grand chiffre) | PostgreSQL |
| CPU / RAM / Disque | Time series, une courbe par serveur | Prometheus (recording rules `aiops:*`) |
| Derniers incidents | Table | PostgreSQL |

---

## Ecran 2 — Detail d'un serveur (variable `$target` en haut)

```
+--------------------------------------------------------------------------+
|  AIOps — Detail      Serveur: [node2 v]     [Derniere heure v]           |
+-------------------------------------+------------------------------------+
|  CPU %                              |  RAM %                             |
+-------------------------------------+------------------------------------+
|  Reseau entrant / sortant (B/s)                                          |
+--------------------------------------------------------------------------+
|  Score d'anomalie + ligne du seuil  (zones rouges si is_anomaly = true)  |
+--------------------------------------------------------------------------+
|  Disque : reel  vs  prevu a +5 min  (ligne de seuil 80 %)                |
+--------------------------------------------------------------------------+
```

| Panneau | Type Grafana | Source |
|---|---|---|
| CPU, RAM, reseau | Time series | Prometheus |
| Score d'anomalie | Time series + seuil | PostgreSQL (`analysis_results`, kind = anomaly) |
| Prevision disque | Time series (2 courbes) + seuil | Prometheus (reel) + PostgreSQL (kind = forecast, aligne sur `future_ts`) |

---

## Ecran 3 — Historique des incidents

```
+--------------------------------------------------------------------------+
|  AIOps — Incidents        Statut: [Tous v]   Serveur: [Tous v]           |
+--------------------------------------------------------------------------+
|  Frise : une barre par incident sur l'axe du temps (couleur = statut)    |
+--------------------------------------------------------------------------+
|  Statut | serveur | type | gravite | debut | fin | duree | raison        |
+--------------------------------------------------------------------------+
```

| Panneau | Type Grafana | Source |
|---|---|---|
| Frise temporelle | State timeline | PostgreSQL |
| Liste des incidents | Table | PostgreSQL |

---

## Ordre de construction

1. **Ecran 1 (partie Prometheus)** — possible des maintenant : Prometheus de M1 est operationnel.
2. **Ecran 2 (partie Prometheus)** — idem.
3. Panneaux PostgreSQL (incidents, scores, previsions) — apres la base de M2 (J4).

## Regles "as Code"

- Datasources et dashboards **provisionnes** depuis Git (`dashboards/provisioning/`, `dashboards/dashboards/*.json`).
- Aucun mot de passe dans Git (variables d'environnement).
- Grafana jamais expose sur Internet : acces par **tunnel SSH**.
