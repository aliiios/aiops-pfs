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
| PR M4 fusionnées : #48, #51, #52, #53 | M4 | `git log origin/main` |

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

## 3. Modifications côté Prometheus (fichiers de M1 — proposition à valider par M1)

Tout passe par **`deploy/m4/m1-integration.sh`** : il s'arrête à la première erreur, garde une preuve
de ce qui appartient à M4 et rend le retour arrière (section 7) sûr. État et sauvegardes :
`/srv/aiops/backup/m4-integration/` (dossier privé, `rssp` seulement).

**3.1 Sauvegarde + copie des règles M4** :

```bash
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=count(up == 1)' > /srv/aiops/backup/up-before.json
bash /srv/aiops/m4/project/deploy/m4/m1-integration.sh install
```

`install` refuse de continuer si `/srv/aiops/project/alerts` existe déjà (dossier qui n'est pas à M4 :
il n'est jamais modifié). Il sauvegarde `prometheus.yml` et `compose.s1.yml` avec leurs empreintes,
copie `alerts/` à côté de `infra/` (lisible par Prometheus) et note **chaque fichier copié avec son
empreinte** (`alerts-created-by-m4.sha256`).

**3.2 Modifier les deux fichiers de M1** (à la main, avec M1) :

`monitoring/prometheus/prometheus.yml` :

```yaml
rule_files:
  - /etc/prometheus/rules/*.yml
  - /etc/aiops-alerts/rules/*.yml        # règles d'incidents M4 (alerts/rules/incidents.yml)

alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager:9093"]

scrape_configs:
  # ... jobs existants ...
  - job_name: aiops-api                   # nom attendu par l'alerte AIOpsApiDown
    metrics_path: /metrics
    static_configs:
      - targets: ["aiops-api:8000"]
        labels:
          target_id: s1.aiops-api
          host_id: s1
          service_id: aiops-api
          kind: service
          env: stable
```

`infra/compose.s1.yml`, service `prometheus`, ajouter un volume :

```yaml
      - ../alerts:/etc/aiops-alerts:ro
```

**3.3 Vérifier et redémarrer Prometheus** :

```bash
bash /srv/aiops/m4/project/deploy/m4/m1-integration.sh apply
```

`apply` refuse si les deux fichiers n'ont pas été modifiés, vérifie la configuration avec `promtool`
(image exacte du Prometheus de M1), note l'état « après M4 », redémarre Prometheus **dans le projet
compose de M1** (lu sur le conteneur `aiops-s1-prometheus-1`, jamais un 2e Prometheus), puis vérifie
qu'il est prêt et que les règles AIOps sont chargées.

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
| Mettre à jour | recopier le kit (section 1 bis, `.env` conservé), puis `sudo docker compose --env-file .env -f compose.yml up -d --build` |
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

**2. Restaurer Prometheus de M1 et retirer les règles M4** :

```bash
bash /srv/aiops/m4/project/deploy/m4/m1-integration.sh rollback
```

Le script **vérifie tout avant de modifier quoi que ce soit**, et s'arrête sinon :

| Vérification | Si elle échoue |
|---|---|
| plus aucun service M4 ne tourne | arrêt : faire l'étape 1 |
| `prometheus.yml` / `compose.s1.yml` sont dans l'état laissé par M4 (`apply`) | arrêt : M1 les a modifiés depuis, **rien n'est écrasé** (fusion manuelle) |
| les sauvegardes ont l'empreinte enregistrée avant M4 | arrêt : sauvegarde altérée, rien n'est restauré |
| les fichiers de règles M4 n'ont pas été modifiés | arrêt : rien n'est supprimé |

Puis il restaure les deux fichiers (contrôle `sha256sum -c` : identiques à l'état d'avant M4), vérifie
avec `promtool`, redémarre Prometheus, attend `/-/ready` et contrôle qu'**aucune règle AIOps** n'est
chargée. **Seulement ensuite**, il retire les fichiers listés dans `alerts-created-by-m4.sha256` et les
dossiers devenus vides : un fichier ajouté par quelqu'un d'autre dans `alerts/` est **conservé**
(et affiché). Un 2e lancement ne fait rien. Un seul lancement à la fois (verrou `flock`).

**3. Vérifier que M1 est revenu à l'état sain** :

```bash
curl -fsS http://127.0.0.1:9090/-/ready                                            # Prometheus prêt
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=count(up == 1)'  # comparer à /srv/aiops/backup/up-before.json
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=up{job="aiops-api"}'   # résultat vide
curl -s http://127.0.0.1:9090/api/v1/alertmanagers                                  # activeAlertmanagers vide
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=probe_success{target_id="s3.lab-api"}'   # sonde de M1 toujours là
```

**4. Données** : les incidents et notifications restent dans PostgreSQL (M2) ; rien n'est perdu.
L'état de l'intégration est archivé dans `/srv/aiops/backup/m4-integration.rolled-back-<date>`.
Pour redéployer plus tard : sections 3 → 5.
