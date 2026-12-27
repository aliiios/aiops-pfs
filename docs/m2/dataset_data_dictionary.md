# Dictionnaire de données M2 — contrat CSV v1

Ce dictionnaire décrit le contrat v1 utilisé dans chaque partition du dataset.
Les fichiers `features.csv` et `ground_truth.csv` sont séparés. Le loader M3
ne doit lire comme variables d’entrée que les colonnes de `features.csv`.

## Features

| Colonne | Type CSV | Unité / valeurs | Nullabilité et sens |
|---|---|---|---|
| `target_id` | texte | Identifiant de cible | Obligatoire. |
| `window_end` | timestamp ISO 8601 | UTC, fin de fenêtre minute | Obligatoire; la fenêtre représente `(window_end - 60 s, window_end]`. |
| `cpu_pct` | nombre | Pourcentage, 0–100 | Vide représente SQL NULL; ne pas remplacer par zéro. |
| `ram_pct` | nombre | Pourcentage, 0–100 | Vide représente SQL NULL. |
| `disk_pct` | nombre | Pourcentage, 0–100 | Vide représente SQL NULL; peut être non applicable à une cible service. |
| `net_rx_Bps` | nombre | Octets/s | Vide représente SQL NULL. |
| `net_tx_Bps` | nombre | Octets/s | Vide représente SQL NULL. |
| `net_err_ps` | nombre | Erreurs/s | Vide représente SQL NULL. |
| `uptime_s` | nombre | Secondes | Vide représente SQL NULL. |
| `latency_ms` | nombre | Millisecondes | Vide représente SQL NULL; métrique application. |
| `err_pct` | nombre | Pourcentage, 0–100 | Vide représente SQL NULL; métrique application. |
| `availability` | entier | 0 ou 1 | Vide représente SQL NULL; l’agrégat utilise le minimum de la fenêtre. |
| `counts` | objet JSON | Compteurs de samples/qualité du contrat SQL | `{}` si aucun compteur; ce champ n’est pas un label. |
| `quality` | enum texte | `valid`, `partial`, `missing` | Obligatoire. Les partitions exportées ne contiennent que `valid`; les autres apparaissent dans l’audit d’exclusion. |
| `schema_version` | entier | Version du schéma feature | Obligatoire; actuellement 1. |
| `ingested_at` | timestamp ISO 8601 | UTC | Heure d’ingestion, pas une feature temporelle à confondre avec `window_end`. |

## Ground truth et audit

| Colonne | Type | Valeurs / sens |
|---|---|---|
| `run_id` | UUID texte | Identifie l’expérience d’origine; garde-fou de split et provenance. |
| `label` | texte ou vide | `normal` ou `anomaly`; seulement dans le fichier ground truth. |
| `evidence_ref` | texte ou vide | Référence à une preuve externe d’approbation; jamais une feature. |
| `phase` | texte ou vide | `baseline`, `fault`, `recovery`, `transition` selon le protocole approuvé. |
| `assignment_status` | texte | `eligible`, `unreviewed` ou `excluded`. Présent seulement dans l’audit. |
| `assignment_reason` | texte ou vide | Raison du label ou de son absence, dans l’audit seulement. |
| `exclusion_reason` | texte | Motif de non-inclusion dans une partition ML. |

Les labels, `run_id`, `evidence_ref`, `phase`, ainsi que les colonnes d’audit
ne doivent jamais entrer dans la matrice de features. Le SHA-256 des fichiers,
leur taille et le compte des lignes sont publiés dans `manifest.json` et
`SHA256SUMS`. Les fenêtres sont UTC et fermées à droite; les valeurs manquantes
restent NULL/vides selon le contrat.
