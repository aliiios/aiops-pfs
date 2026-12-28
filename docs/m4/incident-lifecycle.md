# Cycle de vie des incidents — v1 (M4)

> Statut : **implémenté** dans `api/src/aiops_api/services/incident_lifecycle.py` (PR #39), corrigé après relecture M1.
> Auteur : M4 (Backend, Alerting & Visualization).

## 1. Définitions

- **Incident** : un épisode de comportement anormal (ou de risque prévu) sur une cible, enregistré dans la table `incidents`. Il n'est jamais supprimé : il reste dans l'historique.
- **Clé d'épisode** : `(target_id, type)`. Deux résultats anormaux avec la même clé appartiennent au **même** incident. Un type différent sur la même cible = un **autre** incident.
  - Format réel de `type` : `<kind>:<métrique>` du résultat ML, ex. `anomaly:cpu_pct`, `anomaly:ram_pct`, `forecast:disk_pct` ; et `availability` (sonde HTTP).
- **Fenêtre** : une période de 60 s produite par l'ETL (M2), analysée par le ML (M3).
- **Résultat normal** : résultat ML avec `quality = valid` et score sous le seuil (ou prévision sous le seuil).
- **Résultat anormal** : résultat ML avec `quality = valid` et score au-dessus du seuil (ou prévision qui dépasse le seuil dans l'horizon).
- **Donnée absente / périmée** : `quality = missing`, ou aucun résultat récent depuis plus de 120 s.

## 2. Les états

| État | Signification | Voyant |
|---|---|---|
| `open` | Un problème est en cours. | Allumé |
| `unknown` | Un incident était ouvert, mais on ne reçoit plus de données fiables. On ne sait pas. | Clignotant |
| `resolved` | Le problème est terminé, **avec preuve** (fenêtres normales + sonde saine). | Éteint |

## 3. Paramètres (configurables, sans changer le code)

| Paramètre | Valeur proposée | Rôle |
|---|---|---|
| `RESOLVE_WINDOWS` | 3 | Nombre de fenêtres normales **distinctes et consécutives** pour résoudre (hystérésis). Valeur à confirmer en équipe (2 dans le plan). |
| `WINDOW` | 60 s | Deux fenêtres normales ne sont consécutives que si elles sont séparées d'exactement 60 s. |
| `COOLDOWN` | 10 min | Délai après résolution pendant lequel une rechute rouvre le **même** incident. |
| `FLAP_THRESHOLD` | 3 | Nombre de réouvertures qui marque l'incident comme **instable** (flapping). |
| `AVAILABILITY_OPEN_WINDOWS` | 3 | Nombre de **minutes consécutives** où la sonde HTTP est en échec avant d'ouvrir (ou de rouvrir) un incident `availability` (debounce). Une minute est en échec si au moins une sonde Blackbox de la minute a échoué. |
| `PROBE_INTERVAL` | 15 s | Intervalle de la sonde HTTP (Blackbox, M1) : 4 sondes par minute, 3 au minimum pour conclure. |
| `STALE_AFTER` | 120 s | Au-delà, l'absence de résultat est traitée comme une donnée absente. |

Contrainte : délai cible début de panne → alerte visible **≤ 120 s** (objectif à mesurer, p.18 du plan).

## 4. Table des transitions

| # | État actuel | Événement observé | Nouvel état | Action en base |
|---|---|---|---|---|
| 1 | aucun incident | résultat anormal (valid) | `open` | Créer l'incident : `opened_at`, `type`, `severity`, `reason`, `result_id`. Compteur normal = 0. |
| 2 | `open` | résultat anormal, même clé | `open` | Pas de nouvel incident. Mettre à jour `updated_at`. Compteur normal = 0. |
| 3 | `open` | résultat anormal, **autre type** | `open` (inchangé) | Créer un **second** incident séparé (autre clé). |
| 4 | `open` | donnée absente / périmée | `unknown` | `updated_at`, `reason = stale_data`. Compteur normal = 0. **Ne jamais fermer.** |
| 5 | `unknown` | donnée encore absente | `unknown` | `updated_at`. |
| 6 | `unknown` | résultat anormal (valid) | `open` | `updated_at`, `reason` mise à jour. Compteur normal = 0. |
| 7 | `open` ou `unknown` | résultat normal (valid) **et** sonde `ok` ou `not_applicable` | inchangé | Compteur + 1 si la fenêtre suit **directement** la précédente fenêtre comptée, sinon compteur = 1. |
| 8 | `open` ou `unknown` | compteur = `RESOLVE_WINDOWS` | `resolved` | `resolved_at`, `reason = recovered`. |
| 9 | `open` ou `unknown` | résultat normal **mais** sonde `failed` ou `unknown` | inchangé | **Compteur = 0** (règle stricte) : la fenêtre n'est pas une preuve de rétablissement. La résolution exige `RESOLVE_WINDOWS` fenêtres consécutives normales **avec** sonde saine. |
| 14 | n'importe lequel | fenêtre **déjà traitée** (même timestamp) | inchangé | Ignorée (dédoublonnage). Une fenêtre plus ancienne est refusée. |
| 10 | `resolved` | résultat anormal **pendant** `COOLDOWN` | `open` | Rouvrir le **même** incident : `resolved_at = NULL`, `reopen_count + 1`. |
| 11 | `open` (rouvert) | `reopen_count` ≥ `FLAP_THRESHOLD` | `open` | Marquer l'incident comme **instable** (flapping). Voir question ouverte 2. |
| 12 | `resolved` | résultat anormal **après** `COOLDOWN` | — | Créer un **nouvel** incident (règle 1). |
| 13 | aucun incident (ou résolu) | application : sonde HTTP en échec `AVAILABILITY_OPEN_WINDOWS` minutes de suite | `open` | Créer (ou rouvrir pendant `COOLDOWN`) un incident `type = availability`, `opened_at` = 3e minute en échec. Ensuite : échec → reste `open` ; sonde `unknown` → `unknown` (jamais résolu sans preuve) ; `RESOLVE_WINDOWS` minutes saines consécutives → `resolved`. Jamais pour un hôte (`*.host`). |

**Pourquoi la règle stricte (9) et la règle 13 codée** : le test de bout en bout (vrai moteur ML de
M3 → worker → API → Grafana, sonde Blackbox simulée) a montré qu'avec l'ancienne règle un incident
d'application était résolu dès la **première** minute de sonde saine, même si la sonde avait échoué
pendant les minutes « normales » précédentes. Décision M4 : chaque minute de la série doit avoir une
sonde saine. La règle 13 était documentée mais pas codée : elle l'est désormais.

**Quelles applications sont surveillées (règle 13)** : la liste vient de la **configuration**, pas du
ML. À chaque tour, le worker relit les cibles du job Blackbox de Prometheus (`/api/v1/targets`) et les
applications activées du catalogue (`targets` de M2, tout sauf les hôtes), en plus de celles déjà
vues. Ainsi, si le ML est arrêté et que le worker redémarre, l'application reste surveillée
(test `test_restart_during_ml_outage_still_detects_application_down`). Une source en panne est
ignorée et journalisée ; si toutes échouent, la dernière liste connue est gardée.
Délai pendant une panne du ML : le worker attend le ML jusqu'à 3 minutes par fenêtre avant de la
juger. L'incident de disponibilité s'ouvre donc environ 3 minutes plus tard qu'en temps normal,
mais il s'ouvre.

**Sonde demandée pour l'instant de chaque fenêtre** (paramètre `time=W`), jamais « maintenant » :
la décision reste juste après un redémarrage ou un rattrapage, sans compteur à sauvegarder. Chaque
(cible, minute) n'est demandée **qu'une fois** à Prometheus, quel que soit le nombre de types
d'incidents de la cible (cache). Limite connue : une application n'est surveillée qu'après avoir été
vue une fois (résultat ML ou incident chargé au démarrage).

## 5. Sonde HTTP « target-aware »

| Valeur | Signification | Résolution possible ? |
|---|---|---|
| `ok` | sonde Blackbox saine | oui |
| `not_applicable` | la cible n'a pas de sonde HTTP (hôtes `*.host`) | oui |
| `unknown` | sonde attendue mais absente / pas encore branchée | **non** |
| `failed` | sonde en échec | **non** |

**Branchement réel** (`services/blackbox_probe.py`, activé par `PROMETHEUS_URL`) : pour une fenêtre W,
le worker demande à Prometheus
`min_over_time(probe_success{...}[1m]) and count_over_time(probe_success{...}[1m]) >= 3`
**à l'instant W** (la fenêtre elle-même, pas « maintenant » : une fenêtre rattrapée est jugée sur ce qui s'est passé pendant cette fenêtre).

| Réponse de Prometheus | Sonde |
|---|---|
| 1 (toutes les sondes de la minute ont réussi) | `ok` |
| 0 (au moins un échec pendant la minute) | `failed` |
| aucune série, plusieurs séries, erreur, délai dépassé (3 s), Prometheus injoignable | `unknown` |
| moins de 3 sondes dans la minute (4 attendues avec un scrape de 15 s) | `unknown` |

Couverture (review M1) : sans le `count_over_time`, une seule sonde réussie sur 4 suffirait à dire `ok`.

Sans `PROMETHEUS_URL`, `default_probe()` donne `unknown` aux applications : aucune résolution sans preuve.

## 6. Règles de sécurité

1. **Une absence de données n'est jamais une guérison.** Seules des fenêtres **valides** et normales comptent.
2. Une donnée absente au milieu des fenêtres normales **remet le compteur à 0**.
3. **Un seul incident actif** (`open` ou `unknown`) par clé `(target_id, type)`.
4. Un reçu `resolved` d'Alertmanager **ne ferme pas** un incident : la base SQL est la seule source de vérité.
5. Un incident n'est **jamais supprimé**.

## 7. Sélection de la méthode ML (review M1)

Le worker ML (M3, PR #49) écrit **un résultat par méthode** pour la même clé et la même fenêtre. Le choix de la méthode opérationnelle revient à M4 (README `ml/`). Règle implémentée dans `services/method_selection.py` :

| `kind` | Priorité (de la première à la dernière) |
|---|---|
| `anomaly` | `isolation_forest` → `mad` → `static` |
| `forecast` | `linear` → `persistence` |

1. On prend la **première méthode de la liste qui a un résultat exploitable** (`quality = valid` et drapeau non nul) pour la fenêtre.
2. Si cette méthode a plusieurs résultats (plusieurs `model_version`), **`abnormal` l'emporte**.
3. Aucune méthode exploitable → `missing` (jamais `normal`).
4. Une méthode absente de la liste est **ignorée** (avertissement dans le journal).
5. La décision **ne dépend jamais de l'ordre** de réception (tests de permutation).
6. Le `result_id` retenu est tracé dans l'incident et dans l'historique.

Conséquence : tant que M3 n'active que `static` et les prévisions, c'est `static` qui décide ; dès que `isolation_forest` produit des résultats valides, il prend le relais sans changement de code. Les seuils « durs » restent couverts par le chemin d'alerte rapide de M1 (règles Prometheus). La liste est un paramètre du worker (`method_priority`).

## 8. Questions ouvertes (à valider en équipe)

1. **2 ou 3 fenêtres ?** Le plan (p.2, p.8) propose 2 ; l'implémentation utilise 3 par défaut. Paramètre `RESOLVE_WINDOWS`, changement d'une ligne (testé avec 2 et 3). M1 accepte 3 si l'équipe valide l'écart avec le plan.
2. **Sévérité et flapping** : le plan demande une sévérité **stable pendant un épisode** (cohérence Alertmanager). Marquer l'instabilité par un champ (`flapping = true`) plutôt qu'en changeant la sévérité ?
3. **`quality = partial`** : compte-t-elle comme normale, comme absente, ou est-elle ignorée sans remettre le compteur à 0 ?
4. **Historique des transitions** (M2) : proposer une table `incident_events` (`incident_id`, `ts`, `from_state`, `to_state`, `reason`, `result_id`, `run_id`) pour la future RCA. Nécessite l'accord de M2 (changement de schéma via PR).
5. **Champs ajoutés à `incidents`** : `reopen_count`, `flapping` → à valider avec M2.
6. **Sonde HTTP** : confirmer avec M1 l'intervalle Blackbox (15 s) et les cibles sondées ; brancher la vraie sonde à la place de `default_probe`.
7. **Priorité des méthodes** (section 7) : à confirmer avec M3.
