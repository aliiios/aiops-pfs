# Déploiement M4 sur S1 (node0) — guide pas à pas

Services : **API** (`aiops-api`), **worker d'incidents**, **Alertmanager**, **Grafana**.
Ils rejoignent le réseau Docker du projet M1 (`aiops-s1_default`) et, pour l'API, le worker et Grafana, le réseau
de la base de M2 (`aiops-m2-s1_data_network`, hôte `postgres:5432`) : tout le monde se trouve par son nom
(`prometheus:9090`, `blackbox:9115`, `aiops-api:8000`, `alertmanager:9093`).
Tous les ports sont publiés **uniquement sur 127.0.0.1** : on y accède par tunnel SSH.

```
Prometheus (M1) ──règles──> Alertmanager ──webhook + jeton──> API ──> notifications
     │                                                         │
     └── sonde Blackbox <── worker d'incidents ──> incidents ──┘──> Grafana (lecture seule)
                              ▲
                  analysis_results (ML, M3)
```

## 0. Prérequis (autres membres)

| Prérequis | Qui | Vérification |
|---|---|---|
| `infra/compose.s1.yml` lancé (Prometheus, Blackbox) | M1 | `sudo docker network ls \| grep aiops-s1_default` |
| PostgreSQL déployé, migrations **001 → 005** appliquées (✅ fait par M2) | M2 | `\dt` montre `incident_events` |
| Comptes `aiops_api_svc` (API + worker) et `aiops_grafana_svc` (Grafana) (✅ faits par M2) | M2 | `\du` |
| Réseau de la base `aiops-m2-s1_data_network` | M2 | `sudo docker network ls \| grep aiops-m2-s1_data_network` |
| Worker ML (#49) déployé | M3 | `analysis_results` se remplit chaque minute |
| Kit M4 copié depuis `origin/main` (section 1 bis) | M4 | `ls /srv/aiops/m4/project` |

**Emplacements sur node0** (vérifiés avec `docker inspect`, label `com.docker.compose.project.working_dir`) :
`/srv/aiops/project` = copie de M1 (`infra/`, `monitoring/`, **pas un dépôt Git**) ;
`/srv/aiops/m2/project/data` = M2 ; **`/srv/aiops/m4/project` = kit M4** (section 1 bis).

## 1. Secrets (une seule fois, hors dépôt)

```bash
sudo install -d -m 700 -o rssp /srv/aiops/secrets
cd /srv/aiops/secrets
printf '%s' "$(openssl rand -hex 32)" > aiops_webhook_token      # jeton Alertmanager -> API (>= 16 caractères)
printf '%s' "$(openssl rand -hex 32)" > aiops_read_token         # jeton de lecture GET /api/v1/* (différent du webhook)
printf '%s' "$(openssl rand -hex 16)" > grafana_admin_password
printf '%s' 'postgresql://aiops_api_svc:<mot_de_passe_donne_par_M2>@postgres:5432/aiops' > aiops_api_database_url
chmod 444 aiops_webhook_token aiops_read_token grafana_admin_password aiops_api_database_url
```

Le dossier est en `700` : personne d'autre que `rssp` ne peut l'ouvrir. Les fichiers sont en `444`
pour que les utilisateurs non-root des conteneurs (API : 10001, Alertmanager : nobody, Grafana : 472)
puissent lire le fichier monté.

## 1 bis. Copier le kit sur node0 (fichiers suivis par Git uniquement)

Sur le PC (PowerShell), depuis le dépôt à jour :

```powershell
git fetch origin
$c = git rev-parse --short origin/main
git archive --format=tar.gz -o "$env:USERPROFILE\Downloads\m4-kit-$c.tar.gz" origin/main api alerts dashboards deploy
scp -i <cle> "$env:USERPROFILE\Downloads\m4-kit-$c.tar.gz" rssp@<node0>:/tmp/m4-kit.tar.gz
```

Sur node0 (aucun `.venv`, aucun secret : seulement ce qui est dans Git) :

```bash
sudo install -d -m 755 -o rssp /srv/aiops/m4/project
tar -xzf /tmp/m4-kit.tar.gz -C /srv/aiops/m4/project && rm /tmp/m4-kit.tar.gz
ls /srv/aiops/m4/project      # alerts  api  dashboards  deploy
```

## 2. Configuration

```bash
cd /srv/aiops/m4/project/deploy/m4
cp env.example .env && chmod 600 .env
nano .env        # AIOPS_PG_GRAFANA_PASSWORD (mot de passe de aiops_grafana_svc, donné par M2)
sudo docker compose --env-file .env -f compose.yml config --quiet && echo "CONFIG OK"
```

## 3. Intégration avec Prometheus (fichiers de M1 — faite et déployée par M1)

Le branchement de Prometheus sur M4 est **dans `main`** (PR #72 de M1) et se déploie **par M1**,
avec sa procédure vérifiée (sauvegarde, `promtool`, rechargement contrôlé, retour arrière) :
**`docs/m1/prometheus-alerting.md`**. M4 ne modifie aucun fichier de M1.

Ce que cette intégration apporte (pour comprendre, rien à taper ici) :

| Élément dans `monitoring/prometheus/prometheus.yml` | Rôle |
|---|---|
| `alerting` → `alertmanager:9093` | Prometheus envoie ses alertes à l'Alertmanager de M4 |
| règles `alerts/rules/incidents.yml` (copiées par M1 dans `rules/`) | les 3 alertes M4 : `AIOpsIncidentActive`, `AIOpsIncidentSourceDown`, `AIOpsApiDown` |
| job `aiops-api` (`aiops-api:8000/metrics`, `honor_labels: true`) | lit l'état des incidents ; garde le `target_id` de la cible touchée |

Ordre : M1 déploie après le démarrage de M4 (section 4), sinon sa vérification signale l'API
absente. Contrôle côté M4 une fois les deux en place :

```bash
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=up{job="aiops-api"}'   # valeur "1"
curl -s http://127.0.0.1:9090/api/v1/rules | grep -o 'AIOps[A-Za-z]*' | sort -u           # 3 règles M4
curl -s http://127.0.0.1:9090/api/v1/alertmanagers | grep -o 'alertmanager:9093'          # destination active
```

## 4. Démarrage

```bash
cd /srv/aiops/m4/project/deploy/m4
sudo docker compose --env-file .env -f compose.yml up -d --build
sudo docker compose -f compose.yml ps
```

## 5. Vérifications (chacune doit passer avant la suivante)

```bash
curl -s http://127.0.0.1:8000/health                       # {"status":"ok"}
curl -s http://127.0.0.1:8000/ready                        # 200 = base lisible
curl -s http://127.0.0.1:8000/metrics | grep aiops_source_up   # aiops_source_up 1.0
sudo docker compose -f compose.yml logs --tail 20 incident-worker   # "restored cursor=..."
curl -s http://127.0.0.1:9093/-/ready                      # Alertmanager prêt
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=up{job="aiops-api"}'   # valeur "1"
curl -s http://127.0.0.1:9090/api/v1/rules | grep -o 'AIOps[A-Za-z]*' | sort -u   # 3 règles M4
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8000/internal/v1/notifications \
  -H 'Content-Type: application/json' -d '{}'               # 401 (jeton exigé)
```

Grafana : tunnel `ssh -N -L 3000:localhost:3000 ...` puis http://127.0.0.1:3000 (admin / contenu de
`grafana_admin_password`) → dossier AIOps → 3 dashboards. **Fraîcheur ML** doit être verte.

## 6. Exploitation

| Action | Commande |
|---|---|
| Journaux | `sudo docker compose -f compose.yml logs -f --tail 50 <service>` |
| Redémarrer un service | `sudo docker compose -f compose.yml restart <service>` |
| Mettre à jour | de préférence `deploy/m4/node0/deploy.sh` (section 8). À la main : recopier le kit (section 1 bis, `.env` conservé), puis `sudo docker compose --env-file .env -f compose.yml up -d --build --force-recreate` (sans `--force-recreate`, Grafana et Alertmanager peuvent garder l'ancien fichier monté) |
| Arrêter (garde les données) | `sudo docker compose -f compose.yml down` |

- Le worker est **unique** : un 2e lancé par erreur reste en `standby` (verrou PostgreSQL), il n'écrit rien.
- Après une panne, le worker **rattrape** jusqu'à 30 minutes manquées ; il attend le ML (3 min max) avant
  de juger une minute « missing ».
- Rotation du jeton webhook : écrire un nouveau fichier `aiops_webhook_token`, puis
  `sudo docker compose -f compose.yml restart aiops-api alertmanager` (les deux lisent le même fichier).
- Rotation du jeton de lecture : écrire un nouveau fichier `aiops_read_token`, puis
  `sudo docker compose -f compose.yml restart aiops-api`. Seule l'API le reçoit (ni Alertmanager,
  ni le worker, ni Grafana) ; il doit rester **différent** du jeton webhook, sinon l'API répond 503.

## 7. Retour arrière (complet)

**1. Arrêter les services M4** (les volumes Grafana / Alertmanager sont conservés) :

```bash
cd /srv/aiops/m4/project/deploy/m4
sudo docker compose -f compose.yml down
sudo docker ps --filter label=com.docker.compose.project=aiops-m4 --format '{{.Names}}'   # doit être vide
```

**2. Côté Prometheus** : à faire **par M1**, avec la restauration d'un instantané décrite dans
`docs/m1/prometheus-alerting.md` (section « Rollback »). Tant que M1 ne l'a pas fait, Prometheus
déclenche `AIOpsApiDown` (API arrêtée) : c'est attendu, et Alertmanager étant arrêté, rien n'est
envoyé.

**3. Vérifier** :

```bash
sudo docker ps --filter label=com.docker.compose.project=aiops-m4 --format '{{.Names}}'   # vide
curl -fsS http://127.0.0.1:9090/-/ready                                                   # Prometheus (M1) toujours prêt
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=probe_success{target_id="s3.lab-api"}'   # sonde de M1 toujours là
```

**4. Données** : les incidents et notifications restent dans PostgreSQL (M2) ; rien n'est perdu.
Pour redéployer plus tard : sections 4 → 5 (puis section 3 avec M1 si elle a été retirée).

## 8. Scripts node0 (`deploy/m4/node0/`, testés en réel)

Les sections 1 → 6 sont automatisées par des scripts **testés sur node0**. Aucun ne modifie les
services de M1 ou de M2, aucun n'affiche de secret. Depuis le PC (PowerShell), une fois :

```powershell
& {
  $Node = "rssp@c220g1-031119.wisc.cloudlab.us"
  $Key  = "C:\Users\hp\Downloads\project1"
  Set-Location C:\Users\hp\Desktop\aiops-pfs
  git fetch origin
  if ($LASTEXITCODE -ne 0) { Write-Host "fetch échoué" -ForegroundColor Red; return }
  $c = git rev-parse origin/main
  $kit = "$env:USERPROFILE\Downloads\m4-kit.tar.gz"
  git -c core.autocrlf=false archive --format=tar.gz -o $kit origin/main api alerts dashboards deploy
  if ($LASTEXITCODE -ne 0) { Write-Host "archive échouée" -ForegroundColor Red; return }
  scp -i $Key $kit "${Node}:/tmp/"
  if ($LASTEXITCODE -ne 0) { Write-Host "scp échoué" -ForegroundColor Red; return }
  # le script de déploiement est pris DANS le kit (même version, fins de ligne Unix)
  ssh -t -i $Key $Node "tar -xzOf /tmp/m4-kit.tar.gz deploy/m4/node0/deploy.sh > /tmp/deploy.sh && bash /tmp/deploy.sh $c"
}
```

| Script (sur node0, dans `/srv/aiops/m4/project/deploy/m4/node0/`) | Rôle | Modifie quelque chose ? |
|---|---|---|
| `deploy.sh <commit>` | installe le kit, crée les secrets manquants (mots de passe PostgreSQL saisis masqués), construit l'image, démarre et vérifie (`/ready`, Grafana, 401 sans jeton) | oui : services M4 uniquement ; l'ancienne version du kit est gardée à côté |
| `live-check.sh` | vérifie toute la chaîne de notification, incident par incident (guide opérateur §4.2) | non (lecture seule) |
| `scenarios.sh` | rejoue les pannes : base coupée pour l'API (20 s) et le worker (150 s), redémarrage, secrets dans les journaux (~5 min) | coupe **temporairement** le lien réseau des conteneurs M4 vers la base, toujours rétabli |
| `collect-evidence.sh` | archive de preuves `/tmp/m4-evidence-<date>.tar.gz`, contrôlée sans secret | non (lecture seule) |
