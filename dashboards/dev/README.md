# Grafana en local (developpement des dashboards) — M4

Grafana tourne **temporairement sur le PC** pour construire et tester les dashboards.
Les fichiers sont les memes que ceux qui seront deployes sur node0 (S1).

- `../provisioning/datasources/prometheus.yml` : source Prometheus (`PROMETHEUS_URL`)
- `../provisioning/dashboards/aiops.yml` : chargement des dashboards depuis `../dashboards/`
- `../provisioning/datasources/postgres.yml` : source PostgreSQL en lecture seule (`AIOPS_PG_*`)
- `../dashboards/aiops-overview.json` : dashboard "AIOps — Vue globale"
- `../dashboards/aiops-host-detail.json` : detail d'un serveur
- `../dashboards/aiops-incidents.json` : dashboard "AIOps — Incidents et ML" (PostgreSQL + Prometheus)

## Lancer

1. Tunnel SSH (fenetre 1, laisser ouverte) :
   `ssh -i <cle> -N -L 9090:localhost:9090 rssp@c220g1-031119.wisc.cloudlab.us`
2. Grafana (fenetre 2) :
   `powershell -ExecutionPolicy Bypass -File dashboards\dev\start-grafana-local.ps1`
3. Navigateur : http://127.0.0.1:3000 -> dossier **AIOps**.

### Dashboard "Incidents et ML" (PostgreSQL)

Grafana lit uniquement les **vues** `v_incidents` et `v_results` avec un compte membre du role
`aiops_grafana` (migrations M2 003/004) : il ne peut rien modifier.

1. 2e tunnel SSH vers PostgreSQL (quand la base est deployee sur S1) :
   `ssh -i <cle> -N -L 5432:localhost:5432 rssp@c220g1-031119.wisc.cloudlab.us`
2. Avant de lancer le script (jamais dans Git) :
   `$env:AIOPS_PG_GRAFANA_USER = "..." ; $env:AIOPS_PG_GRAFANA_PASSWORD = "..."`
3. Sans base accessible, ce dashboard affiche une erreur de source : c'est normal.

Verification automatique : `tests/api/test_dashboards.py` (avec `AIOPS_TEST_DATABASE_URL`, chaque
requete SQL des dashboards est executee avec le role `aiops_grafana`).

Securite : Grafana n'ecoute que sur 127.0.0.1 ; Prometheus n'est jamais expose, il passe par le tunnel SSH.
Les donnees locales de Grafana sont dans `%USERPROFILE%\aiops-grafana-data` (hors depot).
