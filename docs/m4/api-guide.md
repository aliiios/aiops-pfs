# Guide de l'API AIOps (M4)

> Contrat de référence : `contracts/openapi.json` (généré depuis le code ; un test échoue si le
> fichier et le code divergent). Ce guide explique comment s'en servir.

## 1. Accès

- Adresse sur node0 : `http://127.0.0.1:8000` (port publié **uniquement en local** sur le serveur).
  Depuis un PC : tunnel SSH `ssh -N -L 8000:localhost:8000 rssp@<node0>`, puis `http://127.0.0.1:8000`.
- Documentation interactive : `http://127.0.0.1:8000/docs` (Swagger UI, bouton **Authorize** pour
  le jeton de lecture).
- Format : JSON, dates en **UTC ISO 8601** (`2026-12-27T23:23:00Z`).

## 2. Authentification

En-tête `Authorization: Bearer <jeton>`. Deux jetons distincts, chacun pour un seul rôle :

| Rôle | Fichier secret sur node0 | Donne accès à |
|---|---|---|
| `read` | `/srv/aiops/secrets/aiops_read_token` | `GET /api/v1/*` |
| `webhook` | `/srv/aiops/secrets/aiops_webhook_token` | `POST /internal/v1/notifications` (Alertmanager seulement) |

Bonne pratique : le jeton passe par l'**entrée standard** de `curl` (`-H @-`), jamais dans la
ligne de commande (visible par les autres utilisateurs avec `ps`) ni à l'écran :

```bash
api() { curl -s -H @- "http://127.0.0.1:8000$1" <<<"Authorization: Bearer $(cat /srv/aiops/secrets/aiops_read_token)"; }
api '/api/v1/incidents?status=open'
```

## 3. Routes

| Méthode et chemin | Jeton | Rôle |
|---|---|---|
| `GET /health` | non | le processus répond : `{"status":"ok"}` |
| `GET /ready` | non | la source de données est lisible et valide : `200 {"status":"ready"}` sinon `503 {"status":"not_ready"}` |
| `GET /metrics` | non | état des incidents au format Prometheus (lu par Prometheus) |
| `GET /api/v1/incidents` | `read` | liste des incidents |
| `GET /api/v1/results` | `read` | résultats ML (anomalies et prévisions) |
| `GET /api/v1/live` | `read` | instantané du pipeline : fraîcheur de chaque étape, état de chaque cible (60 min), décision ML, incidents, événements |
| `GET /api/v1/history` | `read` | une cible sur une période : courbes agrégées (≤ 360 points), minutes anormales, incidents, bilan |
| `GET /api/v1/topology` | `read` | état en direct de chaque composant : cibles Prometheus, règles, Alertmanager, Grafana, volumes des tables ; toujours `200` |
| `GET /api/v1/episodes` | `read` | pannes observées sur 1 à 7 jours et réaction de la chaîne (modèle, incident, notification, résolution) |
| `GET /ui/` | non (la page demande le jeton) | interface web : Architecture en direct, Mesures, Scénarios (`docs/m4/interface-web.md`) |
| `POST /internal/v1/notifications` | `webhook` | réception Alertmanager (absente de l'OpenAPI public : route interne) |

### 3.1 `GET /api/v1/incidents`

| Paramètre | Valeurs | Défaut |
|---|---|---|
| `target_id` | identifiant du catalogue, ex. `s3.host`, `s3.lab-api` (motif `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`) | toutes les cibles |
| `status` | `open`, `unknown`, `resolved` | tous |
| `limit` | 1 → 500 | 100 |

Réponse :

```json
{
  "items": [
    {
      "incident_id": "1ae2b9e1-4487-4e9b-af51-41e2b9f19366",
      "target_id": "s3.host",
      "type": "anomaly:cpu_pct",
      "severity": "warning",
      "status": "open",
      "reason": "abnormal_detected",
      "opened_at": "2026-12-27T23:23:00Z",
      "updated_at": "2026-12-27T23:23:00Z",
      "resolved_at": null,
      "result_id": "…",
      "reopen_count": 0,
      "flapping": false
    }
  ],
  "next_cursor": null,
  "schema_version": 1
}
```

| Champ | Sens |
|---|---|
| `type` | `anomaly:<métrique>` (anomalie ML), `forecast:<métrique>` (risque prévu), `availability` (sonde HTTP en échec) |
| `status` | `open` = problème en cours ; `unknown` = plus de données fiables, **ce n'est pas une guérison** ; `resolved` = terminé avec preuve |
| `reason` | dernière raison du changement : `abnormal_detected` (ouverture), `relapse_during_cooldown` (rechute rouverte), `stale_data` (données absentes → `unknown`), `recovered` (résolu) |
| `opened_at` / `resolved_at` | fin de la **fenêtre** (minute) qui a ouvert / résolu l'incident |
| `reopen_count`, `flapping` | nombre de réouvertures (rechute moins de 10 min après une résolution) ; `flapping` = instable (`reopen_count` ≥ 3) |

### 3.2 `GET /api/v1/results`

| Paramètre | Valeurs | Défaut |
|---|---|---|
| `target_id` | comme ci-dessus | toutes |
| `kind` | `anomaly`, `forecast` | les deux |
| `limit` | 1 → 500 | 100 |

Chaque élément suit `contracts/result.schema.json` (contrat M3 → M4) : `window_end`, `metric`,
`method`, `quality` (`valid` / `partial` / `missing`), `score` et `threshold` (anomalie) ou `value`,
`eta_s`, `breach_predicted` (prévision).

### 3.3 `GET /api/v1/live` et `GET /api/v1/history` (interface web)

`/api/v1/live` n'a pas de paramètre. `/api/v1/history` :

| Paramètre | Valeurs | Défaut |
|---|---|---|
| `target_id` | identifiant du catalogue (obligatoire) ; inconnu → `404` | — |
| `hours` | 1 à 168 | 24 |
| `until` | fin de la période, ISO 8601 **avec fuseau** (zoom sur un incident passé) ; jamais après maintenant | maintenant |

Les deux routes lisent PostgreSQL (les fichiers d'exemple n'ont pas de mesures par minute : `503`).
Une valeur absente vaut `null`, jamais `0`.

Dans `/api/v1/live`, chaque cible a `ml` (décisions par métrique) et `ml_global` (Isolation Forest,
`multivariate`, ou `null` sans décision récente) ; un incident actif a `notification` = `received`
(notification `firing` enregistrée depuis la dernière ouverture ou réouverture `last_opened_at`, `notified_at`), `pending` (moins de 3 min) ou
`late`. Dans `/api/v1/history`, `minutes_received` et `minutes_expected` couvrent la même plage.

`/api/v1/topology` n'a pas de paramètre. Elle lit Prometheus, Alertmanager et Grafana
(`PROMETHEUS_URL`, `ALERTMANAGER_URL`, `GRAFANA_URL`) et les volumes des tables ; une source en panne
est signalée dans sa section (`reachable: false` et `error`), jamais par un `503`. Résultat partagé
5 s, délai 2,5 s par requête, réponse limitée à 8 Mo.

`/api/v1/episodes?days=1..7` (défaut 7) : chaque panne (minutes hors habitude de la cible, règle
exacte dans le champ `rule`) avec la première détection du modèle, l'incident rattaché, ses
notifications et les délais (`detect_s`, `incident_s`, `notify_s`, `resolve_s`), plus un résumé dont
les étapes comptent sur les mêmes pannes. `basis: operational_inference` : repère opérationnel,
pas une vérité terrain ni une précision / un rappel / un F1 (ceux-ci viennent des rapports M3).
Lit PostgreSQL (`503` sans base).

### 3.4 `GET /metrics` (contrat M4 → M1)

```
aiops_source_up 1.0
aiops_incident_active{severity="warning",target_id="s3.host",type="anomaly:cpu_pct"} 1.0
```

- Une série `aiops_incident_active` par incident `open` **ou** `unknown` ; le statut n'est pas un
  libellé (sinon un passage `open → unknown` créerait une fausse résolution).
- Source illisible : `aiops_source_up 0` et **aucune** série d'incident ; l'alerte
  `AIOpsIncidentSourceDown` couvre ce cas (une absence de série n'est jamais une guérison).

### 3.5 `POST /internal/v1/notifications` (Alertmanager → API)

Corps : format webhook Alertmanager v4. Réponse : `{"received": <nouveaux>, "duplicates": <déjà vus>}`.
Chaque alerte devient un reçu dans `notifications`, rattaché à l'incident couvrant (même cible et
même type, ouvert au début de l'alerte). Un renvoi identique n'est enregistré qu'**une** fois.
La notification **ne change jamais** l'incident.

## 4. Codes de réponse

| Code | Cas | Que faire |
|---|---|---|
| 200 | succès | — |
| 401 | jeton absent, mal formé ou inconnu | vérifier l'en-tête `Authorization: Bearer …` |
| 403 | jeton valide mais d'un autre rôle (ex. jeton webhook sur `/api/v1`) | utiliser le jeton du bon rôle |
| 413 | corps de plus de 1 Mio | — |
| 422 | paramètre invalide (`target_id`, `status`, `limit`…) | corriger la requête ; le détail est dans la réponse |
| 503 | source de données indisponible, **ou** rôle mal configuré côté serveur (jeton absent, < 16 caractères, ou identique pour les deux rôles) | voir `operator-guide.md` §4 |

## 5. Exemples utiles

Avec la fonction `api` du §2 :

```bash
api '/api/v1/incidents?status=open'                       # incidents en cours
api '/api/v1/incidents?status=unknown'                    # état inconnu (données absentes)
api '/api/v1/incidents?target_id=s3.lab-api&limit=20'     # historique d'une cible
api '/api/v1/results?target_id=s3.host&kind=forecast'     # prévisions disque
```

PowerShell (depuis le PC, tunnel ouvert ; le jeton est saisi masqué, jamais affiché) :

```powershell
& {
  $s = Read-Host "Jeton de lecture" -AsSecureString
  $t = [System.Net.NetworkCredential]::new("", $s).Password
  Invoke-RestMethod "http://127.0.0.1:8000/api/v1/incidents?status=open" -Headers @{ Authorization = "Bearer $t" } |
    Select-Object -ExpandProperty items | Format-Table target_id, type, status, severity, opened_at
}
```
