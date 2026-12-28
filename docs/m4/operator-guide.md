# Guide opérateur M4 (runbook)

> Pour la personne qui surveille la plateforme sur node0. Installation : `deploy/m4/README.md`.
> Toutes les commandes se lancent **sur node0**, depuis `/srv/aiops/m4/project/deploy/m4`.
> Les ports ne sont ouverts que sur `127.0.0.1` du serveur : depuis un PC, passer par un tunnel SSH.

Raccourcis utilisés dans ce guide :

```bash
cd /srv/aiops/m4/project/deploy/m4
DC="sudo docker compose -f compose.yml"
# lecture de l'API avec le jeton : il passe par l'entrée standard, jamais dans la ligne de commande
# (une ligne de commande est visible par les autres utilisateurs avec "ps")
api() { curl -s -H @- "http://127.0.0.1:8000$1" <<<"Authorization: Bearer $(cat /srv/aiops/secrets/aiops_read_token)"; }
```

## 1. Ce qui tourne

| Service (compose `aiops-m4`) | Port local | Rôle | En cas d'arrêt |
|---|---|---|---|
| `aiops-api` | 8000 | lecture, `/metrics`, réception des notifications | alerte `AIOpsApiDown` ; Grafana garde ses données (lecture directe de la base) |
| `incident-worker` | — | transforme les résultats ML en incidents | plus aucun incident ouvert ou résolu ; au redémarrage il **rattrape** jusqu'à 30 minutes |
| `alertmanager` | 9093 | regroupe les alertes et appelle le webhook | plus de notification ; les incidents restent corrects |
| `grafana` | 3000 | tableaux de bord | seulement l'affichage |

Dépendances externes : PostgreSQL (M2), Prometheus et Blackbox (M1), moteur ML (M3).

## 2. Vérification quotidienne (2 minutes)

```bash
$DC ps                                                             # 4 services "running" / "healthy"
curl -s -o /dev/null -w 'ready %{http_code}\n' http://127.0.0.1:8000/ready         # 200
curl -s http://127.0.0.1:8000/metrics | grep '^aiops_source_up'                    # 1.0
$DC logs --since 5m incident-worker | grep -E 'window=|standby|ERROR' | tail -n 5  # une ligne window= par minute
curl -s http://127.0.0.1:9093/-/ready                                              # OK
api '/api/v1/incidents?status=unknown' | grep -o '"incident_id"' | wc -l      # 0 en temps normal
```

Version complète en une commande (lecture seule) : `bash /srv/aiops/m4/project/deploy/m4/node0/live-check.sh`
→ `CHAINE DE NOTIFICATION M4 : OK`.

Dans Grafana, tableau **AIOps — Incidents et ML**, panneau **Fraicheur ML** au vert (le ML a écrit
une minute récente).

## 3. Que faire quand une alerte arrive

Chaque alerte a des **libellés**. Pour une alerte d'incident, seuls `target_id`, `type` et
`severity` décrivent la cible touchée. Les libellés `host_id`, `service_id`, `kind`, `env`,
`job` et `instance` viennent du job de scrape `aiops-api` et désignent **l'API** (`s1`), pas la
cible : ne pas s'en servir pour savoir quelle machine est en panne.

### 3.1 `AIOpsIncidentActive` — un incident est ouvert (ou en état inconnu)

1. Lire l'incident :
   `api '/api/v1/incidents?target_id=<target_id>&limit=5'`
2. Selon `status` :
   - `open` : problème réel en cours. Regarder dans Grafana (tableau **AIOps — Detail d'un serveur**) la métrique
     du `type` (ex. `anomaly:cpu_pct` → CPU ; `forecast:disk_pct` → disque qui va se remplir dans
     moins de 5 min ; `availability` → l'application ne répond plus en HTTP).
   - `unknown` : on **ne sait pas**, car les données ne remontent plus. Ce n'est pas une guérison.
     Chercher la cause dans la chaîne de données (§4.3).
3. L'alerte disparaît seule : le worker résout l'incident après **3 minutes normales consécutives**
   (et sonde HTTP saine pour une application). Alertmanager envoie alors un message `resolved`.
   Ne rien fermer à la main.
4. `flapping: true` : le problème revient sans cesse (≥ 3 réouvertures, chacune moins de 10 minutes après une
   résolution) ; le
   signaler au propriétaire de la cible.

### 3.2 `AIOpsIncidentSourceDown` — l'API ne lit plus une source valide

État des incidents **inconnu** : les séries d'incident ont disparu de `/metrics`, ce qui **ne veut
pas dire** que tout va bien.

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/ready     # 503 confirme
$DC logs --since 10m aiops-api | grep -iE 'error|unavailable' | tail -n 20
```

Causes habituelles : PostgreSQL arrêté ou injoignable (prévenir M2), réseau
`aiops-m2-s1_data_network` absent, mot de passe du compte `aiops_api_svc` changé sans mettre à jour
le fichier secret `aiops_api_database_url`. Après correction : `/ready` → 200 ; l'alerte se
résout seule.

### 3.3 `AIOpsApiDown` — Prometheus ne joint plus l'API

```bash
$DC ps aiops-api
$DC logs --tail 50 aiops-api
$DC restart aiops-api
```

Si l'API refuse de démarrer, lire la première erreur du journal (fichier secret illisible, jeton
de moins de 16 caractères, les deux jetons identiques…). Pendant la panne, le worker continue
d'écrire les incidents : rien n'est perdu.

## 4. Pannes courantes

### 4.1 Le worker n'avance plus

```bash
$DC logs --since 10m incident-worker | tail -n 30
```

| Message | Sens | Action |
|---|---|---|
| `window=… changes=…` chaque minute | normal | — |
| `standby: another incident worker is running` | un 2e worker tourne : il attend, il n'écrit rien (sécurité voulue) | trouver et arrêter le doublon : `sudo docker ps --format '{{.Names}}' \| grep -i worker` |
| la valeur de `window=` n'avance plus depuis plusieurs minutes | le ML n'a pas encore écrit cette minute : le worker attend au plus 3 min, puis traite la minute comme « missing » (incidents → `unknown`) | vérifier le moteur ML (M3) |
| erreur PostgreSQL | base injoignable : rien n'est écrit, la minute sera retraitée | §3.2 |

Redémarrage sûr à tout moment : `$DC restart incident-worker`. Le curseur est en base : aucune
minute n'est perdue ni traitée deux fois.

### 4.2 Pas de notification alors qu'un incident est ouvert

En une commande (lecture seule) : `bash /srv/aiops/m4/project/deploy/m4/node0/live-check.sh`. Il
vérifie tous les maillons ci-dessous pour **chaque** incident actif et dit lequel manque
(`ATTENTE` = normal pendant les 3 premières minutes d'un incident). À la main, dans l'ordre :

```bash
curl -s http://127.0.0.1:8000/metrics | grep aiops_incident_active                           # 1. l'API publie la série
curl -sG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=ALERTS{alertname="AIOpsIncidentActive"}'  # 2. Prometheus déclenche
curl -s http://127.0.0.1:9093/api/v2/alerts | head -c 600; echo                              # 3. Alertmanager a reçu
$DC logs --since 10m alertmanager | grep -iE 'notify|error' | tail -n 10                     # 4. envoi du webhook
$DC logs --since 10m aiops-api | grep 'POST /internal/v1/notifications' | tail -n 5           # 5. l'API a répondu 200
```

Rappels : Alertmanager attend **30 s** avant le premier envoi (`group_wait`) ; un 401 au maillon 5
veut dire que les fichiers du jeton webhook diffèrent entre l'API et Alertmanager (§5).

### 4.3 Beaucoup d'incidents `unknown` en même temps

C'est la chaîne de données qui est coupée, pas les cibles : ETL (M2) ou ML (M3) arrêté, ou
Prometheus (M1) arrêté. Vérifier le panneau **Fraicheur ML** dans Grafana, puis prévenir le
membre concerné. Les incidents reviennent seuls à `open` ou se résolvent quand les données
reviennent.

## 5. Jetons et secrets

- Les secrets sont des **fichiers** dans `/srv/aiops/secrets` (dossier `700`). Ne jamais les
  afficher, les copier dans un ticket ou les mettre dans Git.
- Rotation du jeton webhook (l'API et Alertmanager lisent le même fichier) :

  ```bash
  f=/srv/aiops/secrets/aiops_webhook_token
  printf '%s' "$(openssl rand -hex 32)" > "$f.new" && chmod 444 "$f.new" && mv -f "$f.new" "$f"
  $DC up -d --force-recreate aiops-api alertmanager
  ```

  Le fichier est en lecture seule (`444`) : on écrit un nouveau fichier puis on le met à la place
  (`mv`). `--force-recreate` garantit que les conteneurs montent le **nouveau** fichier.

- Rotation du jeton de lecture : même méthode avec `aiops_read_token`, puis
  `$DC up -d --force-recreate aiops-api`.
  Le nouveau jeton doit être **différent** du jeton webhook (sinon l'API répond 503 par sécurité).
- Mot de passe PostgreSQL de l'API : géré par M2 ; après changement, mettre à jour le fichier
  `aiops_api_database_url` (même méthode), puis `$DC up -d --force-recreate aiops-api incident-worker`.

## 6. Garder des preuves

`bash /srv/aiops/m4/project/deploy/m4/node0/collect-evidence.sh` crée une archive datée (état de
l'API, incidents, notifications, Prometheus, Alertmanager, journaux, empreintes), **contrôlée sans
secret** avant d'être écrite. À lancer après chaque démonstration et avant la fin de l'accès aux
serveurs.

## 7. Mise à jour et retour arrière

- Mise à jour : `deploy/m4/README.md` §8 (script `deploy.sh`, testé sur node0) ou, à la main, §1 bis et §6.
- Retour arrière : redéployer le kit du commit précédent. Les données (incidents, notifications)
  sont dans PostgreSQL et ne sont pas touchées par un redéploiement.
- Le chargement des règles d'alerte dans Prometheus appartient à M1 :
  `docs/m1/prometheus-alerting.md`.
