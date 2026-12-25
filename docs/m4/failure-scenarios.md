# Matrice des scénarios de panne (M4)

Pour chaque panne : ce que le système **doit** faire, le test automatique qui le **prouve**, et la
commande pour le **montrer** sur node0 pendant la démo.

Règle commune : **en cas de doute, on ne déclare jamais un retour à la normale.** Une donnée
manquante rend un incident `unknown`, jamais `resolved`.

| # | Panne | Comportement attendu | Preuve automatique (`tests/api/`) |
|---|-------|----------------------|-----------------------------------|
| 1 | **Application cible arrêtée** (sonde blackbox en échec) | Après 3 minutes d'échec consécutives : incident `availability` ouvert. Résolu après 3 minutes saines. Jamais pour une cible `*.host`. | `test_availability.py` (PR #64) ; `test_blackbox_probe.py::test_app_incident_stays_open_when_blackbox_fails` |
| 2 | **Moteur ML arrêté** | Le worker attend le ML 3 min, puis la fenêtre manque : incident actif → `unknown`, jamais résolu. Pas d'incident créé à partir de rien. | `test_incident_persistence.py::test_ml_stopped_window_becomes_missing_after_wait`, `test_worker_waits_for_late_ml_instead_of_judging_missing`, `test_late_ml_anomaly_is_not_missed` |
| 3 | **Prometheus arrêté** | La sonde répond `unknown` (ni ok, ni échec) : un incident d'application ne peut pas être résolu ; aucun incident `availability` n'est ouvert sur une absence de preuve. | `test_blackbox_probe.py::test_unreachable_prometheus_is_unknown`, `test_slow_prometheus_times_out_to_unknown`, `test_no_evidence_is_unknown_never_ok` ; `test_incident_worker.py::test_unknown_probe_prevents_resolution` |
| 4 | **PostgreSQL arrêté** | API : `/ready` et les routes de lecture → 503 (jamais une liste vide). Webhook → 503, Alertmanager renvoie l'alerte plus tard. Worker : rien n'est écrit pour la fenêtre (ROLLBACK), il reprend au redémarrage de la base et rattrape les fenêtres manquées (30 au plus). | `test_postgres.py::test_unreachable_database_is_503_never_an_empty_list`, `test_failed_window_is_fully_rolled_back`, `test_restart_after_downtime_catches_up_missed_windows` ; `test_notifications.py::test_database_unreachable_is_503_so_alertmanager_retries` |
| 5 | **Worker redémarré / deux workers lancés** | Pas de fenêtre traitée deux fois ; la série de fenêtres normales est conservée ; un 2e worker reste en attente (verrou PostgreSQL) et n'écrit rien. | `test_postgres.py::test_restart_keeps_streak_and_never_replays`, `test_only_one_worker_can_run_at_a_time` ; `test_incident_persistence.py::test_second_worker_without_lock_writes_nothing` |
| 6 | **Alerte reçue en double ou en retard** | Doublon ignoré (même empreinte) ; une notification tardive est rattachée à son propre épisode ; une notification ne ferme jamais un incident. | `test_postgres.py::test_delayed_notification_is_linked_to_its_own_episode`, `test_webhook_stores_receipts_linked_to_incident_and_never_closes_it` |
| 7 | **Jeton volé ou configuration oubliée** | Voir `security.md` : 401 / 403 / 503, jamais ouvert par défaut. | `test_security.py` |
| 8 | **Chaîne complète (E2E)** | Résultats ML réels → incident ouvert → résolu après 3 fenêtres saines ; scénario « flaky » sans faux incident. | `e2e_ml_to_incidents.py` (ML réel + worker + Prometheus simulé) : scénarios `flaky` et `outage` OK le 24/12/2026 |

## Démonstration sur node0

Les noms de conteneurs viennent de `docker compose -p aiops-m4 ps` (M4) et
`docker ps --filter label=com.docker.compose.project=aiops-s1` (M1). On arrête **un seul**
service à la fois et on le relance avant la panne suivante.

```bash
# Etat de reference
docker compose -p aiops-m4 ps
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/ready      # 200 attendu

# 3. Prometheus arrete (service de M1 : prevenir Mehdi avant)
docker stop aiops-s1-prometheus-1
docker compose -p aiops-m4 logs --since 3m incident-worker | tail -n 20
docker start aiops-s1-prometheus-1

# 4. Base injoignable pour l'API (on coupe l'API du reseau de donnees, la base de M2 reste intacte)
docker network disconnect aiops-m2-s1_data_network aiops-m4-aiops-api-1
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/ready      # 503 attendu
docker network connect aiops-m2-s1_data_network aiops-m4-aiops-api-1
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/ready      # 200 attendu

# 5. Redemarrage du worker
docker compose -p aiops-m4 restart incident-worker
docker compose -p aiops-m4 logs --since 2m incident-worker | tail -n 20
```

Les scénarios 1 et 2 dépendent des services de M1 (application cible) et de M3 (moteur ML) :
on les joue avec eux pendant la répétition de la démo.
