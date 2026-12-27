# M2 — ETL operational audit

Date: 2026-12-27
Related issues: #12, #15, #16
Contributor: Andahmou-Mouatassime

## Method

Read-only PostgreSQL queries executed on node-0
through the existing ETL service.

Coverage measured using three previously approved
healthy experimental runs.

Expected windows are complete 60-second intervals
contained within each run.

Coverage is calculated as:

    valid windows / expected windows * 100

## Historical healthy coverage

| Run prefix | Expected | Valid | Partial | Absent | Coverage |
|---|---:|---:|---:|---:|---:|
| 3f24a63d | 59 | 59 | 0 | 0 | 100.00% |
| 91918a28 | 59 | 10 | 0 | 49 | 16.95% |
| ac175b6f | 59 | 59 | 0 | 0 | 100.00% |
| Total | 177 | 128 | 0 | 49 | 72.32% |

Target coverage: at least 95%.

Two of the three historical healthy runs meet the target.

The aggregate historical sample does not meet the target.
The cause of the missing historical windows has not been
established.

The audit does not establish current healthy coverage
or coverage for other targets and profiles.

## Current cursor observation

At approximately 18:52:21 UTC:

| Source | Committed until UTC | Cursor age |
|---|---|---:|
| prometheus | 2026-12-27 18:52:00 | 21.62 s |
| incident_worker | 2026-12-27 18:48:00 | 261.62 s |

The Prometheus cursor is the M2 ETL cursor.

The incident worker cursor belongs to the M4 component
and is not included in the M2 ingestion lag assessment.

These are instantaneous observations, not p95 measurements.

## Limitations

The ingested_at field can be updated by an upsert.
It does not necessarily preserve the original ingestion timestamp.

The p95 ingestion lag target of 90 seconds remains
to be evaluated over a representative healthy period.

The new ETL observability metrics must be validated
against the deployed environment.

No production write, restart or failure injection
was performed during this audit.

## Contrôle S1 après déploiement

La [preuve JSON](evidence/etl-s1-20261227.json) relève la révision
`0c8917a`, les deux HTTP 200 sur 9108, l’alias `etl` sur
`aiops-s1_default` et l’absence de binding hôte. PostgreSQL était healthy
et son démarrage date du 20 décembre. À 19:55–19:56 UTC, 27 → 29 cycles
réussis, 0 erreur, 104 → 112 insertions, curseur 19:54 → 19:56.
En SQL READ ONLY, 40 836 clés distinctes pour 40 836 lignes et aucune
anomalie sur 265 434 valeurs de counts. Chacune des quatre cibles avait
19 fenêtres valides de 19:36 à 19:54 UTC.

### Couverture et délai historiques reproduits à 19:58 UTC

[Requête SQL](evidence/dataset-readonly-20261227.sql) sur `s3.lab-api`.
Une fenêtre attendue est une minute complète à l’intérieur du run.

| Run approuvé | Intervalle UTC du 20 décembre | Valides / attendues | Absentes | p95 du délai SQL (s) |
|---|---|---:|---:|---:|
| `91918a28-1e4d-486e-bd25-9ef64cdaf124` | 16:55:14–17:55:15 | 10/59 | 49 | 3544,89 |
| `ac175b6f-f463-4588-b8a8-1a4f77fde2a8` | 17:55:20–18:55:21 | 59/59 | 0 | 2737,89 |
| `3f24a63d-5e77-46d2-8517-e51d860ca3da` | 18:55:26–19:55:27 | 59/59 | 0 | 41,62 |

Le délai SQL utilise `ingested_at - window_end` sur les lignes présentes.
Le p95 du lag ETL a été calculé à partir de 32 commits de cycle, par rang
`ceil(0,95 × n)` sur les différences `latest_closed - checkpoint_after`,
avec une valeur par checkpoint distinct. Résultat 0 s pour les curseurs
19:29 à 20:00 UTC, zéro cycle en échec et un cycle vide. La période
d’exploitation n’a pas été qualifiée par un run sain. La fraîcheur dépend
de l’heure de lecture et vaut 75,819 s puis 18,232 s dans les deux sondes.

Pour le p95 du critère sain, conserver les échantillons de la jauge lag à
cadence fixe sur des intervalles approuvés, les run IDs et les comptes
attendus/reçus, puis publier la méthode de percentile et les lacunes.

## Suivi de 20:22–20:27 UTC — origine de la lacune et nouvelles mesures

La [requête SQL en lecture seule](evidence/healthy-coverage-readonly-20261227.sql)
rapproche les trois approbations historiques saines des hashes en base.
Les 49 fenêtres du run `91918a28-1e4d-486e-bd25-9ef64cdaf124` forment
un intervalle continu de 16:57 à 17:45 UTC le 20 décembre. Les quatre
cibles partagent la première fenêtre stockée, à 17:46. Le premier
lot de 240 lignes porte un seul timestamp d’ingestion (18:45:31.893996 UTC)
et va de 17:46 à 18:45, soit exactement les 60 fenêtres du bootstrap
configuré dans `dc68ba9`. Cette borne d’ingestion explique la lacune
observée en base. Le plus ancien timestamp de la TSDB encore observé
est 18:00:02 UTC le 20 décembre, et les requêtes CPU et disponibilité
sur l’intervalle absent sont vides. La disponibilité originelle des séries
sur cet intervalle demeure indéterminée.

| Mesure | Observation |
|---|---|
| Couverture des runs sains approuvés | 128/177 (72,32 %). Dernier run approuvé sain le 20 décembre, trois hashes concordants. |
| Couverture de continuité après déploiement | 58 fenêtres valides sur 58 pour chacune des quatre cibles de 19:29 à 20:26 UTC le 27 décembre. Aucun run sain approuvé ne qualifie cette période. |
| p95 du lag d’ingestion | 0 s sur 58/58 commits, par rang supérieur, pour `latest_closed − checkpoint_after`. |
| p95 de fraîcheur à la fin du cycle | 18,078844 s sur 58/58 commits, entre l’horodatage UTC Docker du log et le curseur. La fraîcheur à cadence fixe doit être mesurée au scrape. |
| p95 du délai d’arrivée persisté | 18,063400 s par cible sur 58 lignes, entre `ingested_at` et `window_end`. Une reprise peut modifier ce délai. |

Aucune cible de scrape ETL sur 9108 ni série `aiops_etl_ingestion_lag_seconds`
n’a été relevée dans Prometheus à 20:22 UTC. Pour la mesure en période
saine, coordonner le scrape M1, sélectionner des runs approuvés et garder
les observations manquantes dans les dénominateurs. Les résultats récents
ci-dessus décrivent la continuité du service. Le seuil PDF de lag p95 en
sain reste à mesurer. [Preuve JSON](evidence/etl-coverage-followup-20261227.json).

## Acceptation #15 et protocole sain

[#15 est clôturée](https://github.com/aliiios/aiops-pfs/issues/15#issuecomment-8129964112)
sur le périmètre observabilité M2. Les 18 tests pytest ciblés ont passé.
Les 73 lignes contrôlées correspondaient à des événements structurés
sans le mot de passe configuré ni URI PostgreSQL avec identifiants.
Le [protocole de validation en sain](etl-healthy-validation.md) couvre
la mesure du lag et de la couverture en coordination avec M1.
