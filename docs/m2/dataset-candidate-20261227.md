# Candidat de dataset CloudLab — 2026-12-27

## Décision

Ce candidat étend le snapshot du pilote sans attribuer de labels aux nouveaux
runs. Seules les approbations externes existantes sont appliquées. Le run
`validation-only` du staging a été exclu de l’import. M1 a identifié CF6C après
publication du candidat : `88cf4ab0-130c-464b-80b0-e3dc54e69e1e`. Le candidat
immuable reste inchangé; le splitter M2 exclut ce run des nouveaux builds et
conserve ses métadonnées pour audit. Ce candidat n’est pas le gel J10 définitif.

## Dry-run observé

- Période UTC : `2026-12-20T17:45:00Z` à `2026-12-26T22:09:00Z`.
- Cible : `s3.lab-api`.
- Snapshot : 155 runs, 8 904 feature windows, dont 8 903 `valid` et 1 `partial`.
- Approbations existantes : 4; aucune des 149 entrées importées le 27 décembre
  n’est couverte par ces approbations.
- Train : 10 fenêtres, 1 run `healthy_variable`, 10 `normal`.
- Validation : 59 fenêtres, 1 run `healthy_variable`, 59 `normal`.
- Test : 8 fenêtres, 1 run `cpu_pressure`, 4 `normal` en baseline et 4
  `anomaly` en phase fault.
- Total partitionné : 77 fenêtres. Ces comptes sont inchangés par rapport au
  pilote; les nouveaux runs importés ne sont donc pas encore exploitables par
  M3.
- Audit : 8 827 fenêtres exclues, dont 8 487 `ground_truth_not_verified`,
  139 `overlapping_runs`, 106 `run_not_completed`, 59
  `run_crosses_boundary_or_embargo`, 25 `partial_run_coverage`, 1
  `quality_partial`, et les exclusions de phase/intervalle restantes.
- Les 149 nouveaux enregistrements importés sont répartis en 145 `done`
  (142 `healthy_variable`, 2 `cpu_pressure`, 1 `ram_pressure`) et 4
  `aborted` `healthy_variable`. Aucun label n’a été déduit de ces scénarios.

## Qualité, fuite et compatibilité

Le builder existant a validé les trois partitions non vides, un embargo de
660 secondes, une séparation chronologique par run et l’absence de run
partagé entre partitions. Les features et ground truth restent dans des CSV
séparés; les colonnes features correspondent au contrat consommé par le loader
M3 #68. Le loader #68 a été exécuté dans un scratch local avec les fichiers
du head `0c8a215b48a4b40c0f1a4cd8a9616f11593aafdf` : `load_verified_dataset()`
a accepté la version et les partitions train=10, validation=59, test=8.
L’approbation de M3 reste requise. Le dictionnaire est fourni dans
`dataset_data_dictionary.md` pour préserver l’inventaire CSV v1 attendu par
le loader.

## Publication et intégrité vérifiées

- Version immuable : `cloudlab-lab-api-20261227-candidate-v1`.
- Producteur node-0 : `/srv/aiops/m2/datasets/cloudlab-lab-api-20261227-candidate-v1/`.
- Consommateur node-1 :
  `/home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261227-candidate-v1/`.
- SHA-256 du manifeste :
  `356711682ae6ac1c5bac8b56ea7ebc3be984ccacad43c1c9df2f38118f2d403d`.
- Contrôle `sha256sum -c SHA256SUMS` : 8/8 fichiers passés sur node-0 et node-1;
  le manifeste vérifié depuis node-1 a le même SHA-256.
- Inventaire manifest/données, comptes de lignes par partition, unicité des
  clés, disjonction des partitions et absence de colonnes de label dans
  `features.csv` vérifiés. Le compte des sources est exact : 8 904 = 77
  partitionnées + 8 827 auditées/exclues.
- L’export conserve l’inventaire exact des CSV attendu par le loader; le
  dictionnaire est un document compagnon dans le dépôt.

## Limites et prochaines preuves

Le candidat conserve le jeu d’évaluation du pilote. Il ne contient aucune
nouvelle fenêtre labellisée du lot M1. M1/M3 doivent fournir les approbations
avec preuves externes et config hashes, préciser les scénarios utilisables en
validation/test, et fournir les preuves de couverture avant de construire le jeu J10 final.
CF6C est identifié et exclu par défaut du splitter M2; son run reste conservé
pour l’audit et aucune fenêtre ne peut entrer dans un split ML futur.
Le snapshot est un candidat reproductible, pas un gel J10. Le nouvel import
ne rend pas les 145 runs `done` éligibles sans approbations externes. Les
horodatages d’exécution CloudLab et les chemins ci-dessus sont consignés sans
copie des données brutes dans Git.
