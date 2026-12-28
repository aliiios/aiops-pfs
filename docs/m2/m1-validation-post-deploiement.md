# Validation M2 après les déploiements M1

La PR [#77](https://github.com/aliiios/aiops-pfs/pull/77) est intégrée
à `d11600d`. L’installation sur CloudLab et le transfert ponctuel
attendent la coordination avec M1 et l’autorisation d’intervention.

Les révisions `e63518c` de [#82](https://github.com/aliiios/aiops-pfs/pull/82)
et `c23cd3e` de [#88](https://github.com/aliiios/aiops-pfs/pull/88) ont
passé les tests simulés et promtool ensemble sur main `7c26b5e`.
Le scrape attend leur intégration coordonnée et la vérification réelle
des samples ETL après reload.

## Synchronisation des runs

1. Avant activation du timer, vérifier le compte d’exécution, les chemins
   de lock et de snapshot effectivement accessibles, la lecture des
   métadonnées protégées et le transport sous le compte SSH restreint.
   Identifier le seul sender autorisé et confirmer que les commandes
   manuelles suivent le même verrou et le même cycle.
2. M1 exécute un transfert ponctuel coordonné depuis le service réel.
   Garder une preuve horodatée des états `syncing` puis `complete`, du
   même `sync_id`, du compte de répertoires UUID et des hashes entre
   snapshot et inbox. Vérifier l’absence de CF6C dans l’inventaire
   importable et sa présence dans l’audit s’il est dans la source.
3. M2 confirme le chemin d’inbox résolu et la lecture depuis le conteneur
   sans secrets, puis fait un dry-run de réconciliation. Comparer les UUID
   existants et nouveaux, rejeter tout écart de génération ou inventaire
   et valider l’idempotence sur les runs déjà présents. Garder les écritures
   PostgreSQL et l’activation des timers soumises à leur autorisation.
   Un échec après `syncing` suspend l’import jusqu’à une génération complète.
4. Après activation autorisée, suivre le succès du transport, son heure et
   l’état du worker séparément. En cas d’écart, demander à M1 de suspendre
   le timer, laisser finir le service et conserver le staging et les
   preuves pour réconciliation.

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
