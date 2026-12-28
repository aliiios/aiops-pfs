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

---

## Realisation v1 (28/12/2026) : ecart plan / construit

| Ecran | Prevu (maquette) | Construit | Remarque |
|---|---|---|---|
| 1 Vue globale | Etat des serveurs, CPU / RAM / disque, reseau | oui (Prometheus) | 32 coeurs / ~125 Go : au repos les valeurs sont basses, c'est explique en tete du tableau |
| 1 Vue globale | Incidents ouverts (grand chiffre) | oui | meme garde que le tableau Incidents : UNKNOWN si le ML n'est pas frais, jamais un 0 sans preuve |
| 1 Vue globale | Derniers incidents (table) | oui | 10 plus recents, avec gravite et duree |
| 1 Vue globale | (ajout) application de lab | etat, erreurs, latence, CPU/RAM actuels + **courbe CPU/RAM en % de sa limite** | c'est la que les scenarios de pression se voient (100 % de 1 CPU) |
| 2 Detail serveur | CPU, RAM, reseau | oui | |
| 2 Detail serveur | Score d'anomalie + seuil | **frise de decision** par minute et par metrique | les scores des 3 methodes n'ont pas la meme echelle ; la frise montre la decision retenue avec la **meme regle que le worker** (isolation_forest, puis mad, puis static ; gris = aucun resultat valide). Les scores bruts par methode restent dans l'Ecran 3 |
| 2 Detail serveur | Disque reel vs prevu +5 min | oui | prevision du modele M3 (methode retenue : linear puis persistence) + tendance simple Prometheus, distinguees dans la legende |
| 2 Detail serveur | (ajout) incidents de ce serveur | table | serveur et applications qu'il heberge |
| 3 Incidents | Frise temporelle | oui | une ligne par cible et type, rouge = incident actif |
| 3 Incidents | Table des incidents | oui (actifs + historique) | avec gravite |
| 3 Incidents | (ajout) compteurs, fraicheur ML, scores par methode, previsions, qualite | oui | |

Navigation : chaque tableau a des liens vers les deux autres (la periode choisie est conservee).

Verification :
- `tests/api/test_dashboards.py` : chaque requete SQL est executee avec le role `aiops_grafana` sur des donnees connues (priorite des methodes, minutes actives de la frise, compteurs gardes, injection dans les variables) ; panneaux du plan presents, aucun chevauchement, aucun texte perime ;
- `dashboards/grafana-check.sh` sur node0 : chaque requete de chaque tableau est executee par le **vrai** Grafana (`/api/ds/query`), en lecture seule.

Limite : Grafana lit les courbes brutes dans Prometheus (7 jours). L'historique complet est dans `features` (M2), mais la vue autorisee a Grafana (`v_target_health`) ne donne que le dernier etat : une vue d'historique serait a decider avec M2.
