# Validation M2 après les déploiements M1

La PR [#77](https://github.com/aliiios/aiops-pfs/pull/77) est intégrée
à `d11600d`. Le sender et le relais M1, ainsi que le worker et ses
unités M2, sont installés sur CloudLab au 29 décembre 2026. Les services
d’import et les timers restent inactifs. Le premier transfert coordonné,
l’autorisation SQL et le rejeu restent à réaliser.
[Reçu du staging et de la sonde](evidence/ground-truth-staging-20261229.json).

Les révisions `e63518c` de [#82](https://github.com/aliiios/aiops-pfs/pull/82)
et `c23cd3e` de [#88](https://github.com/aliiios/aiops-pfs/pull/88) ont
passé les tests simulés et promtool ensemble sur main `7c26b5e`.
Le scrape a été confirmé UP sur CloudLab après leur intégration.
[Relevé du 29 décembre](evidence/cloudlab-m2-followup-20261229.json).

## Synchronisation des runs

1. **M1, préparation approuvée.** Depuis le commit d’intégration retenu,
   suivre le [playbook #77](../m1/m2-sync.md) avec `--check` puis avec
   l’autorisation d’installation. Relever hôtes, versions et UTC.
   Vérifier la clé d’hôte épinglée, le sender `aiops-sync` sur node2, la
   commande forcée `rrsync` du receveur `aiops-ingest` sur node0, le
   staging physique `/srv/aiops/m2/incoming` et son lien logique
   `/srv/aiops/m2/ground-truth/incoming`. Vérifier le lecteur `rssp`
   et le bind en lecture seule du worker. Garder les deux timers
   inactifs et utiliser un seul sender. Les unités M2 sont dans
   [data/deploy/s1](../../data/deploy/s1/).
2. **M1, transfert ponctuel autorisé sur node2.** Lancer
   `sudo systemctl start aiops-m2-sync.service`. Relever le résultat
   de l’unité et les événements UTC. Observer le marqueur
   `.sync-state.json` sur node0, idéalement aussi pendant le transfert.
   Consigner `syncing → complete` et le même `sync_id` si les deux
   états ont été vus. Exiger un état final `complete`, des timestamps
   compatibles avec l’essai et le nombre exact de répertoires UUID
   importables. Comparer chaque fichier de la liste autorisée au
   manifest source de la génération, y compris le hash de config.
   Vérifier CF6C hors de l’inventaire et sous `.audit/<uuid>/` si
   présent sur la source. Conserver le premier inventaire et le reçu.
3. **M2, réconciliation sans écriture.** Maintenir le sender arrêté
   pendant la lecture. Copier la génération dans un snapshot privé,
   comparer les empreintes et relire le marqueur avant de valider
   l’inventaire. Utiliser le venv ETL avec
   `python -m data.datasets.import_runs "$SNAPSHOT"` pour valider les
   métadonnées sans connexion SQL. Avec les UUID du snapshot et le
   compte de lecture existant, comparer dans une transaction
   `BEGIN READ ONLY` les lignes de `experiment_runs` par UUID, cible,
   scénario, bornes UTC, statut et hash. Prévoir les insertions,
   transitions autorisées, inchangés et conflits. Arrêter à l’écart
   de génération, à un conflit ou si l’autorisation ne couvre pas
   toute la génération. Le service standard traite l’inventaire entier.
4. **M2, import et rejeu après autorisation SQL explicite.** Vérifier
   le backup récent et conserver le même inventaire et les mêmes
   hashes. Sur node0 lancer
   `sudo systemctl start aiops-m2-ground-truth-import.service`.
   Relever le journal et confirmer en lecture seule les comptes
   attendus. Rejouer exactement la même génération avec la même unité.
   Exiger 0 insertion, 0 update, tous les UUID valides inchangés et
   les mêmes lignes/statuts en lecture seule. Un service terminé
   avec un événement `ground_truth_import_skipped` ne valide pas le rejeu.
5. **M1/M2, collecte puis planification après accord.** Vérifier le
   collecteur textfile approuvé sur node0 et node2. Sur node0, lancer
   `sudo systemctl start aiops-m2-metrics.service` pour contrôler le
   relais, puis activer `aiops-m2-metrics.path` après autorisation.
   Comparer les valeurs exposées par node-exporter puis Prometheus :
   `aiops_metadata_sync_success` et
   `aiops_metadata_sync_last_attempt_seconds` sur node2,
   `aiops_ground_truth_sync_complete`,
   `aiops_ground_truth_sync_last_complete_timestamp_seconds`,
   `aiops_ground_truth_import_last_success_timestamp_seconds`,
   `aiops_ground_truth_import_error` et les comptes du lot sur node0.
   Contrôler que les horodatages avancent. Après accord, lancer
   `sudo systemctl enable --now aiops-m2-sync.timer` sur node2 et
   `sudo systemctl enable --now aiops-m2-ground-truth-import.timer`
   sur node0. Vérifier `systemctl list-timers` et deux cycles
   successifs, de cadence nominale cinq minutes. Si une génération
   reste incomplète ou diverge, arrêter les deux timers avec M1 et
   laisser finir les unités en cours. Conserver l’inbox et les preuves.

## Contrôle avant la première écriture

Après le one-shot M1, séparer les UUID présents sous `.audit/` des
UUID à la racine. Noter le `sync_id`, l’état complet et le dénominateur.
Recalculer le contenu des quatre fichiers autorisés par UUID côté source
et inbox. Si les deux états du marqueur ont été observés, ils doivent
partager le même `sync_id`. Si l’état `syncing` a été manqué, le
signaler dans le reçu et garder la preuve du `complete`, des hashes et
de la stabilité du snapshot. Un UUID attendu en audit, dont CF6C si
présent à la source, bloque le test s’il se trouve à la racine.

Le snapshot privé peut réutiliser `load_sync_state`, `run_directories`,
`copy_run_snapshot` et `validate_complete_run` du worker. Relire le
marqueur et l’inventaire après copie, puis passer le dry-run de l’étape 3.
Les UUID approuvés dans le catalogue ML et les quatre UUID held-out
ne changent pas du fait de ce test. Le reçu de réconciliation doit
nommer la génération, les UUID et les effets SQL attendus. Le service
standard traite tout le lot prêt de la génération. Une autorisation
partielle exige un snapshot par lot distinct, sans lancer ce service
sur un inventaire plus large. Revalider le backup S1/S2 et la génération
juste avant l’autorisation et l’exécution.

Le premier reçu métrique lit `aiops_sync.prom` sur S3 et
`ground_truth.prom` dans le répertoire privé M2 après l’opération
autorisée, puis rapproche le journal des compteurs et des horodatages
du lot. Le 29 décembre, les deux node-exporters n’avaient pas le flag
textfile actif. M1 doit coordonner l’application de son override et
la vérification du relais avant de conclure sur la remontée Prometheus.
Le contrôle direct des fichiers et du journal reste disponible.

## Retour arrière du staging M2

L’installation a ajouté uniquement `ground_truth_worker.py` et les
deux unités `aiops-m2-ground-truth-import.service` et `.timer`.
Elle a laissé les dépendances et le Compose effectif en place. Pour
annuler ce staging, confirmer d’abord que les deux unités sont inactives
et le timer désactivé. Vérifier les trois SHA-256 du reçu. Archiver les
trois fichiers avec leurs chemins et modes dans le répertoire protégé
nommé par le reçu sous `/var/backups`. Vérifier les copies avant de
retirer uniquement les trois entrées installées, puis exécuter
`systemctl daemon-reload` et contrôler `LoadState=not-found`.
Toute divergence d’empreinte ou unité active impose une réconciliation.
Conserver les fichiers M1, la génération, la quarantaine, l’état,
les métriques et toutes les données. Aucun rollback SQL ou redémarrage
n’est nécessaire pour annuler ce staging.

## Scrape ETL

1. M1 applique la configuration combinée et validée par promtool, puis
   conserve la référence de sauvegarde produite par le playbook. En cas
   d’échec, vérifier le rollback. Le runbook de déploiement M1 fournit
   également le mode de restauration explicite `prometheus_restore`.
2. Depuis le conteneur Prometheus sur S1, vérifier `/-/ready`, les jobs
   historiques dont `aiops-api`, les groupes de règles host/lab/incidents,
   et le nouveau target `etl:9108`. Attendre deux scrapes et vérifier
   `up{job="etl"} == 1` et des samples frais sur les séries ETL. Vérifier
   aussi que le port hôte 9108 reste absent des bindings de l’ETL.
3. Dans chaque période saine qualifiée, échantillonner à cadence fixe
   `aiops_etl_ingestion_lag_seconds`,
   `aiops_etl_cursor_freshness_seconds` et
   `timestamp(aiops_etl_ingestion_lag_seconds)` avec `up{job="etl"}`.
   Exclure les valeurs reportées d’un scrape précédent, consigner les
   slots attendus/manquants et appliquer le
   [protocole sain](etl-healthy-validation.md).
   Vérifier la couverture persistée par cible et tenir séparément
   fraîcheur, délai d’arrivée SQL et p95 du lag d’ingestion.

## Implications M2 du scénario disque #83

Le contrat actuel associe `disk_pct` au profil host avec le mount
`/srv/aiops`. `s3.lab-api` n’a pas de `disk_pct` applicable. M2 a besoin
d’un filesystem réellement isolé et d’un mapping recording rule → mount
→ target/profile convenu avec M1/M3. Le quota 32 Mio de la fixture de
résilience fournit une preuve de protection locale.

Conserver l’UUID, target et mount exacts, config hash, bornes UTC des
phases, baseline/peak et preuve de récupération. L’évaluation du forecast
exige six fenêtres consécutives et la valeur cible à +300 s dans le même
segment éligible et la même partition. Une expérience de capacité sur le
filesystem partagé ou S1 reste hors périmètre M2.

## Première mesure sur une période saine qualifiée

Les 190 063/190 080 samples de règles de #84 concernent `s3.lab-api`
et le lot de 161 candidats présélectionnés. Après #87, quatre runs sains
ont 237/237 fenêtres persistées valides. Ces observations permettent
de cadrer le dénominateur et le profil du prochain essai. Pour commencer
une mesure d’acceptation, M1 confirme un intervalle entièrement sain
fixé avant observation, avec UUID, cible, config hash et charge vérifiée.
M2 compte les fenêtres attendues en SQL READ ONLY selon le protocole
et remonte aussi les absences, partial et missing.

Le backend ETL expose déjà la jauge de lag. Après activation de
#82/#88, échantillonner avec la cadence et les contrôles de fraîcheur
du [protocole sain](etl-healthy-validation.md). Si le scrape partagé
attend encore son autorisation, utiliser le chemin interne existant
en lecture seule avec le même horodatage, la même cadence et une
preuve indépendante de succès du cycle. Consigner le nombre de slots
attendus, frais et absents avant le calcul du p95 ≤90 s. Les dossiers
#91/#92 ne fournissent aucune série de lag corrélée à un run sain.
