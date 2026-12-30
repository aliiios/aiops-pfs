# Reprise CloudLab M2 après les fusions du 28 décembre

Relevés du 28 décembre 2026 à 23:34–23:36 UTC. Base GitHub `4b17c9c`.
Les requêtes SQL sont en `BEGIN READ ONLY`. Aucun service, ACL, volume,
job ou dataset n’a été modifié. [Relevé agrégé](evidence/cloudlab-rollout-20261228-2334.json).

| Contrôle | Observation |
|---|---|
| #82/#88 | Fusionnées par `9067575` et `3ee413e`. Prometheus expose toujours 11 cibles. Aucun job ETL ni échantillon du lag dans Prometheus. Le groupe de santé de #88 est absent. |
| ETL direct | `/health` et `/metrics` à HTTP 200, stale=0, lag instantané de 0 s, 1 686 cycles réussis et zéro erreur. |
| M4 | `up{job="aiops-api"}=1`, trois règles incidents à `ok`, Alertmanager déclaré à `alertmanager:9093`. `/-/ready` répond sur S1 et depuis le conteneur Prometheus. |
| #77 | Fusionnée par `d11600d`. Sender et timer absents sur node2. Worker, relais, path et timer associés absents sur node0. Inbox physique, lien logique et marqueurs absents. Le dernier snapshot manuel vérifié reste la [preuve de 18:24 UTC](cloudlab-validation-20261228.md). |
| PostgreSQL | 47 480 clés distinctes sur 47 480 features. 178 runs `done`, 5 `aborted`, zéro CF6C. Les deux cursors ont avancé depuis 18:27 UTC et atteignent 23:35 (ETL) et 23:31 (incident) au relevé. |

La table `analysis_results` est vide. Le worker incident attend jusqu’à
trois minutes après la fin de fenêtre pour laisser M3 produire les résultats,
puis valide la fenêtre à son prochain cycle. Une fenêtre sans résultat ML
reste sans décision ML. La disponibilité continue d’être suivie par les
sondes M4. Ce délai attendu explique l’écart entre les deux cursors.

## Prochaine intervention coordonnée

- **M1** prépare le déploiement issu de main avec le playbook
  `infra/ansible/deploy-prometheus.yml`, la validation promtool et le
  snapshot de retour. Conserver le TSDB et les groupes M4. Après reload,
  relever les 12 cibles attendues, `etl:9108` UP et deux échantillons
  ETL frais successifs. Contrôler aussi le groupe de santé et les
  enregistrements dépendances, lag, âge du cursor et stale.
- **M4/M1** exécutent sur node0, via un checkout M4 vérifié,
  `bash deploy/m4/node0/live-check.sh` avant et après chaque reload ou
  rollback autorisé. Conserver l’heure UTC, le code de retour et le
  relevé sans secret. Le script contrôle les services, l’API,
  Prometheus, la destination Alertmanager et la chaîne de notification.
- **M1/M2** séparent la préparation de #77 (clé restreinte, inbox,
  worker et collecteur) du transfert ponctuel, de l’autorisation SQL
  et de l’activation des timers. Suivre la
  [procédure existante](m1-validation-post-deploiement.md#synchronisation-des-runs).
  Le [lot de 24 UUID](import-plan-24-20261228.md) définit une autorisation
  possible de périmètre exact. Le worker standard traite une génération
  entière et ne doit pas servir d’import sélectif.

## Incrément opérationnel et J10

Les six nouvelles fins `healthy_variable` sur node2 couvrent
17:34:05–23:34:37 UTC sur `s3.lab-api`. Les résumés k6 rattachés à ces UUID
enregistrent zéro échec sur 140 579 requêtes.
SQL compte 354/354 fenêtres `valid`, sans partial, missing ni absence.
Sur 354/354 créneaux associés aux commits, le p95
`latest_closed − checkpoint_after` est de 0 s pour chacun de ces six
candidats. Le calcul réutilise le protocole précédent et les journaux
du processus ETL. Il s’agit d’une mesure rétrospective techniquement
corroborée. La désignation préalable d’une période saine, les preuves
d’absence de maintenance et le scrape partagé restent à valider.

Au total, les 24 UUID sont absents de PostgreSQL et couvrent
1 417/1 417 fenêtres ETL valides. Aucun répertoire `host-runs` sur
S1/S2/S3. Aucun nouveau réseau, disque ou interruption d’application
n’apparaît dans l’incrément S3. Le cas d’interruption #87 conserve
quatre fenêtres fault partielles. #96 est un scénario revu sur code,
et la pente projetée sous le seuil ne démontre aucun franchissement
de 80 %. #101 fournit un mécanisme de collecte et de remise, avec
qualification et preuve live encore attendues.
