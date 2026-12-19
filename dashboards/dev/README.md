# Grafana en local (developpement des dashboards) — M4

Grafana tourne **temporairement sur le PC** pour construire et tester les dashboards.
Les fichiers sont les memes que ceux qui seront deployes sur node0 (S1).

- `../provisioning/datasources/prometheus.yml` : source Prometheus (`PROMETHEUS_URL`)
- `../provisioning/dashboards/aiops.yml` : chargement des dashboards depuis `../dashboards/`
- `../dashboards/aiops-overview.json` : dashboard "AIOps — Vue globale"

## Lancer

1. Tunnel SSH (fenetre 1, laisser ouverte) :
   `ssh -i <cle> -N -L 9090:localhost:9090 rssp@c220g1-031119.wisc.cloudlab.us`
2. Grafana (fenetre 2) :
   `powershell -ExecutionPolicy Bypass -File dashboards\dev\start-grafana-local.ps1`
3. Navigateur : http://127.0.0.1:3000 -> dossier **AIOps**.

Securite : Grafana n'ecoute que sur 127.0.0.1 ; Prometheus n'est jamais expose, il passe par le tunnel SSH.
Les donnees locales de Grafana sont dans `%USERPROFILE%\aiops-grafana-data` (hors depot).
