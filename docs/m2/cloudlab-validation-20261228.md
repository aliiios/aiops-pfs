# Validation CloudLab M2 du 28 décembre 2026

Audit en lecture seule entre 18:24 et 18:29 UTC. Les mesures SQL utilisent
`BEGIN READ ONLY` avec timeout. Aucune injection de panne et aucun rejeu
d’import sur S1. [Relevé agrégé](evidence/cloudlab-readonly-20261228-1824.json)
et [matrice incrémentale](evidence/run-qualification-increment-20261228.csv).

## État déployé

| Périmètre | État et preuve |
|---|---|
| PostgreSQL et ETL | Les deux conteneurs sont `healthy`. HTTP 200 pour les deux endpoints ETL internes. Cursor et cycle frais, PostgreSQL et Prometheus up, stale=0. À 18:25:47 UTC, 1 378 cycles réussis et zéro cycle en erreur depuis le démarrage du processus. Port 9108 sans publication hôte. |
| Clés et cursors | 46 244/46 244 clés distinctes à 18:26:44 UTC, puis 46 248/46 248 à 18:27:31. Cursor Prometheus 18:26 → 18:27 et cursor incident 18:23 → 18:24 UTC. 178 runs done, 5 aborted, 0 CF6C. |
| #82/#88 | PR approuvées et ouvertes. Prometheus répond et expose 11 cibles actives. Aucun job ETL. Les groupes chargés sont host, lab et incidents. La nouvelle règle de santé ETL reste à valider après intégration et rollout M1. |
| #77 | Fusionnée à `d11600d`. Aucun sender ni timer sur S3, aucun worker, relais ou timer associé sur S1. Les deux chemins d’inbox et tout marqueur de génération active sont absents. |
| Staging | Le dernier snapshot historique vérifiable `runs-verified-20261226T221513Z-jlee93hz` contient 150 UUID répartis entre quatre classes et 453/453 sommes valides. Il précède le transfert automatisé. Le répertoire du 25 décembre compte 129 UUID et ne fournit pas de manifeste SHA-256. |
| Sauvegardes | Dernier backup `aiops-20261228T180000Z-2543337`, 4/4 sommes sur S1 et une somme du chiffré sur S2, identique au cache S1. Après un refus SSH à 18:17 UTC, le passage automatique offsite s’est terminé avec succès à 18:27:12 UTC. La même archive est présente sur le poste et sa somme concorde avec S2. Les timers S1 et offsite sont actifs. |

## Critères ETL sur s3.lab-api

Les quatre runs sains de #87 disposent d’un intervalle, d’un hash, d’une
preuve k6 et d’une réconciliation après import. Le contrôle SQL réutilise
`evidence/run-qualification-readonly.sql`. Il retient les minutes UTC
`(t−60 s,t]` entièrement comprises dans le run et sépare partial, missing
et absence. La mesure porte sur les fenêtres persistées dans PostgreSQL.

Pour le lag au commit, associer chaque minute attendue au journal
`batch_committed` dont `latest_closed` est cette minute. Vérifier une seule
observation dans le créneau et garder `latest_closed − checkpoint_after`.
Le rang `ceil(0,95 × n)` donne le p95. Les 1 375 lignes de journal retenues
couvrent 19:30:18 UTC le 27 décembre à 18:24:18 UTC le 28 décembre et
n’incluent que les champs requis pour cette mesure. L’âge du cursor au
moment du log est un indicateur séparé.

| Période | Couverture SQL valide | Lag au commit |
|---|---|---|
| Quatre runs sains #87 | 237/237, 100 %. Chaque run dépasse 95 %. | 237/237 slots, p95 0 s pour chacun. Âge p95 au log entre 18,075 et 18,078 s selon le run. |
| Dix-huit candidats non importés | 1 063/1 063, 100 %. Aucun partial, missing, absent ni chevauchement observé. | 1 063/1 063 slots, p95 0 s pour chacun. Résultat rétrospectif en attente de revue des preuves par M1. |

Les seuils ≥95 % et ≤90 s sont mesurés pour les quatre runs documentés
de #87 avec la méthode au commit. Le scrape partagé, une campagne
préplanifiée et le profil host restent ouverts. La détection stale
est vérifiée localement avec une horloge contrôlée : HTTP 200 à 120 s,
HTTP 503 et `stale=1` à 120,001 s. La lecture CloudLab a observé un
état frais et le seuil configuré, sans observer une panne. Le rejeu
SQL du lot #87 a déjà donné cinq inchangés. L’idempotence de la voie
automatisée #77 attend un transfert et un rejeu autorisés.

## Informations attendues avant extension

- **M1** confirme à l’avance les UUID, la cible exacte et le profil,
  les bornes UTC, la version du producteur, le hash de configuration et
  les preuves indépendantes de charge saine, de maintenances et d’absence
  de panne sur chaque période. Pour un run host, la preuve vise l’hôte
  concerné et les sept métriques du profil host. La couverture de règles
  de #100 décrit des intervalles de référence lab_api et ne qualifie
  aucun run host. M1/M2 choisissent le créneau et la cadence avant la mesure.
- **M1/M3** valident le nombre de répétitions et fournissent les preuves
  host, réseau, disque sur stockage jetable et interruption avec phases
  et récupération. Le run d’interruption de #87 a zéro fenêtre fault
  valide sur quatre. Préserver ces quatre fenêtres partielles.
- **M3** confirme la réservation des quatre UUID held-out, fixe les règles
  de sélection et prépare l’évaluation test de #97 avec le manifest final
  et les attestations de sélection et d’évaluation épinglées.
- **M4** vérifie avec M1 la conservation des endpoints API, des règles
  incidents, de la cible Alertmanager et des notifications autour du
  rollout approuvé. La preuve du curseur incident est une observation SQL.
