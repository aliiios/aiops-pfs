# Préparation de l’activation de #75 et #77 — 30 décembre

[Reçu JSON et inventaire des 20 UUID](evidence/sync-activation-preflight-20261230.json).
Vérifications CloudLab en lecture seule, de 18:37 à 18:39 UTC.
PostgreSQL et ETL sont sains et le scrape ETL est UP. Les trois nœuds
sont accessibles en BatchMode. Les unités inspectées correspondent à
main, sans drop-in, et les permissions effectives du worker et du
relais correspondent au staging.

## État constaté

- Prometheus contient 13 séries du worker S1 et deux du sender S3. Les
  15 valeurs correspondent aux textfiles, les échantillons ont moins de
  7 secondes au relevé et les exporters signalent zéro erreur textfile.
  Les horodatages applicatifs correspondent encore aux one-shots. Le
  relais ponctuel a réussi et son fichier a le même SHA-256 que celui
  du worker. L’unité `aiops-m2-metrics.path` reste désactivée.
- L’inbox porte la génération `e8525085-1775-489b-a6a8-cbf4501e11de`.
  Toutes les 701 empreintes d’origine correspondent sur S1 et S3.
  PostgreSQL contient les mêmes 232 UUID et versions de ligne que
  le rejeu ponctuel. Aucun import concurrent, verrou d’écriture
  sur la table ou transfert rsync observé.
- 20 autres UUID finalisés `healthy_variable/done` sur S3 sont
  absents de PostgreSQL. Le parseur M2 accepte les 20 runs et les
  60 empreintes contrôlées concordent. Les fins s’étendent du
  29 décembre 22:37:02 au 30 décembre 17:39:01 UTC. Deux autres
  répertoires source sont sans terminal, dont le legacy. Le hash du
  JSON canonique du lot (clés triées, séparateurs virgule et deux-points,
  UTF-8) est `faaf53c117b94d438aa47423082c4eaee7843c794fbd6b7ba321df78fa21ec6d`.
  Il identifie des métadonnées susceptibles d’être importées, sans
  qualification J10.
- Le backup `aiops-20261230T183000Z-3353447` a passé ses quatre
  contrôles SHA-256 S1, ainsi que la validation du manifest, des tables
  et des cursors. Le backup chiffré S2 a la même empreinte que le cache
  S1. Revérifier le backup commun au créneau d’activation.
- Les deux timers d’import et de transfert restent inactifs et désactivés.

## Première fenêtre supervisée

1. **M1/M2** fixent le créneau UTC et isolent les producteurs de nouveaux
   runs pendant l’essai. **Le propriétaire** autorise séparément le
   relais et les deux timers avec le lot ci-dessus. Relire les unités
   et ACL autorisées, vérifier le backup récent S1/S2 et réconcilier
   les lignes SQL et les sources avant tout changement.
2. Sur S1, démarrer le relais `aiops-m2-metrics.path` après autorisation
   et vérifier qu’il reste actif. Sur S3, activer ensuite
   `aiops-m2-sync.timer`. Il est planifié toutes les cinq minutes UTC
   et `Persistent=true` peut provoquer un départ immédiat au rattrapage.
   L’importeur reste désactivé à ce stade.
3. Attendre `complete` pour le nouveau `sync_id`. Faire une double
   lecture du marqueur, vérifier les 252 UUID actifs, les SHA-256 et
   leur comparaison exacte avec la base et les 20 runs approuvés pour
   l’essai. CF6C reste en audit, le legacy hors génération. Tout delta,
   conflit, dossier inattendu, checksum divergent ou concurrence
   suspend la suite.
4. Activer `aiops-m2-ground-truth-import.timer` sur S1 seulement après
   ce contrôle. Son unité prévoit `OnBootSec=2min`,
   `OnUnitActiveSec=5min` et une précision de 30 secondes. Sur un
   hôte déjà démarré depuis deux minutes, le premier passage peut
   partir dès l’activation. Le périmètre de cette fenêtre autorisée
   est `experiment_runs`, avec 20 insertions, 232 inchangés et zéro
   mise à jour ou conflit attendus. Les chemins SQL de mise à jour
   prévus par le dépôt (transition ou enrichissement de hash) seraient
   hors du lot autorisé de cette fenêtre.
5. Observer les deux couples transfert/import avec leurs identifiants
   et journaux, les hashes du nouveau lot, la progression des
   horodatages applicatifs et les échantillons Prometheus. Pour le
   deuxième import, attendre 252 inchangés, zéro mise à jour, conflit
   ou insertion. Vérifier les versions SQL et l’absence de doublons
   en lecture seule. Un passage ignoré ne compte pas comme un succès.
6. À la fin des deux cycles, ou dès un écart, suspendre le timer
   d’import puis celui de transfert avec M1. Laisser les oneshots
   en cours terminer et relire PostgreSQL avant toute reprise.
   Conserver les marqueurs, fichiers et reçus. Le maintien en service
   demande l’accord sur le périmètre des lots futurs. En récurrence,
   le worker prend l’ensemble des runs actifs valides d’une génération,
   peut insérer de nouveaux UUID et appliquer ses transitions ou
   enrichissements autorisés, et refuse les conflits transactionnels.
   Le relais peut être remis à son état initial après autorisation.
   Aucun rollback SQL automatique.

## Disposition du run legacy

Le run `ad39e3fc-4a61-4342-9b0b-4b6a662692b5` est attribué à
`s3.lab-api / healthy_low`, du 19 décembre 19:52:52 au 20:12:53 UTC.
Le statut historique `done` figure dans `run.ndjson`. Les fichiers
canoniques de début, de fin et de configuration sont absents.
`run.ndjson` (265 octets) et `k6.log` (157 196 octets) correspondent
exactement aux empreintes du reçu M1. Aucun processus avec fichier ouvert,
cwd ou racine dans ce run et aucun montage Docker direct observé.
Le run est absent de PostgreSQL, du catalogue d’approbations déployé et
des deux versions publiées, vérifiées sur S1 et S2 (huit hashes par copie).
Il reste exclu des imports automatiques et des jeux ML.

La [procédure d’archivage M1](../m1/evidence-reconciliation-20261229.md#legacy-uuid-ad39e3fc-4a61-4342-9b0b-4b6a662692b5)
est acceptable techniquement sous réserve de la validation du chemin
final et de l’accord sur le changement de stockage. Le chemin proposé
`/srv/aiops/data/run-audit` est absent. Son parent est sur le même
système de fichiers que la source et hors de la racine scannée.
M1 devra confirmer que la destination approuvée est privée, hors des
deux scans et sur le même système de fichiers, et réserver un nom absent.
Juste avant le déplacement, revérifier les références et les 2 SHA-256.
Déplacer le répertoire entier par renommage atomique sans remplacement.
Vérifier propriétaires, modes, timestamps, tailles et hashes après
déplacement et conserver un reçu avec les deux chemins, le motif et
l’heure UTC. Rejouer le contrôle d’admission en lecture seule.
Si le déplacement doit être annulé, renommer uniquement vers l’ancien
chemin libre après vérification des octets et nouvel accord M1/M2.

## J10

Le retrait du répertoire legacy du scan lève un blocage de la collecte
host passive et du guard d’admission de #105 pour les essais CPU/RAM.
Le pilote réseau #110 utilise le même guard, avec fusion, déploiement
et autorisation à vérifier séparément. Les répétitions réseau, le disque
franchissant réellement le seuil et l’interruption applicative restent
à organiser et qualifier avec M1/M3. Le scan GitHub n’apporte aucune
nouvelle approbation expérimentale, modification de partition ou
confirmation des quatre UUID réservés. Les bornes, l’embargo de 660 s,
CF6C et les jeux immuables restent inchangés.

## Messages préparés

**M1, synchronisation.** « M2 independently verified the 13 worker
series and both sender series in Prometheus. The one-shot relay checksum
matches the worker textfile. The path watch is disabled, so please
include it in the UTC activation window. The next generation is
expected to add 20 finalized UUIDs. After owner authorization, let's
verify the new generation before enabling the importer and observe two
cycles with no new experiments. »

**M1, legacy.** « M2 confirms the archived historical run disposition
for UUID `ad39e3fc-4a61-4342-9b0b-4b6a662692b5` is technically sound.
Both files match the historical hashes, and the UUID is absent from
PostgreSQL, approvals and the published datasets. Please confirm the
final same-filesystem audit root and recheck live references and
checksums just before the separately authorized non-overwriting rename.
Share the before/after receipt and read-only admission result. »

**M3, gel J10.** « The new source-ready runs are not qualified for ML.
Please confirm non-use of the four reserved UUIDs and the per-scenario
repetition plan with M1. The chronological bounds and 660-second
embargo are unchanged. »
