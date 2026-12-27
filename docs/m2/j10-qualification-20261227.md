# Qualification des runs et proposition J10

État au 27 décembre 2026, 20:39:33 UTC. Proposition soumise à M1/M3.

## Matrice de qualification

La [matrice CSV](evidence/run-qualification-20261227.csv) croise les 174 UUID
du manifeste [#79](https://github.com/aliiios/aiops-pfs/pull/79) au head
`b160bfb` avec une transaction PostgreSQL READ ONLY sur S1. Elle conserve
les références de preuve et les totaux de qualité par run et par phase.

| État dans la matrice | Runs |
|---|---:|
| Sains à qualifier, hash et métadonnées concordants, couverture complète sans chevauchement | 161 |
| CPU/RAM à qualifier, baseline et fault exploitables | 5 |
| Approbations historiques saines | 3 |
| Approbation historique CPU | 1 |
| Hash/provenance indisponible | 2 |
| Run sain étendu sans fenêtre exploitable | 1 |
| CF6C exclu par politique et absent de PostgreSQL | 1 |

Tous les runs concernent `s3.lab-api` et le profil `lab_api`. Le catalogue
garde quatre approbations historiques. Les statuts candidats décrivent
le tri technique et l’approbation de ground truth par M2 reste soumise aux
preuves et à la qualification scientifique.

Le dénominateur compte les minutes `(t−60 s,t]` entièrement dans le segment
UTC. Les catégories valid, partial, missing et absence sont distinctes.
`valid_nonoverlap` retire les fenêtres qui intersectent un autre run
de la même cible, y compris interrompu. La matrice conserve les phases
déclarées. Seuls baseline et fault contribuent à l’estimation ci-dessous.
Les transitions, rampes et récupérations sont écartées. Les mesures de
disponibilité des fenêtres ne calculent aucune performance de modèle.

Pour reproduire la [requête](evidence/run-qualification-readonly.sql),
vérifier le SHA-256 du manifeste de #79, puis passer la sortie de
`jq -c '[.runs[] | {run_id,target_id,start_utc,end_utc,phases}]' manifest.json`
dans la variable psql `runs_json`.

## Proposition de partitions lab_api

Bornes UTC proposées : fin train `2026-12-21T15:00:00Z`, fin validation
`2026-12-26T20:30:00Z`. Historique 360 s et horizon 300 s, soit 660 s
d’embargo à chaque transition. Les neuf runs sont disjoints et tiennent
entièrement dans leurs partitions proposées avec cet embargo.

| Partition | Rôle | UUID | Fenêtres normales / fault disponibles |
|---|---|---|---:|
| Train | Healthy | `082a30d6-948d-4ea1-89d4-dde9f11053a3` | 59 / 0 |
| Train | Healthy | `f69d02d7-ffbf-4f04-bbec-d6bacee84a33` | 59 / 0 |
| Validation | Healthy | `dc61e0f2-6580-4340-91b0-d589c629f8c6` | 59 / 0 |
| Validation | CPU | `853c6608-3182-4185-a1d7-9e1e025a96d8` | 4 / 4 |
| Validation | RAM | `3a2a3548-7ea8-4631-b570-85550527aa4b` | 4 / 4 |
| Test proposé | Healthy | `2700cd26-a3c4-4b08-821e-f51d113391e1` | 59 / 0 |
| Test proposé | CPU | `5eb08ed8-d77d-4823-b887-3cb6d3b7fb07` | 4 / 4 |
| Test proposé | RAM | `0cc0105c-8a19-4e34-9480-89b24985d7ba` | 4 / 4 |
| Test proposé | RAM | `4b48f2ad-b56a-4e34-8711-272f8514303b` | 4 / 4 |

Totaux potentiels avant approbation et export : train 118, validation 75,
test 83. L’objectif initial de trois répétitions par scénario et
partition de #70 demanderait deux CPU supplémentaires dans chaque
partition d’évaluation, deux RAM en validation et un RAM en test.
Le calendrier de collecte pourra imposer de nouvelles bornes.

### Décisions pour le gel

1. **M1** confirme les intervalles de charge saine des quatre UUID
   Healthy ci-dessus et les cibles affectées et bornes baseline/fault
   des cinq UUID CPU/RAM. M2 consigne les approbations et les config hashes
   avec le catalogue existant après qualification.
2. **M1/M3** arrêtent les runs annotés host et les scénarios réseau,
   disque et interruption d’application à collecter. CF6C reste exclu.
   Le sous-ensemble ci-dessus laisse ces exigences de #70 ouvertes.
3. **M3** vérifie que les quatre UUID test proposés n’ont jamais servi
   à l’EDA, au preprocessing, au calibrage ni au choix du modèle.
   Remplacer tout run déjà exploité. Fixer les bornes et l’objectif de
   répétition avant d’ouvrir le test. Garder l’historique et l’horizon
   forecast dans un même segment contigu et une même partition. La
   métrique disque du forecast est inapplicable au profil lab_api.
4. Après ces décisions, M2 prépare une nouvelle version immuable et ses
   contrôles de split, de qualité, d’exclusion et d’intégrité, puis
   propose la publication coordonnée avec M3.
