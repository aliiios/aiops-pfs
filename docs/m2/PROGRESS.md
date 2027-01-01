# PFS AIOps M2 — suivi de conformité Niveau 1

## Import S1/S3 et évaluation indépendante lab_api — 1er janvier 2027

[Import et rejeu S1/S3](evidence/import-s1-s3-host-20270101.json) vérifiés.
Le [bilan agrégé](bilan-independant-20270101.md) consigne la publication
privée et la vérification du rapport M3 : 82 fenêtres test, F1 de 72,73 %
pour Isolation Forest gelée et 3/3 épisodes détectés. Les preuves détaillées
restent en privé. Le profil host reste à qualifier dans un protocole
prospectif traçable. Le reçu de présentation collective #16 reste attendu.


## Import factuel S2 et préparation de la remise — 1er janvier 2027

[Reçu d’import](evidence/import-s2-host-20270101.json) pour un seul run
`s2.host`. Les trois empreintes concordent, le backup S1 et son réplica
S2 ont été vérifiés et les timers étaient inactifs. PostgreSQL a inséré
une ligne sans conflit ni mise à jour. Le rejeu donne une ligne inchangée,
zéro écriture et le même `xmin`. La vérification finale READ ONLY
confirme les métadonnées. Le run reste hors partition.

La [fiche #16](presentation-16.md) rassemble les preuves pour la séance
collective et le reçu à compléter. La [procédure host](construction-host.md)
prépare les deux versions sur snapshot privé, après décisions M1/M3.
Le gel #13, les cycles automatiques #77 et la présentation restent distincts.
Préparation locale sur main `ab8233d` : reçu rapproché du journal
d’exécution, syntaxe Python et applicabilité du patch vérifiées hors ligne.
La construction host attend les entrées approuvées.

## Publication de développement lab_api — 31 décembre 2026

[Reçu S1 et S2, correction du 19e UUID et procédure reproductible](evidence/development-v1/README.md). 945 fenêtres train, 75 validation, test vide.

## 31 décembre — revue individuelle pour la remise intermédiaire

[19 candidatures lab_api](remise-intermediaire-lab-api.md) rapprochées du relevé SQL de 13:46 UTC et du manifeste #79 sur la base 58aa0b9. Contrôles hors ligne des UUID, cible, scénario, bornes et config SHA ; 945 fenêtres train et 75 validation potentielles. Décisions M1/M3 et format de remise train/validation attendus. [Critères host prospectifs](host-prospectif-j10.md).

## Remise documentaire du 30 décembre — base main 0488441

Rapprochement hors ligne des CSV et reçus fusionnés dans #103, #106, #111 et #114. Le contrôle par UUID retrouve 232 runs importés et CF6C en audit, quatre entrées au catalogue, 23 propositions de partition dont quatre réservées au test. Les 24 et 17 insertions sont deux cohortes distinctes, avec 1 417 et 1 003 fenêtres valides respectivement. Voir la [matrice](evidence/matrice-j10-20261230.csv). Présentation #16 à dater après réalisation.

Le preflight historique à 20 UUID ci-dessous a été remplacé par l’autorisation conditionnelle à 22 UUID / 66 empreintes. #117 documente l’archivage du legacy. La reprise après redémarrage de #116 attend un correctif. Sur #113 à 63a9466, 228 tests API ciblés passent sur fixtures ; en cas de réouverture, une notification de l’ouverture initiale reste comptée. Revue M2 en attente de correction.

## Coordination du pilote et revue #112 — 30 décembre

- Le propriétaire autorise deux cycles supervisés pour le lot exact
  de 20 UUID, après confirmation du créneau UTC et du gel des producteurs
  par M1. [Demande de créneau](https://github.com/aliiios/aiops-pfs/pull/77#issuecomment-8231246868).
  Aucun timer activé ni écriture PostgreSQL effectuée. Le maintien
  récurrent reste soumis à une autorisation séparée.
- [Accord conditionnel communiqué à M1](https://github.com/aliiios/aiops-pfs/issues/6#issuecomment-8231247654)
  pour le legacy `ad39e3fc-4a61-4342-9b0b-4b6a662692b5`. Le
  déplacement relève de M1 après validation de la destination, des
  références actives et des deux SHA-256. Reçu et contrôle d’admission
  attendus. Aucun fichier déplacé par M2.
- [#112 approuvée à `ab46ae6`](https://github.com/aliiios/aiops-pfs/pull/112#pullrequestreview-6564923569).
  Checklist et liens J10, quatre UUID, bornes, embargo et provenance des
  empreintes vérifiés contre main. Une fixture Bash a accepté le fichier
  d’origine, rejeté le fichier modifié et protégé l’empreinte consignée.
  Cinq checks principaux verts. L’attestation M3 de non-exposition du
  held-out reste attendue avant le gel scientifique.
- #113 toujours à `21663da`. La demande de correction M2 reste ouverte.

## Préparation des timers et audit legacy — 30 décembre, 18:37 UTC

- #111 fusionnée à `11d1290` après trois approbations et cinq checks
  principaux verts. #112 et #113 ont gardé leurs heads `e3b85ef`
  et `21663da`. Leurs demandes de corrections restent ouvertes.
- SSH BatchMode sur les trois nœuds, contrôles systemd, Prometheus
  et PostgreSQL READ ONLY réussis. 13 séries worker et 2 sender,
  échantillons de moins de 7 s, zéro erreur textfile. Fichiers worker
  et relais identiques. L’unité de surveillance du relais et les
  deux timers restent désactivés.
- Les 701 empreintes de la génération reçue concordent toujours.
  PostgreSQL a conservé les 232 lignes et leurs versions. Sur S3,
  20 autres UUID finalisés (60 fichiers) sont absents de SQL et
  prêts pour la validation d’import, sans qualification J10.
  Backup commun S1/S2 `aiops-20261230T183000Z-3353447` vérifié.
- Legacy `ad39e3fc-4a61-4342-9b0b-4b6a662692b5` : 2/2 hashes
  source identiques au reçu M1, absent de SQL, du catalogue et des
  deux versions de dataset contrôlées sur S1 et S2. La destination
  d’audit reste à confirmer avec M1. Aucun déplacement réalisé.
- [Reçu, procédure et messages](sync-activation-preflight-20261230.md).
  Relais et timers attendent un créneau M1/M2 et une autorisation
  explicite. Aucune nouvelle preuve de qualification ou décision
  sur les partitions J10.

## Import et rejeu #75/#77 sur CloudLab — 30 décembre

- Deux exécutions autorisées du service systemd sur node0,
  génération `e8525085-1775-489b-a6a8-cbf4501e11de`. Avant l’import,
  701 hashes S1/S3 et SHA-256 de l’inventaire vérifiés, zéro import
  concurrent et backup `aiops-20261230T030000Z-3088484` vérifié sur
  S1 et S2. Les deux exécutions ont réussi à code 0.
- Premier passage 8 insertions et 224 inchangés. Rejeu 232 inchangés.
  Zéro mise à jour et zéro conflit aux deux passages. Réconciliation
  READ ONLY des huit UUID et des versions de lignes, 232 UUID
  distincts, aucun UUID SQL hors génération. Marqueur et hashes
  stables après le rejeu. CF6C reste en audit et le hash du catalogue
  d’approbations est inchangé.
- Textfile import vérifié localement. Restent la collecte Prometheus,
  la validation du relais et l’autorisation des timers. Les deux
  timers restent désactivés. [Reçu](evidence/ground-truth-first-import-20261230.json)
  et [procédure](m1-validation-post-deploiement.md#activation-coordonnée-des-timers).
- Revues M2 publiées sur #108 `5f0f13a` (APPROVE, 23 tests
  unittest locaux), #109 `8d84bb6` (APPROVE, 31 tests) et #110
  `bd09bc8` (REQUEST_CHANGES, 24 tests et reproduction ciblée).
  En #110, un échec d’écriture de `SHA256SUMS` laisse une fin
  importable et bloque le rejeu du handoff. Aucune qualification ML
  déduite des tests.
- #103 et #106 attendent toujours M4. M1 et M3 ont approuvé les heads
  en cours et les checks exécutés passent. #106 reste empilée sur la
  branche de #103.

## Premier transfert #77 — lecture seule du 30 décembre

- Génération `e8525085-1775-489b-a6a8-cbf4501e11de`, marqueur
  `complete` le 29 décembre à 21:53:34 UTC. `syncing` non observé.
  Le sender a terminé avec succès. Sender, worker, relais et timers
  inactifs. Deux lectures S1 stables, 232 UUID actifs et CF6C sous
  `.audit`. Les 701 empreintes concordent avec S3. Cinq fins plus
  récentes et deux dossiers non finalisés/legacy restent hors génération.
- Dry-run sur snapshot privé : 232 acceptés, zéro incomplet et zéro
  invalidité à la racine. Sept hashes de configuration `unknown`,
  tous pour des lignes déjà présentes et inchangées.
  Réconciliation PostgreSQL READ ONLY : 8 insertions attendues
  (5 done et 3 aborted), 224 inchangés, aucune transition ni conflit.
  Les 24 et 17 UUID précédemment importés figurent parmi les inchangés.
  Backup `aiops-20261230T023000Z-3080354` et copie S2 vérifiés.
- Textfile sender présent et succès=1. Le fichier worker n’existe
  pas encore. PAM a signalé nofile et memlock, trois occurrences de
  chaque catégorie. Le transfert et son marqueur sont valides.
  Aucun changement des limites ou de la configuration système.
- [Inventaire et reçu](m1-validation-post-deploiement.md#premier-transfert-du-29-décembre).
  Autorisation attendue pour le lancement et le rejeu ponctuels du
  worker sur cette génération. Aucun lancement, write SQL ou timer.
  Les revues #103 et #106 attendent `ilyasZAOUIA`. Demandes M2
  nouvelles à traiter séparément : #108, #109, #110.

## Staging du worker ground truth — 29 décembre 21:30 UTC

- S1/S2/S3 accessibles en SSH. Main `192b618`. Empreintes des aides,
  unité sender, timer et relais M1 conformes à main. Clés publiques
  sender et S1 épinglée concordantes. Inbox restreinte en lecture
  pour `rssp`, zéro UUID et aucun marqueur de génération. Les répertoires
  privés sont accessibles au worker.
- Trois fichiers manquants installés sur S1 depuis main : module
  `ground_truth_worker.py`, service d’import et timer. Dépendances et
  Compose existants préservés. `systemd-analyze verify` et
  `daemon-reload` réussis. Service statique inactif, timer inactif et
  désactivé. Les unités M1 restent inactives.
- Une sonde jetable Compose avec les montages réels a importé le module
  Python sans appeler son worker. `psycopg` 3.2.10, inbox et code en
  lecture seule, répertoires privés accessibles en écriture sous UID
  non root. Transaction READ ONLY sous `aiops_ingest_svc`. SELECT,
  INSERT et UPDATE présents, DELETE et TRUNCATE refusés par les droits.
  La première commande de sonde utilisait `--no-build`, option absente
  du Compose installé. La relance sans cette option a passé.
- Aucun événement de redémarrage des conteneurs protégés lors du staging.
  Zéro transfert, lancement du service d’import, activation de timer
  ou écriture SQL. Les deux exporters n’exposent pas encore le textfile
  collector. M1 doit coordonner cette activation séparément.
  [Reçu des unités et de la sonde](evidence/ground-truth-staging-20261229.json).
- [Procédure](m1-validation-post-deploiement.md) prête pour le one-shot,
  le snapshot stable, le dry-run et l’autorisation SQL par génération.
  #103 attend `ilyasZAOUIA`. #106 a reçu l’approbation d’`aliiios`
  et attend les deux autres revues. Aucun changement sur leurs heads.

## Vérifications CloudLab et import autorisé #104 — 29 décembre 19:32 UTC

- Lecture live de #82/#88 : 12 cibles sur 12 UP, scrape `etl:9108`
  frais, sept règles `aiops-health` et trois règles M4 saines.
  Échantillon ETL : lag 0 s et stale 0. Pour #77, sender, worker,
  relais, timers, inbox et marqueur de génération restent absents.
- Candidat S2 : sommes vérifiées puis chargement par le code exact
  de #97 `5187164`, sur une copie privée. Manifest
  `356711682ae6ac1c5bac8b56ea7ebc3be984ccacad43c1c9df2f38118f2d403d`,
  train 10, validation 59, test 8, profil `lab_api`. Aucun
  entraînement ni évaluation.
  [Relevé](evidence/cloudlab-m2-followup-20261229.json).
- 102/102 empreintes S3 et 51/51 fichiers du snapshot. Le parseur
  et le dry-run d’import acceptent les 17 runs. SQL READ ONLY :
  0/17 UUID, 24/24 du lot précédent conformes, zéro import actif.
  Backup `aiops-20261229T190000Z-2952984` vérifié sur S1 et S2.
- Sous verrou NOWAIT, 17 insertions, zéro update, zéro conflit.
  Rejeu après commit : 17 inchangés, zéro insertion/update et
  lignes hors lot inchangées. L’affichage final local a échoué
  après les deux commits. Un contrôle SQL indépendant a confirmé
  17/17 en `done`, 219 done et 5 aborted au total, CF6C absent
  et catalogue inchangé.
  [Reçu](evidence/import-17-s1-20261229.json).
- #103 et #106 sont ouvertes sur leurs heads existants, CI 5/5.
  Aucun service ou timer modifié. Aucun ajout au catalogue,
  aucune nouvelle version dataset ni affectation de partition.

## Suivi du 29 décembre 2026

- #102 fusionnée à `e5ca634` sur `432b766`, revues M1/M3/M4 et 5/5.
  #103 retargetée vers main, six fichiers de diff, head `95de0a6`
  conservé, M1/M3 approuvent, M4 reste demandé et CI 5/5.
- [#104 COMMENT](https://github.com/aliiios/aiops-pfs/pull/104#pullrequestreview-6549935742)
  à `c27b171`. Vérificateur M1 et 16/16 sommes réussis. Cohorte 17,
  1 003/1 003 fenêtres, 398 301 requêtes sans échec, 146 références
  host et 13 partial S2. Plan d’import prêt, préconditions live ouvertes.
- [#105 APPROVE](https://github.com/aliiios/aiops-pfs/pull/105#pullrequestreview-6549928017)
  à `2cb0203`. Tests ciblés 31/31 et 5/5, trois syntaxes Ansible
  valides. Aucun test en charge CloudLab. Courtes phases et mutex
  testés localement; la qualification reste conditionnelle.
- [#97 COMMENT](https://github.com/aliiios/aiops-pfs/pull/97#pullrequestreview-6549928572)
  à `5187164`. 74 tests loader, validation, training et sélection
  réussis. Le test sur les fichiers immuables de S2 est bloqué par SSH.
- SSH CloudLab refusé sur les trois hôtes, agent de cette session vide.
  Le [suivi consolidé](reconciliation-j10-20261229.md) réutilise la
  preuve M1 du reload #82/#88, les preuves de restauration et de rejeu,
  et ajoute le [reçu réussi des 24](evidence/import-24-s1-20261228.json)
  à la remise dataset. Aucun import, changement de partition, déploiement
  ni lancement. #13 reste ouverte et #16 attend le reçu de présentation.

## Import autorisé du lot de 24 runs — 2026-12-28 23:58 UTC

- Lot exact de `95de0a6`, manifest SHA-256
  `d0bf6c448870c6d2853c1f1ca632cd64809143d75e6209a1d47fc885446a3a0c`.
  Vérification S3 96/96, snapshot privé 72/72 et dry-run
  `python -m data.datasets.import_runs` passé avec 24 done, zéro hash
  inconnu et zéro erreur. Backup `aiops-20261228T233000Z-2635193` vérifié
  (4 sommes S1, somme chiffrée identique sur S2).
- Prévol SQL READ ONLY à 23:58 UTC sous le compte admin puis ingest :
  0/24 UUID, aucun verrou d’écriture ni import actif, profil `lab_api`
  activé et CF6C absent. Worker et timer non installés. Sous verrou
  `SHARE ROW EXCLUSIVE NOWAIT`, le dépôt de runs existant a confirmé
  24 insertions, zéro mise à jour et zéro conflit dans une transaction.
- Après commit, rejeu du même snapshot : 24 inchangés, zéro insertion
  et zéro mise à jour. Versions de lignes identiques et empreinte des
  lignes hors lot inchangée. Lecture SQL séparée : 24 UUID présents,
  202 done et 5 aborted. Le catalogue S1 garde la même empreinte.
  [Reçu](evidence/import-24-s1-20261228.json).
- Aucun changement aux approbations, aux quatre UUID held-out, aux
  bornes, à l’embargo 660 s ou aux datasets. Aucun timer activé.
  Le lot factuel reste hors approbation ML. #102 et #103 restent
  ouvertes sur leurs heads existants. #102 attend M3, #103 attend
  M1/M3/M4 et leurs cinq checks sont verts.

## Reprise ciblée depuis `432b766` — 2026-12-28 23:34 UTC

- `git fetch origin main` a confirmé `4b17c9c`. #77, #82, #88 et #100
  sont intégrées. #102 conserve son head `432b766`, la CI 5/5 et les
  approbations M1/M4. Revue M3 toujours demandée lors du contrôle initial.
  Les remarques M4 sont intégrées à ce suivi distinct, sans push sur #102.
- [#93 APPROVE](https://github.com/aliiios/aiops-pfs/pull/93#pullrequestreview-6537895573)
  à `4008c3a`. `test_network_acl.py` 20/20. Le timer reste actif en cas
  d’échec de promotion. Le fsync précède le désarmement. Les interruptions,
  le rejeu et les anciens tokens sont couverts. Les règles rendues et les
  flux PostgreSQL/ETL/M3 sont inchangés. Le budget de ressources reste une
  preuve d’acceptation séparée.
- [#96 APPROVE](https://github.com/aliiios/aiops-pfs/pull/96#pullrequestreview-6537896014)
  à `7cd608f`. `test_disk_saturation.py` 15/15. Un nettoyage repris après
  publication ne change aucun fichier de preuve. Les octets, timestamps
  et inodes de l’allowlist #77 sont stables. Aucun franchissement de 80 %.
- [#101 APPROVE](https://github.com/aliiios/aiops-pfs/pull/101#pullrequestreview-6537896526)
  à `9f04620`. `test_healthy_host.py` 15/15,
  `test_run_importer.py` 13/13 et syntaxe Ansible du fetch passée.
  Alias S1 configurable, host key stricte et nom node0 vérifié.
  Réservation UUID exclusive et reprise dans une nouvelle destination.
  La disponibilité de sept métriques est testée hors CloudLab. Aucun
  run host qualifié.
- [#69 APPROVE](https://github.com/aliiios/aiops-pfs/pull/69#pullrequestreview-6537900447)
  à `6b808ed`. `pytest -q tests/ml/test_model_registry.py`, 22/22.
  Contrôle complémentaire sur deux artefacts de test réépinglés :
  scaler et forêt entraînés avec un mauvais nombre de features rejetés.
  Ordre M2, empreintes et seuils MAD vérifiés. #97 reste à `181e0c5`.
- [Relevé CloudLab](cloudlab-rollout-20261228.md). HTTP 200 côté ETL,
  aucun scrape ETL et aucun groupe santé chargé. Les trois règles incidents,
  la cible API et Alertmanager sont sains. #77 reste sans unités ni inbox.
  PostgreSQL : 47 480 clés distinctes sur 47 480 features et deux cursors
  en progression. `analysis_results` vide, ce qui explique le délai
  d’environ trois minutes du worker incidents. Le futur rollout
  inclut le script de vérification M4 avant et après reload/rollback.
- [Plan d’import](import-plan-24-20261228.md). SQL READ ONLY : 0/24 UUID
  présents. Parseur M2 et 96 sommes source vérifiés en lecture seule sur S3.
  Les six nouvelles fins couvrent 354/354 fenêtres valides et lag p95
  au commit 0 s sur 354 créneaux. Les 18 précédentes restent hors de
  PostgreSQL. Aucun import, transfert, rollout, test de panne ni nouveau
  dataset. Quatre approbations historiques, bornes et held-out conservés.

## Reprise CloudLab et nouveautés GitHub — 2026-12-28 18:30 UTC

- `git fetch origin main` confirme `e60fc9b`. #93 `0d10165` et #96
  `fb4d31c` sont inchangées et gardent les demandes de correction.
  #82/#88 sont ouvertes et approuvées. #100 ajoutée et
  [approuvée par M2](https://github.com/aliiios/aiops-pfs/pull/100#pullrequestreview-6534670583)
  à `4ce621c`, après 13/13 sommes et `verify.py` (161 intervalles,
  4 347 lignes et 378 segments). Les preuves sont centrées sur les
  règles host, sans run host qualifié. #97 avance à `181e0c5` et
  exige les attestations épinglées de sélection et de test.
- #101 propose un collecteur host passif et une remise de preuves sans
  import. `test_healthy_host.py` passe 12/12 et `test_run_importer.py`
  13/13 sur `1a845a6`. La
  [revue M2](https://github.com/aliiios/aiops-pfs/pull/101#pullrequestreview-6534739824)
  demande un alias SSH S1 configurable (sur ce poste `node0` ne se
  résout pas, `node-0` fonctionne) et un refus d’écraser une remise
  locale existante. L’expérience host et son approbation restent ouvertes.
- [#102](https://github.com/aliiios/aiops-pfs/pull/102) ouverte depuis
  `a296968` pour les preuves et procédures M2, avec revues demandées
  à M1, M3 et M4. Elle ne fusionne aucune dépendance M1/M3.
- SSH en lecture seule disponible sur les trois hôtes. Le
  [rapport CloudLab](cloudlab-validation-20261228.md) prouve HTTP 200
  sur les deux endpoints ETL, zéro doublon sur 46 244 puis 46 248
  features et deux cursors en progrès. #82/#88 ne sont pas déployées
  sur Prometheus. Sender, worker, relais, timers et inbox de #77
  ne sont pas installés. Le snapshot historique passe 453/453 sommes.
- S1, S2 et offsite vérifiés pour le backup 18:00 UTC. Le passage
  offsite automatique de 18:27 UTC a corrigé l’écart de réplication
  après un échec SSH à 18:17 UTC. Les checksums concordent. Les
  mesures historiques de restore/RPO/RTO sont réutilisées.
- SQL READ ONLY et journaux bornés : #87 couvre 237/237 fenêtres
  valides avec lag p95 de 0 s sur 237 slots au commit. Dix-huit
  candidats récents sont absents de PostgreSQL mais leurs features
  couvrent 1 063/1 063 fenêtres et le p95 au commit vaut 0 s sur
  1 063 slots. K6 : 0 échec sur 421 734 requêtes. La
  [matrice incrémentale](evidence/run-qualification-increment-20261228.csv)
  documente les résultats par run. Les bornes train/validation et
  les quatre UUID réservés excluent ces 18 candidats des brouillons.
- Tests locaux ciblés : `unittest discover -s tests/data -p test_observability.py`,
  9/9 après relance avec accès au socket loopback (premier essai
  bloqué par le sandbox). `test_ground_truth_automation.py`, 15/15.
  Test complémentaire à horloge contrôlée : HTTP 200 et stale=0 à
  120 s, HTTP 503 et stale=1 à 120,001 s. Le stale réel pendant
  une panne et l’idempotence #77 restent à démontrer avec autorisation.
- #13 : attendre approbations par UUID, couverture des familles,
  confirmation du held-out M3, gel et contrôles manifest/splits/sommes.
  #16 : relecture de la preuve opérationnelle, démonstration de la
  reprise avec le jeu horodaté et lien vers le reçu de démonstration.
  Le guide et la répétition synthétique existants restent utilisables.
  Les PR des autres membres restent inchangées hors revue #100.

## Reprise ciblée depuis `43a5f1b` — 2026-12-28 UTC

### Fusion M2

- #90 fusionnée dans main par `e60fc9b`, sur le seul head approuvé
  `d8bc6ed`. M1 et M3 avaient approuvé ce SHA. GitHub indiquait 5/5
  checks verts, une fusion propre, main sans protection ni règle active
  et une stratégie merge autorisée. `gh pr merge --match-head-commit`
  a fixé le SHA. Le branchage local `docs/m2-j10-demo` conserve
  `43a5f1b` (trois fichiers documentaires) et son head distant reste
  `d8bc6ed`. Le suivi opérationnel reprend ce contenu sur main intégrée
  dans `docs/m2-j10-operational-followup`.

### Revues M1 prioritaires

- [#82 APPROVE](https://github.com/aliiios/aiops-pfs/pull/82#pullrequestreview-6534335276)
  à `e63518c`. Le runbook décrit désormais reload SIGHUP, TSDB préservée,
  snapshot et rollback, et bloque le rollout sans le helper de #88.
- [#88 APPROVE](https://github.com/aliiios/aiops-pfs/pull/88#pullrequestreview-6534335953)
  à `c23cd3e`. Code et régressions relus. Un ETL configuré DOWN, absent
  ou non frais fait échouer l’activation. Sur un déploiement existant,
  les tests restaurent le snapshot et les règles M4. Le premier bootstrap
  échoue sans rollback faute de baseline. Réutilisation des 47 tests et
  de promtool sur l’arbre combiné `c6074e5`.
- [#87 APPROVE](https://github.com/aliiios/aiops-pfs/pull/87#pullrequestreview-6534336635)
  à `925def2`. Réutilisation du manifest, des deux relevés SQL et du reçu
  d’import : 5 insérés, 5 inchangés après commit, 237/237 fenêtres saines
  et 0/4 valid pendant la panne. Approbation de la preuve historique.

### Revues complémentaires et disque

- [#95 APPROVE](https://github.com/aliiios/aiops-pfs/pull/95#pullrequestreview-6534357906)
  à `abc4648`. `pytest -q tests/ml/test_dataset_validation.py`, 18/18.
  Train rejette les scénarios de panne même faussement normaux, les
  scénarios inconnus et les métadonnées absentes. Le chargeur vérifie
  séparément phases et labels. La liste des scénarios autorisés par ce
  changement concerne le train.
- [#93 REQUEST_CHANGES](https://github.com/aliiios/aiops-pfs/pull/93#pullrequestreview-6534358603)
  à `0d10165`. `unittest discover -s tests/infra -p test_network_acl.py`,
  15/15. Reproduction ciblée avec `os.replace` simulé en échec :
  `pending.json` subsiste après arrêt du timer. Préserver le rollback
  tant que la confirmation ne peut être relue durablement. Le chemin
  PostgreSQL privé/TLS et les flux ETL internes sont conservés par le
  périmètre proposé. Les limites effectives restent à vérifier avec M1
  selon les budgets CPU/RAM/disque de la p. 4 (PG 3/8/40, ETL 1/2/2)
  et les limites de processus et de stockage à convenir.
- [#91 APPROVE](https://github.com/aliiios/aiops-pfs/pull/91#pullrequestreview-6534359314)
  à `b98fe75`. `unittest discover -s tests/infra -p test_monitoring_recovery.py`,
  12/12, et `sha256sum -c SHA256SUMS`, 6/6. Clone séparé et condition
  de scrape post-reprise compatibles. Pas de mesure des fenêtres ETL
  saines ou du lag dans cette PR.
- [#92 APPROVE](https://github.com/aliiios/aiops-pfs/pull/92#pullrequestreview-6534360114)
  à `f2b4af2`. Documentation des propriétaires, flux PostgreSQL/TLS,
  transfert, restauration et distinction des indicateurs relue.
- [#96 REQUEST_CHANGES](https://github.com/aliiios/aiops-pfs/pull/96#pullrequestreview-6534360961)
  à `fb4d31c`. `unittest discover -s tests/lab -p test_disk_saturation.py`,
  14/14. Le fichier de fin n’est publié qu’une fois. Une interruption
  simulée après publication mais avant retrait du journal pending
  laisse le rejeu écrire dans `timeline.ndjson`, alors que #77 peut
  déjà l’avoir copié. Préserver l’ensemble des octets transférables.
  La preuve de capacité ne couvre que la pente projetée sous le seuil.
  L’essai de saturation exige un filesystem jetable et un mapping
  canonique convenu pour `s3.host`. Aucune expérience exécutée.

### Intégration live et J10

- [Séquence conjointe #77](m1-validation-post-deploiement.md) préparée,
  de la vérification du chemin et du transfert ponctuel aux métriques,
  au rejeu et à l’activation des timers. La relecture live via les
  alias node0/node2 a échoué avant exécution distante avec
  `Permission denied (publickey)`. Aucune opération CloudLab ni
  écriture SQL durant cette reprise.
- La couverture historique M1 de règles (#84) et la qualité persistée
  (#87) fournissent des entrées pour planifier la première mesure.
  Attendre la qualification d’un intervalle sain fixé à l’avance
  avec M1, puis comparer SQL valid/attendu à 95 %. Pour le lag,
  prendre des échantillons frais à cadence fixe par #82/#88 ou
  collecte interne autorisée et comparer le p95 à 90 s.
- #68/#70 intégrées et #97 `0873a88` ouverte. Issue #13, catalogue
  sur main et diff #97 consultés : quatre approbations historiques,
  aucun nouvel accord par run trouvé. Les trois fins après #87
  restent les plus récentes attestées dans le dossier M2, sans
  vérification live supplémentaire. #96 apporte une preuve de
  capacité et des tests locaux, pas un run disque qualifié.
- Les brouillons restent à 16/3/4 candidats. Bornes, test réservé,
  embargo 660 s, exclusion CF6C et artefacts immuables préservés.
  M1 fournit les preuves et phases ainsi que les répétitions validées
  et coordonne le one-shot. M2 vérifie qualité et provenance,
  consigne les approbations après revue et produit le jeu de données
  après décision de gel. M3 confirme l’intégrité du held-out et
  valide le protocole et la couverture des scénarios. M4 se coordonne
  avec M1 pour préserver les alertes et la visibilité lors d’un
  reload ou d’un rollback autorisé.

## Reprise M2 — 2026-12-28 17:50 UTC

- GitHub consulté en lecture seule. Main observée à `7c26b5e`. #77
  est fusionnée à `d11600d` avec 5/5 checks verts sur `bf03c20`.
  #90 reste ouverte et approuvée par M1/M3, avec 5/5 checks sur
  `d8bc6ed`. La fusion simulée de cette révision de #90 avec main passe.
- Relecture locale de #82 `e63518c` et #88 `c23cd3e`. #82 décrit le
  SIGHUP, la conservation du volume TSDB et le rollback sur snapshot.
  #88 couvre le refus d’un scrape ETL absent, DOWN ou trop ancien et
  exige un scrape réussi après le reload. Les deux PR restent ouvertes
  avec demande de changements sur GitHub. Leur intégration combinée
  a été simulée sur `7c26b5e` (arbre `c6074e5`).
- Sur cet arbre, `unittest discover -s tests/infra -p test_prometheus_deploy.py`
  passe 47/47 et `unittest discover -s tests/infra -p test_m2_sync.py`
  passe 11/11. `ansible-playbook --syntax-check` passe pour
  `infra/ansible/deploy-prometheus.yml`. Avec Prometheus v3.17.0 en
  conteneur sans réseau, `promtool check config` charge quatre fichiers
  (health 7 règles, host 7, incidents 3, lab 5) et
  `promtool test rules tests/prometheus/rules.test.yml` passe.
- #87 `925def2`. `sha256sum -c SHA256SUMS` passe 5/5 sur les preuves
  versionnées. Un contrôle Python a rapproché le hash du manifest
  et les cinq UUID du reçu des deux CSV archivés (huit lignes chacun).
  Aucun des cinq UUID ne figure dans les trois brouillons J10. Les
  sources S3 et la base S1 n’ont pas été relues durant cette reprise.
- Suite M1/M2 après feu vert. Valider l’installation et le transfert
  ponctuel issu de #77 avant activation des timers. Pour le scrape,
  intégrer #82/#88 et relever sur S1 les samples post-reload et la
  fraîcheur. Couverture saine qualifiée, lag p95 et stale en exploitation
  restent à vérifier selon le protocole.
- #13 et #16 restent ouvertes. Le jeu final attend les approbations par run,
  les répétitions et la confirmation du held-out par M1/M3. La livraison
  documentaire couvre les livrables #16 et comporte une répétition
  synthétique de reprise. La démonstration collective reste à confirmer.

## Import autorisé #87 — 2026-12-28 03:07 UTC

- Lot exact préparé dans un snapshot privé. Vérification S3 de 38
  empreintes et contrôle des 16 fichiers du staging à la lecture.
  Backup `aiops-20261228T030000Z-2294339` vérifié sur S1
  et somme de la copie chiffrée sur S2.
- Dry-run READ ONLY à 03:06:46 UTC : 0/5 UUID présents. Import sous
  verrou : 5 insertions, 0 mise à jour. Rejeu après commit :
  5 inchangés, 0 insertion et 0 mise à jour. Contrôle 5/5 done.
  Totaux S1 : 178 done, 5 aborted.
  [Reçu](evidence/import-5-pr87-s1-20261228.json).
- Le contrôle par phase retrouve 0/4 valid et 4 partial sur fault.
  Le container_failure reste une expérience factuelle, sans
  approbation ML. Catalogue S1 identique. Aucun changement sur
  les datasets, les bornes, l’embargo ou le held-out.
- #77 toujours ouverte et approuvée à `bf03c20`. Les unités
  sender/worker, timers, relais et inbox restent absents sur S1/S3.
  #82 à `59195d9` et #88 à `d7c0de3` n’ont pas de nouveau
  head. Les demandes de corrections restent ouvertes.
- [Préparation opérationnelle](m1-validation-post-deploiement.md) :
  fusion coordonnée de #77, installation approuvée, compte et
  clé restreints, inbox et montage lecteur, génération ponctuelle
  vérifiée puis activation des timers en accord avec M1.

## Reprise incrémentale — 2026-12-28 UTC

- #77 bf03c20 APPROVE https://github.com/aliiios/aiops-pfs/pull/77#pullrequestreview-6525404664. Tests transport 11/11, smoke root local 1/1, unités vérifiées, fusion propre et #74/#75 préservées. One-shot réel après accord.
- #82 59195d9 REQUEST_CHANGES https://github.com/aliiios/aiops-pfs/pull/82#pullrequestreview-6525410634. Conflit résolu, 34/34 tests, promtool 3 fichiers. Runbook encore inexact sur reload/rollback.
- #86 323767d APPROVE documentation https://github.com/aliiios/aiops-pfs/pull/86#pullrequestreview-6525415649. 4 checksums, 13 hashes source, 81/16/21 sondes rapprochées. Isolation lab et budgets mesurés restent ouverts.
- #88 d7c0de3 REQUEST_CHANGES https://github.com/aliiios/aiops-pfs/pull/88#pullrequestreview-6525420414. PromQL et contrat v1 passent, config #82 combinée quatre fichiers. Reproduction : scrapes_ok accepte ETL configuré DOWN si absent des deux listes de scrapes sains.
- #84 fusionnée, preuves précédentes réutilisées. 16 candidats train (14 ajouts), 945 fenêtres potentielles à bornes constantes. Zéro candidat #84 au catalogue formel. Aucun changement validations/test/held-out ni approbation.
- #84 : élargissement maintenu au stade brouillon. #87 : 38/38 hashes S3 et 5/5 métadonnées start/finish conformes; SQL READ ONLY, 0/5 présents. Plan préparé sans écriture.
- #87 : 5 checksums de preuve et 38 artefacts S3 concordants. PostgreSQL
  READ ONLY à 02:58 UTC : 0 des 5 UUID en base, 237/237 fenêtres saines
  et 0/4 fenêtres fault valides pour container_failure. Aucune écriture.
  [Lot exact et plan transactionnel](import-plan-pr87-20261228.md).
- Trois nouvelles fins completed/exit 0 ont été lues après le snapshot
  #87. Les UUID et heures UTC sont dans le plan d’import, hors lot.
- #13 et #16 restent ouvertes. #80, #81 et #84 sont fusionnées. Les
  [tests opératoires après déploiement](m1-validation-post-deploiement.md)
  attendent coordination. Isolation et quotas restent à mesurer.
  Pour J10, coordonner les approbations M2 après validation des
  preuves M1/M3 et les collectes host/réseau/disque/interruption.
  La portée couverture saine et le p95 sur des runs présélectionnés
  restent à valider avec les nouvelles séries. CloudLab en lecture seule.

## Préparation J10 et soutenance — 2026-12-27

- Branche locale `docs/m2-j10-demo`, basée sur `c47b17a`. #81 reste
  au même head. Les trois brouillons contiennent neuf UUID en attente.
  Le chargeur M2 a refusé les trois fichiers. Aucune approbation ajoutée.
- La [répétition synthétique](soutenance-repetition.md) a appelé le
  vrai client HTTP, l’ETL, PostgreSQL, le dry-run et l’exporteur. 240
  clés, 238 valid / 1 partial / 1 missing, checkpoint 01:00 UTC,
  zéro modification au rejeu. Splits 7/8/8, 37 exclusions, huit
  checksums et refus d’écraser la version.
- La restauration synthétique après arrêt de la source a contrôlé
  trois checksums, les empreintes de huit tables, les rôles/grants
  et le curseur. Un premier essai de répétition a révélé que les
  migrations ciblent le nom `aiops`. Un autre a confirmé la nécessité
  de restaurer avec le même rôle bootstrap pour préserver le grantor.
  La relance corrigée a passé. [Reçu daté](evidence/soutenance-synthetique-20261227.json).
- [Procédure J10](j10-execution.md), [repli hors CloudLab](soutenance-repetition.md)
  et [fiche du code](soutenance-code-m2.md) préparés. Le test a utilisé
  deux conteneurs jetables sans réseau ni port hôte. Aucune opération
  CloudLab, publication finale ou modification du candidat.

## Qualification et issue #15 — 2026-12-27

- [#15 clôturée](https://github.com/aliiios/aiops-pfs/issues/15#issuecomment-8129964112)
  après rapprochement du code, des preuves S1 et des checks de #76.
  Pytest ciblé : 18 réussis. Contrôle de 73 événements structurés
  S1 : zéro occurrence de mot de passe configuré ou d’URI PostgreSQL
  avec identifiants. Scrape partagé sous responsabilité M1.
- Qualification du manifeste #79 à `b160bfb` et PostgreSQL READ ONLY
  à 20:39:33 UTC. 174 UUID, 161 candidats sains à couverture complète
  et 5 nouveaux candidats CPU/RAM avec baseline/fault exploitables.
  Quatre approbations historiques conservées et CF6C exclu.
  [Matrice et proposition J10](j10-qualification-20261227.md).
- [Revue M2 de #70](https://github.com/aliiios/aiops-pfs/pull/70#pullrequestreview-6523639342)
  sur SQL v1, embargo 660 s, phases et protection du test held-out.
  Neuf UUID proposés pour lab_api. Host, réseau, disque et interruption
  restent à couvrir. [Protocole de mesure saine](etl-healthy-validation.md)
  prêt à utiliser sur une période qualifiée.
- #80 attend la revue M4. #81 attend les revues sur la version courante.
  Aucun redéploiement, nouvel import, gel J10 ou test répété de #80/#81.

## Suivi incrémental — 2026-12-27 vers 20:26 UTC

- `git fetch origin` a confirmé `0c8917a`. #80 a 5/5 checks verts
  et attend M4. #81 a reçu l’approbation M1 à `b8419ed`, avec 5/5
  checks sur cette révision. Les revues M3/M4 sont encore demandées.
  Aucune demande de changes ni discussion ouverte sur ces deux PRs.
- #77 reste à `2f33fe9`. La comparaison à trois voies confirme
  que les chemins de #74 prennent leur contenu de main. Le
  conflit dans `.github/workflows/ci.yml` est confirmé, et la
  [revue existante](https://github.com/aliiios/aiops-pfs/pull/77#pullrequestreview-6522371430)
  a été corrigée sans approbation. #79, #68, #69 et #70 n’ont pas
  de nouveau head. #13, #15 et #16 restent ouvertes.
- Import conditionnel des 22 runs terminé sur S1. Snapshot privé,
  124 hashes sources et 68 fichiers de staging revérifiés, contrôle
  du backup S1 4/4 et checksum chiffré S2, dry-run 0 ID présent,
  22 inserts, rejeu après commit 22 inchangés, total 173 done et
  5 aborted, CF6C absent. [Reçu](evidence/import-22-s1-20261227.json).
- Audit S1/S3 : aucun inbox ni timer de synchronisation/import
  observé. L’ETL est healthy. Prometheus ne scrute toujours pas
  le port 9108. Aucun redéploiement ni répétition de tests lourds.
- SQL READ ONLY et logs agrégés : premier lot de 240 lignes
  sur 60 minutes, cohérent avec le bootstrap. La lacune historique
  est contiguë. Couverture récente de continuité 58/58 par cible.
  p95 récent du lag 0 s, fraîcheur au log 18,078844 s, arrivée
  persistée 18,063400 s. Catalogue sain récent vide. Les critères
  PDF restent limités aux périodes qualifiées.
  [Mesures](evidence/etl-coverage-followup-20261227.json).
- Étapes restantes : les revues #80/#81, le scrape et #77 côté M1,
  puis la qualification M1/M3 des nouveaux runs avec le protocole
  existant. [Suivi #13](https://github.com/aliiios/aiops-pfs/issues/13#issuecomment-8129711505).

## Audit de finalisation — 2026-12-27 UTC

- Audit de tous les worktrees, authentification GitHub
  `Andahmou-Mouatassime`, `git fetch origin` et PDF p. 6, 10–12,
  14–18 et 20. `origin/main` observé à `0c8917a`. #62, #73, #74,
  #75 et #76 fusionnées. #68/`0c8a215` et #69/`ee11b17` gardent
  les demandes de changements. #70 ouverte et approuvée par M1.
  #77/`2f33fe9` reste conflictuelle sur le workflow CI. Le diff de
  #77 préserve le changement counts de #74. Les 9 tests sender/worker
  #77 repassent avec rsync/rrsync et persistance simulée.
- S1 à la révision `0c8917a`. Les sondes internes HTTP 200 et les
  requêtes SQL `BEGIN READ ONLY` confirment 27 → 29 cycles réussis,
  zéro erreur, curseur 19:54 → 19:56 UTC et 40 836 clés distinctes sur
  40 836 lignes. Le suivi #76 signale l’alias réseau à M1.
  [Preuve](evidence/etl-s1-20261227.json).
- Couverture saine historique vérifiée à 19:58 UTC. 128/177 = 72,32 %,
  dont 49 fenêtres absentes sur un run. Les délais SQL p95 par run sont
  consignés séparément. Sur 32 commits de cycle S1 (curseurs 19:29 à 20:00
  UTC), le p95 de l’écart dernière fenêtre fermée → cursor valait 0 s.
  Cette série d’exploitation ne porte pas de qualification saine par run.
- Backup `aiops-20261227T193000Z-2161734`, vérification S1 4/4,
  copies S2 et poste SHA-256 valides, derniers jobs backup/réplication
  et offsite réussis. Le suivi M4 est poussé à `3d3e33e` sur
  `fix/m2-restore-api-grants`, PR #80, revue M4 demandée. Contrôles
  Bash, tests rétention 6/6, offsite 6/6 et validation ciblée sur
  PostgreSQL 17 isolé réussis.
- Suite data sur `0c8917a` : 229 réussis, 10 ignorés par défaut.
  La première exécution confinée a échoué sur l’ouverture des sockets.
  La relance autorisée a réussi. `run_schema_smoke.sh` a passé les
  migrations, fixtures, contraintes et droits. Relance avec
  `M2_RUN_PG_INTEGRATION=1 M2_TEST_PG_PORT=25432` réussie, dont
  reprise ETL 1/1 et import PostgreSQL 9/9 (rollback/rejeu inclus).
- Scénarios isolés par `test_disposable_scenarios.sh`, passés en local
  à 19:58 UTC. Quota de 32 Mio, pic 81,25 %, récupération à 0 %.
  DB temporaire sur réseau interne et sans port, 3/3 lignes et checksum
  concordants après arrêt/reprise. [Trace](evidence/disposable-scenarios-local-20261227.log).
- #79 approuvée pour le manifeste `b160bfb`. 22 runs proposés, 124
  hashes vérifiés sur S3, 0/22 présents en base. L’audit S1 observe
  151 runs done, 5 aborted, CF6C absent et aucun inbox `incoming`.
  Aucun timer de transfert/import M1/M2 observé. Le candidat S2
  conserve ses 8 sommes valides et ses 77 fenêtres.
- Suite concrète : M1 intègre le scrape et résout #77. M1/M3 valident
  les phases, approbations et bornes J10. Une écriture du lot de 22
  exige un staging stable et l’accord explicite du propriétaire.
  M4 doit relire #80. #13 et #16 restent ouvertes.

- #78 approuvée à `e9b91b4` après build local et smoke en conteneur
  sans port publié. Python 3.12.16, UID 65534, HTTP 200 sur /,
  /health et /metrics. Le scan Trivy est rapporté par l’auteur.
- Livraison documentaire [#81](https://github.com/aliiios/aiops-pfs/pull/81)
  ouverte avec revue M1/M3/M4, branche `docs/m2-final-handoff`, premier
  commit `b9ba391`. L’audit S2 confirme trois runs disjoints et des
  écarts de 3 720 s et 1 680 s entre partitions. Le SELECT de #80
  confirme les privilèges effectifs sur S1 (READ ONLY).

## Historique des opérations

## Mise à jour prioritaire — 2026-12-27

- PR #74 : fusionnée dans main, contrat counts ETL/M3 intégré.
- PR #75 : approuvée par M1/M3 et fusionnée (84da373).
- PR #76 : approuvée par M1 et fusionnée (5271a88).
- PR #73 : fusionnée (8fd3c33).
- PR #62 : approuvée par M1/M3 ; revue M4 encore attendue.
- PR #77 : la régression counts précédemment signalée
  n'est pas établie par le diff réel de la PR.
  Un commentaire de correction a été publié.
  La simulation de fusion révèle un conflit dans le workflow CI.
- Issue #13 : dataset final J10 toujours en attente des approbations
  par run et de la validation du protocole avec M1/M3.
- Issue #15 : code intégré ; configuration Prometheus et validation
  CloudLab à coordonner avec M1.
- Issue #16 : documentation technique présente, finalisation restante.

Cette mise à jour prévaut sur les anciens états de PR et de branches
conservés ci-dessous à titre historique.


> **Mise à jour prioritaire 2026-12-27 (supplante les états historiques ci-dessous).**
> Le lot CloudLab autorisé a été écrit et rejoué sans effet; le candidat dataset
> est publié et vérifié depuis node-1. Voir « Résultats du 2026-12-27 » pour les
> preuves. Le timer d’import reste un fichier de proposition non installé.

Dernière analyse : 2026-12-26 (audit prioritaire ground truth et PR)
Branche principale de travail : feat/m2-backup-restore
Référence main : origin/main b3917a2 (fetch du 2026-12-26)
Cadrage officiel : PDF 21 pages du 2026-12-18, SHA-256 3c0a279029f01281613082613502a2f5a28a8a605ac246c23d3a3d3f33c449a3. Voir aussi docs/m2/PLAN.md.

Ce document distingue code présent, tests, validation réelle et seuils mesurés. Une issue clôturée ne suffit pas à conclure que le cadrage PDF est satisfait.

## Synthèse d’acceptation

| Domaine | Classement | État fondé sur le dépôt/proofs |
|---|---|---|
| Contrat SQL/JSON, migrations 001–005, rôles/vues | Réalisé et validé | #42/#43/#57 fusionnées; smoke SQL et permissions passés sur base jetable; contrats v1 documentés. |
| Prometheus query_range et ETL transactionnel | Réalisé, exploitation partiellement validée | #47/#58 et #12 fermées; tests de parser, unité, retry, replay et PostgreSQL passés; preuve CloudLab de reprise disponible. Les seuils de couverture saine et lag p95 du PDF ne sont pas mesurés ici. |
| Compatibilité count ETL → M3 | Réalisée sur branche isolée, pas encore intégrée/validée par M3 | Commit 0ebc762, PR #74 ouverte et mergeable; 16 tests ciblés, 207 data/ETL, Ruff F passés; 10 cas PostgreSQL ignorés en mode unitaire. |
| Dataset / ground truth | Pipeline validé; dataset final J10 partiel | #61 et outils testés; dataset pilote cloudlab-lab-api-20261220-v1 vérifié sur node-0 et sur node-1 au chemin /home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1/; les 8 sommes sont valides. Le pilote se concentre sur s3.lab-api et une expérience CPU pressure. Jeu J10 multi-runs/final, data card et acceptation M3 restent à faire. |
| Sauvegarde, rétention et restauration | Restore indépendante validée; PR et revues en attente | #62 ouverte, mergeable, M1 approuve. Preuve offsite 2026-12-26 : checksum, 8 tables, 2 cursors, rôles, hashes exclus, RPO 1315.519 s, RTO 10 s. Timer offsite activé. M3 et M4 sont demandés comme reviewers (vérifié le 2026-12-26); aucun merge effectué. |
| Docker ETL / santé / métriques | Partiel | Dockerfile non-root, Compose, logs JSON, tests unitaires et PG présents. Le service ETL n’expose ni /health ni /metrics et Compose ETL n’a pas de healthcheck. Les endpoints M4 ne démontrent pas la santé/fraîcheur ETL. |
| Documentation/data card/bilan et démo finale | Partiel | Schéma, ETL, datasets, déploiement, DR et preuves documentés. Data card autonome, bilan M2 au format du cours et démonstration finale non attestés. |

## État Git

Comparaison de références par ancêtres contre origin/main b3917a2, lue depuis ef760d5 avant ce commit documentaire :

| Branche | Derrière / devant | PR / observation |
|---|---:|---|
| feat/m2-backup-restore, locale et distante | 0 / 31 | #62 ouverte; tête locale/remote ef760d5, worktree principal propre au dernier contrôle. CI cinq jobs était verte sur c46bafa; ef760d5 est une mise à jour documentaire et aucun run n’a été retourné pour ce SHA. |
| fix/m2-etl-m3-counts, locale et distante | 0 / 1 | #74 ouverte; commit 0ebc762; PR CI réussie; worktree /tmp/aiops-pfs-m2-etl-counts. |
| feat/m2-ground-truth-sync, locale et distante | 0 / 7 | Nouvelle branche issue #13, base origin/main b3917a2; suivi seulement, code automation à venir après clarification du transfert M1; worktree /tmp/aiops-pfs-m2-ground-truth-sync. |
| feat/m2-completion, locale seulement | 11 / 1 | Pointe b1b0277, aucun PR; branche conservée. |
| feat/m2-ground-truth, locale | 11 / 1 | #61 fusionnée; commit local b1b0277 en plus du remote b92a606. |
| feature/m2-etl-observability, locale seulement | 11 / 1 | Pointe b1b0277; aucun PR; branche conservée. |
| feat/m2-data-schema, locale + remote | 152 / 0 | #43 fusionnée; worktree schema détaché propre à 1728d29. |
| feat/m2-etl, locale + remote | 100 / 0 | #50 puis #58 intégrées. |
| feat/m2-etl-deployment, locale + remote | 89 / 0 | #59 fusionnée. |
| feat/m2-input-contract, locale + remote | 160 / 0 | #42 fusionnée; worktree aiops-pfs-contracts propre. |
| feat/m2-migration-005, locale + remote | 110 / 0 | #57 fusionnée. |
| feat/m2-prometheus-client | local 158 / 0; remote 99 / 0 | #47/#58 fusionnées; branche historique. |
| fix/m2-etl-extra-samples, remote | 29 / 2 | #71 fusionnée; branche conservée. |
| main locale | 88 / 0 | Retard historique; comparaison des tâches faite contre origin/main, ne pas utiliser cette main locale comme référence. |

Les écarts de branches historiques ne signifient pas que leurs fonctionnalités manquent de main. Ne pas les rebaser/synchroniser sans besoin concret. Les worktrees recensés sont le principal, aiops-pfs-contracts, aiops-pfs-schema détaché, /tmp/aiops-pfs-m2-etl-counts et /tmp/aiops-pfs-m2-ground-truth-sync; aucun n’a été supprimé. Les branches locales b1b0277 ne sont pas poussées. Aucun travail local préexistant n’a été écrasé.

## PR et issues M2

| Élément | État | Lecture d’acceptation |
|---|---|---|
| #42 contrats SQL/ML | Fusionnée | Contrat/features et fixtures. |
| #43 schéma PostgreSQL | Fusionnée | Tables, rôles, vues et tests; validation SQL réelle jetable. |
| #47 client Prometheus | Fusionnée | Client et tests; smoke live documenté. |
| #50 ETL | Fusionnée dans la branche de travail ETL | #58 porte l’intégration à main. |
| #57 migration 005 | Fusionnée | Historique incident/checkpoint worker. |
| #58 intégration ETL | Fusionnée | Upsert/watermark/ingestion. |
| #59 déploiement PostgreSQL/ETL | Fusionnée | Déploiement S1 documenté; critères #15/#16 non entièrement satisfaits. |
| #61 datasets/ground truth | Fusionnée | Outils et dataset pilote; issue #13 reste ouverte pour le final J10. |
| #62 backup/restore | Ouverte, mergeable | Approbation M1; CI cinq jobs verte sur c46bafa; M3/M4 restent à consulter. Ne pas merger sans autorisation. |
| #71 échantillons supplémentaires | Fusionnée | A permis l’agrégation de samples supplémentaires; contrat count actuel corrigé séparément par #74. |
| #74 plafond count ETL v1 | Ouverte, mergeable | PR CI réussie sur 0ebc762; revue M3 attendue. |

Issues : #10, #11 et #12 fermées; #13 datasets/J10, #14 backup/restore, #15 Docker/health/metrics/tests et #16 documentation/bilan ouvertes. Issue M1 #8 reste ouverte et partage les essais reprise/overhead avec M2.

## Contrôles de données et CloudLab

- Lecture seule sur node-0 le 2026-12-26 : manifest et sept fichiers du dataset cloudlab-lab-api-20261220-v1 valides par SHA-256.
- La copie consommateur du pilote existe sur node-1 au chemin documenté dans docs/m2/datasets.md (/home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1/); le manifest annonce 174 features et les 8 sommes passent. Le chemin /srv/aiops/m2/datasets est le côté producteur node-0, pas le chemin node-1.
- node-0 staging M1, lu sans écriture : 453 fichiers avec manifest SHA-256 (453/453 valides), 150 UUID uniques. Importer existant : completed 144 done, interrupted 4 aborted, status-repair 1 done, validation-only 1 done; aucun doublon, 1 cas config_hash inconnu sans config.json. Les 144 completed ont 8 510 fenêtres valides; les 4 aborted 83 valides; status-repair 60 valides; validation-only 3 valides + 1 partial.
- Prévision DB (transaction unique) : 148 insertions + 1 transition running→done; 0 doublon/conflit attendu; le validation-only reste exclu de ce premier lot faute de décision sur CF6C. Rejeu attendu : 149 unchanged. Aucun write effectué; autorisation regroupée du propriétaire en attente. Backups S1/S2 23:00/23:05 UTC sont vérifiés sans échec de checksum.
- node-2 : agrégat de lecture au 2026-12-26 : 160 répertoires run, 159 started, 158 finished, 153 configs; le producteur a davantage de données que le snapshot staging. La plupart des configs sont healthy_variable; pas de littéral CF6C dans les configs parcourues. Node-0 ne peut pas se connecter en SSH à node-2 et le compte courant ne peut pas lire le spool; automatisation sync bloquée sur un canal restreint à convenir avec M1.
- CF6C ne figure pas dans les champs run_id/scenario/target/config_hash/expected_symptoms examinés du staging/DB. Le candidat container_failure_validation est en validation-only (4 fenêtres, dont 1 partial), mais son lien à CF6C n’est pas prouvé et il reste hors dataset/import jusqu’à confirmation M1/M3.
- Aucune donnée n’a été modifiée. Pas de test de panne sur PostgreSQL de production. Pas de secret, archive ou clé affiché.
- Une ancienne preuve ETL de reprise après perte Prometheus indique 6 fenêtres, 24 feature rows, 18 valid (75 %) et 6 partial. C’est une observation de reprise après incident, pas un essai de couverture saine ≥95 %.

## Tests et preuves déjà réalisés (non relancés pour cette analyse)

- Branche backup/restore : 6 tests offsite; data/ETL 209 passés et 10 tests PostgreSQL ignorés en mode unitaire; migrations 001–005, smoke SQL, test ETL integration 1 et repository 9 passés en PostgreSQL jetable sur port 25432.
- Retention : 6/6; scénarios jetables disque et indisponibilité/récupération DB passés.
- Restore indépendante : backup aiops-20261226T210000Z-1846003, SHA-256 validé, 8 tables, 35 336 feature rows, 2 cursors, droits applicatifs conservés, secrets exclus; RPO 1315.519 s / RTO 10 s.
- Branche #74 : 16 tests normalisation/jitter; 207 tests data/ETL; 10 tests PostgreSQL ignorés; Ruff F sur les trois fichiers Python passés.
- ML : Ruff et 338 tests passés, 7 ignorés. API : 168 passés, 24 ignorés. Infrastructure Compose/promtool/build validés.
- Le conteneur PostgreSQL local préexistant sur 15432 a été préservé; tests PostgreSQL sur port 25432.

## PR et revue vérifiées le 2026-12-26

| PR | État actuel | Action requise / proposition |
|---|---|---|
| #62 | Ouverte, CLEAN, reviewDecision APPROVED, head 7df627b; checks 5/5 verts au run 52017985514; reviewers M3 (aliiios) et M4 (ilyasZAOUIA) demandés | Aucun nouveau test restore relancé. Attendre les revues; ne pas merger.
| #74 | Ouverte, CLEAN, head 0ebc762; checks 5/5 verts au run 52014535157; reviewer M3 demandé | Attendre validation sémantique counts par M3.
| #68 | Ouverte, CLEAN, head 0c8a215; checks 5/5 verts, review CHANGES_REQUESTED M1 | Demande M1 sur scénario d’origine contre healthy-only et test régression fault étiqueté normal toujours ouverte. Proposition M2 : REQUEST_CHANGES après inspection; ne pas publier sans accord.
| #69 | Ouverte, CLEAN, head ee11b17; checks 5/5 verts, review CHANGES_REQUESTED M1 | Demande M1 de rejeter IsolationForest non entraîné au démarrage + test régression toujours ouverte. Proposition : REQUEST_CHANGES après inspection; ne pas publier sans accord.
| #73 | Ouverte, CLEAN, head 0504f37; checks 5/5 verts, reviewer M2 demandé, aucune review | M1 CD2/CD3; tests déclarés mockés, publication/scanning live non vérifiés. Proposition COMMENT avec cette limite si les diffs restent conformes; ne pas publier sans accord.

#74 description et demande M3 documentées. Aucune review #68/#69/#73 n’a été publiée par M2.

## Dépendances et blocages

- M1 : labels/cibles Prometheus, règles/scrape, réseau, interprétation de santé/fraîcheur ETL, runs autorisés et limites du lab. Pour #8, preuves de reprise, restart exporter, overhead et réseau négatif sur clone.
- M3 : sémantique de counts, history/lookback/horizon, validation du split/J10, modèle de lecture et acceptation de la copie dataset sur S2.
- M4 : rôles, vues/features, incident worker, représentation de santé et lecture des preuves DR.
- Blocage technique #15 : décision d’interface et de scraping de santé ETL; le processus batch actuel ne sert pas HTTP.
- Blocage #13/#16 : runs approuvés/jeu final et attentes de format du data card/bilan.

## Prochaines étapes ordonnées

1. Obtenir la décision regroupée sur l’import CloudLab des 149 enregistrements (148 insertions et 1 mise à jour); préserver le cas validation-only jusqu’à confirmation CF6C.
2. Obtenir la revue M3 de #74 et valider le contrat counts; suivre CI de la PR.
3. Cadrer la télémétrie ETL avec M1/M4, puis fermer l’écart /health, /metrics et healthcheck sans refaire le worker existant.
4. Coordonner les runs M2 disk/DB jetables et l’apport M1/M3 au dataset J10; produire manifest, splits, audit de fuite et mesure réelle.
5. Produire le nouveau dataset immuable et vérifier son transfert au chemin node-1 déjà convenu; exclure CF6C du training et faire valider tout usage validation/test par M1/M3.
6. Développer l’automatisation sur une branche M2 dédiée; M1 doit fournir un canal sync restreint depuis node-2. Demander une autorisation séparée avant installation/activation CloudLab.
7. Mesurer couverture saine, lag p95, stale, replay sans doublon et conserver les dénominateurs; ne pas substituer les tests unitaires à ces mesures.
8. Obtenir les revues M3/M4 de #62; conserver les preuves existantes, ne modifier pas la production et ne fusionner aucune PR.
9. Compléter data card, bilan individuel et preuve de démo J13/J14 à partir de résultats existants; appliquer le format de cours lorsque fourni.

## Historique

- 2026-12-26 : analyse intégrale du cadrage officiel 21 pages; inventaire GitHub/branches/worktrees et comparaison des livrables M2.
- 2026-12-26 : rédigé docs/m2/PLAN.md et ajouté AGENTS.md M2, fondés sur les écarts observés. Le plan sépare les exigences déjà validées, partielles et non mesurées.
- 2026-12-26 : audit staging ground truth et vérification read-only DB/backup/node-1; correction du chemin dataset consommateur; aucune écriture DB ni publication. GitHub CLI authentifié comme Andahmou-Mouatassime.
- 2026-12-26 : demandé reviewers M3/M4 à #62 et reviewer M3 à #74; #68/#69 changerequests restent ouverts; aucun avis ni merge émis. Relecture des diffs confirme l’absence des deux tests de régression demandés dans #68/#69; #73 contient un pipeline de promotion par digest mais validation live non effectuée. Checks actuels #62/#74/#68/#69/#73 sont 5/5 verts.
- 2026-12-26 : suivi copié dans la branche isolée feat/m2-ground-truth-sync; worktree sous /tmp/aiops-pfs-m2-ground-truth-sync, base origin/main b3917a2; suivi committé (33d7a2c) et branche poussée sans force-push. Aucun fichier de la PR #62 n’a été modifié après ce transfert. Le PR #13 dédié reste à ouvrir après code et tests de l’automatisation.

## Résultats du 2026-12-27 — import, candidat et automatisation

### Import et réconciliation réelle

- Revalidation de l’inventaire source : 453/453 checksums; 150 UUID uniques.
  L’import transactionnel a sélectionné 149 runs valides : 148 insertions et
  une transition `running → done`; aucun conflit, 0 ignoré dans le lot choisi.
  Le run `validation-only` a été explicitement exclu; sources conservées.
- Rejeu avec le même importer : 0 insertions, 0 mises à jour, 149 inchangés.
  Après l’opération, DB : `done=151`, `aborted=5`, `running=0`. Les 4 runs
  interrupted sont `aborted`; le seul `running` visé est passé à `done`.
- Comptes après réconciliation du lot : 145 `done` et 4 `aborted`; 1 statut
  `running` déjà présent avant l’opération a été mis à jour. Le staging contient
  aussi 1 validation-only laissé hors import. Aucun cas CF6C n’a été déclaré
  identifié.
- Backups S1/S2 les plus récents contrôlés : sommes vérifiées. L’import n’a
  supprimé ni déplacé les fichiers source. Aucun autre changement DB n’a été
  fait.

### Dataset candidat livré à M3

- Version immuable `cloudlab-lab-api-20261227-candidate-v1`, publiée sur node-0
  puis copiée au chemin consommateur existant sur node-1.
- SHA-256 du manifest :
  `356711682ae6ac1c5bac8b56ea7ebc3be984ccacad43c1c9df2f38118f2d403d`.
  Les 8 sommes de fichiers passent sur node-0 et node-1. Le loader exact de
  #68 (`0c8a215b48a4b40c0f1a4cd8a9616f11593aafdf`) accepte la copie.
- Snapshot : 8 904 windows source (8 903 valid, 1 partial); 77 partitionnées
  (train 10, validation 59, test 8), 8 827 auditées/exclues. Les partitions
  sont disjointes par run, chronologiques avec embargo 660 s; labels séparés
  des features. Aucun run importé n’est couvert par les 4 approbations
  existantes. Le candidat conserve le pilote et ne constitue pas le gel J10.
- Détail agrégé, dictionnaire, limites et checksums :
  `docs/m2/dataset-candidate-20261227.md` et
  `docs/m2/dataset_data_dictionary.md`; data card ajoutée dans
  `docs/m2/DATA_CARD.md`. Pas de données brutes CloudLab dans Git.

### Automatisation et validations locales

- Ajout en cours sur `feat/m2-ground-truth-sync` : sender rsync à destination
  unique, marqueurs `syncing/complete`, retry borné et sans suppression;
  worker transactionnel/idempotent avec verrou concurrent, vérification,
  quarantaine non destructive, logs structurés et métriques textfile;
  modèles systemd service/timer non installés. Configuration attendue de M1
  documentée dans `docs/m2/ground_truth_automation.md`.
- `python3 -m unittest discover -s tests/data -p 'test_*.py' -v` : 216 tests
  passés; 10 tests PostgreSQL ignorés car l’intégration locale est désactivée.
  L’import CloudLab transactionnel et son rejeu ont été vérifiés séparément.
- `python3 -m py_compile` sur sender, worker et tests : passé.
- `systemd-analyze verify` sur service/timer : passé. Rien n’a été installé ni
  activé sur CloudLab. Ruff n’est pas disponible dans l’environnement local.

### Revues GitHub et état

- HEAD actuel vérifié : #62 `7df627b`, ouverte, mergeable, review decision
  APPROVED; aucune fusion. #74 `0ebc762`, ouverte et mergeable; revue M3 encore
  attendue.
- Après vérification des défauts sur les derniers HEAD, M2 a publié
  REQUEST_CHANGES sur #68 (`0c8a215`) et #69 (`ee11b17`), avec références aux
  validateurs/tests concernés; commentaire constructif #73 (`0504f37`) sur les
  validations simulées et le smoke live manquant. Aucun merge effectué.
- Authentification `gh` vérifiée sous `Andahmou-Mouatassime` le 2026-12-27.
- PR #75 ouverte sur `feat/m2-ground-truth-sync` pour #13 et porte les docs
  techniques M2 de #16; HEAD `45a8643`. Elle présente le
  candidat comme provisoire; issue #13 à garder ouverte tant que l’apport M1,
  les approbations M1/M3, l’intégration infra et le gel J10 ne sont pas validés.
- Docs #16 complétés en version technique provisoire : data card, dictionnaire,
  runbook de synchronisation/import, synthèse de validation backup/restore et
  bilan individuel. Le gabarit académique final reste à demander.
- CI PR #75, run `52036747205`, terminée 5/5 verte : ML, API, Infrastructure,
  PostgreSQL integration et Data. La CI PostgreSQL a réussi même si les 10
  tests de repository étaient ignorés dans le run local sans DB.
- Prochaine étape :
  demander à M1 le compte/chemin sender, restriction rrsync, propriétaire du
  staging, textfile collector et rythme. Demander à M1/M3 les approbations et
  le mapping CF6C. Le timer attend une validation d’infrastructure distincte.

## Documentation M2 — issue #16 (2026-12-27)

- Data card et dictionnaire du candidat 2026-12-27 décrivent 77 fenêtres,
  8 827 exclusions, SHA-256 du manifest, contrôles et approbations manquantes.
- Le runbook ETL décrit le pipeline actuel; `ground_truth_automation.md`
  documente le protocole rsync restreint, retry, validation, quarantaine,
  compte/configuration attendus et absence d’activation CloudLab.
- `backup_restore_validation.md` consigne les résultats réels sans recopier
  les scripts/runbook détaillés de #62 : checksum, 8 tables, 35 336 feature
  rows, 2 cursors, grants, RPO 1 315.519 s et RTO 10 s. #62 reste non fusionnée.
- `individual-report.md` distingue implémenté, testé, validé en environnement,
  limites et étapes à suivre. Il est technique; le gabarit de cours n’est pas
  présent dans le dépôt.
- Aucun dump, clé, credential, source brute ou contenu de run n’est ajouté.

## Issue #15 — observabilité ETL (2026-12-27)

- Branche dédiée `feat/m2-etl-observability` issue de `origin/main` b3917a2;
  commits `9925d4e` (implémentation/tests) et `edcf0d9` (docs scrape/runbook).
- PR #76 ouverte, mergeable, revue M1 demandée. CI run `52036490106` passée
  5/5, dont l’intégration PostgreSQL isolée. Aucun merge ni déploiement CloudLab.
- Le worker continu sert `/health` et `/metrics` sur le port interne 9108.
  `/health` dépend du dernier cycle, de PostgreSQL/Prometheus observés et du
  stale à 120 s; les compteurs distinguent lignes insert/update; le cursor,
  lag, durées et erreurs sont exposés. Compose ne publie pas de port host.
- Tests locaux : 209 passés, 10 intégrations PostgreSQL ignorées car aucun
  secret de test configuré. L’essai local manuel contre le conteneur disposable
  15432 n’a pas pu s’authentifier et n’a écrit aucune donnée. La CI PostgreSQL
  a passé. Image Docker construite localement; `--help` smoke et `compose
  config` validés.
- M1 doit confirmer le réseau partagé et la config de scrape pour `etl:9108`,
  les labels et intervalle. Sans cette intégration, l’endpoint est testé local
  mais pas observé par Prometheus CloudLab.
- Reviewer M1 `ElmahdiAmmari` demandé sur #76; aucun changement n’a été déployé.

## Corrections de revue et dataset — 2026-12-27

- #75 : M1/M3 ont demandé une lecture de génération cohérente. Le worker copie
  uniquement les metadata autorisées vers un snapshot privé, compare SHA-256
  avant/après copie, revérifie `sync_id` et état `complete`, puis valide
  l’inventaire du snapshot avant tout appel à PostgreSQL. Changement de
  génération, fichier copié avec hash différent ou inventaire incohérent
  rejettent le snapshot. L’upsert existant reste transactionnel/idempotent.
- #75 : régressions couvrant changement de génération pendant la copie,
  corruption de copie, absence d’import DB avant validation, exclusion CF6C
  des trois partitions et conservation de ses métadonnées dans le manifest.
  `unittest discover -s tests/data -p 'test_*.py'` : 220 tests passés,
  10 ignorés (tests PostgreSQL désactivés). Le test M1 `test_m2_sync.py`,
  exécuté avec le code worker #75 sur `PYTHONPATH` et rsync/rrsync locaux,
  passe 9/9; DB mockée, aucun SSH/CloudLab. `git diff --check` passe.
- #76 : un cycle `start=None` ne modifie plus l’état de disponibilité Prometheus
  ni `prometheus_last_observed`. Toute requête réussie ou échouée met à jour
  l’état up/down et son timestamp; un cycle sans requête conserve up/down/unknown.
  `unittest discover -s tests/data -p 'test_*.py'` : 212 tests passés,
  10 ignorés. `git diff --check` passe.
- Le venv isolé `~/Projects/aiops-pfs/.venv` ne contenait pas psycopg. Les
  dépendances déclarées dans `data/etl/requirements.txt` ont été installées
  dans ce venv; aucun fichier de dépendances du dépôt ni environnement de
  production n’a été modifié.
- CF6C est identifié par M1 comme `88cf4ab0-130c-464b-80b0-e3dc54e69e1e` et
  routé par le sender #77 vers `.audit/<uuid>`. Le dataset candidat publié
  avant cette clarification reste intact. Les futurs splits excluent ce run
  même si une approbation existe; le futur manifest consigne l’ID, raison,
  target, scenario, statut, intervalle et config hash.
- Dataset J10 final toujours bloqué : il manque les approbations par run avec
  evidence_ref/config_hash vérifié et phases UTC; les run IDs/répétitions
  indépendants couvrant host et lab_api et les scénarios healthy, CPU, RAM,
  réseau, disque et interruption; les cibles/labels M1/M3; les bornes exactes
  des périodes train/validation/test et seuils de couverture acceptables. Le
  protocole #70 recommande initialement au moins trois runs par scénario et
  partition d’évaluation mais précise que ce n’est pas une garantie statistique.
- #77 review M2 : REQUEST_CHANGES soumis. Sa branche retire le plafonnement
  `counts <= 4` et le warning de jitter déjà fusionnés via #74. Les cinq CI
  jobs #77 passaient, mais ne détectaient pas cette régression. Transport,
  marqueurs et exclusion sender CF6C sont compatibles sous l’unique service
  systemd documenté.
- Code/tests #75 commit `dff579a` (`fix(m2): import stable ground truth generations`);
  documents M2 de cette mise à jour committés dans `cb66c94`. Code/tests #76
  commit `fcb37bf`, documentation ETL `440f03b`; les deux
  commits #76 préservent up/down/unknown et documentent le timestamp d’observation.
- #62 est approuvée par M1 et M3; aucune review M4 n’est visible, donc la PR
  n’est pas prête à fusionner. #68 et #69 n’ont pas de commit après les demandes
  de changement observées (heads `0c8a215` et `ee11b17`). #70 reste ouverte,
  approved M1 et CI verte. #73 reste commentée côté M2; M1 réserve le scan
  Trivy/GHCR/digest au premier release contrôlé. #74 est fusionnée.
- Aucun dataset immuable, PostgreSQL CloudLab, déploiement, PR fusionnée ou
  branche d’un autre owner n’a été modifié.
