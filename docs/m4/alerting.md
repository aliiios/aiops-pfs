# Alerting AIOps — Alertmanager et webhook (M4, issue #26)

## 1. Chaîne

```
Prometheus (règles)  ──>  Alertmanager  ──webhook privé──>  API  ──>  table notifications
  alerts/rules/*.yml       alerts/alertmanager.yml          POST /internal/v1/notifications
```

- **Prometheus** évalue les règles : `alerts/rules/incidents.yml` (M4, PR #46) et `monitoring/prometheus/rules/*.yml` (M1).
- **Alertmanager** regroupe, déduplique et transmet les alertes à un seul destinataire : le webhook de l'API.
- **L'API** enregistre un **reçu** par alerte dans `notifications`.
- **Règle de sécurité** : un reçu `resolved` **ne ferme jamais** un incident. Seul le worker d'incidents change l'état d'un incident (`docs/m4/incident-lifecycle.md`).

## 2. Regroupement (`group_by`)

`["alertname", "target_id", "type"]` : une notification par (règle, cible, type d'incident).
On n'y met jamais un label qui change pendant un épisode (statut, sévérité, valeur), sinon le groupe changerait et les notifications seraient dupliquées.

| Paramètre | Valeur | Rôle |
|---|---|---|
| `group_wait` | 30 s | Attendre pour regrouper les alertes d'une même panne |
| `group_interval` | 5 min | Rythme maximal des changements dans un groupe |
| `repeat_interval` | 4 h | Rappel si l'alerte dure (dédupliqué côté API) |

Inhibitions : `AIOpsApiDown` masque les alertes d'incident ; `AIOpsIncidentSourceDown` masque `AIOpsIncidentActive`.

## 3. Webhook `POST /internal/v1/notifications`

- **Authentification** : `Authorization: Bearer <jeton>`. Le jeton est lu dans `AIOPS_WEBHOOK_TOKEN_FILE` (recommandé) ou `AIOPS_WEBHOOK_TOKEN`. Alertmanager lit le même jeton avec `credentials_file`. **Jamais de jeton dans Git.**
- **Aucun jeton configuré, ou jeton de moins de 16 caractères** : 503 pour tout le monde. Le webhook ne fonctionne jamais « ouvert », ni avec un jeton devinable.
- **Taille** : 1 000 alertes au maximum par message (sinon 422). Le webhook n'écoute que sur le réseau privé (127.0.0.1 / réseau Docker), jamais sur Internet.
- **Déduplication** : `receipt_key = fingerprint:status:startsAt`.
  - Un nouvel essai (retry) ou un rappel du même état donne la même clé : un seul reçu.
  - `firing` puis `resolved` donnent 2 reçus.
  - Une alerte qui se redéclenche plus tard a un nouveau `startsAt` : nouveau reçu.
- **Lien avec l'incident** : par `target_id` + `type` **et l'heure de début de l'alerte** (`startsAt`). La notification est rattachée à l'épisode **en cours à `startsAt`** (ouvert avant, pas encore résolu, avec une marge de 2 min après la résolution). Une notification en retard d'un ancien épisode n'est donc jamais rattachée à un épisode plus récent. Aucun épisode ne couvre `startsAt` → `incident_id = NULL` (mieux vaut aucun lien qu'un lien faux ; ex. `AIOpsApiDown`). Fonction pure `choose_incident()` dans `services/notifications.py`.
- **Réponses** :

| Code | Cas | Alertmanager |
|---|---|---|
| 200 `{"received": n, "duplicates": d}` | OK | — |
| 401 | Jeton absent ou faux | ne réessaie pas |
| 422 | Message mal formé | ne réessaie pas |
| 503 | Jeton non configuré ou base injoignable | **réessaie** |

- La route est **interne** : elle est absente de `contracts/openapi.json`.
- Droits SQL utilisés (rôle `aiops_api`, migration 003) : `SELECT` sur `incidents`, `SELECT, INSERT` sur `notifications`.

## 4. Déploiement (à faire avec M1)

1. Alertmanager sur S1, écoute sur `127.0.0.1:9093` (jamais exposé ; accès par tunnel SSH).
2. Jeton : `openssl rand -hex 32 > /etc/aiops/webhook_token`, lisible seulement par Alertmanager et par l'API.
3. API : `AIOPS_WEBHOOK_TOKEN_FILE=/etc/aiops/webhook_token`.
4. `monitoring/prometheus/prometheus.yml` (fichier M1) :
   - `alerting.alertmanagers` → `127.0.0.1:9093` ;
   - `rule_files` → ajouter `alerts/rules/incidents.yml` ;
   - job de scrape `aiops-api` (pour `/metrics` et `AIOpsApiDown`).
5. Vérifier : `amtool check-config alerts/alertmanager.yml` et `promtool check rules alerts/rules/incidents.yml`.

## 5. Tests

- `tests/api/test_notifications.py` (21 tests, sans base) : firing, resolved, retry, rappel, re-déclenchement, groupe de plusieurs alertes, jeton (absent, faux, mauvais schéma, fichier, non configuré), messages mal formés, base injoignable → 503, route absente du contrat public, cohérence de `alertmanager.yml`.
- `tests/api/test_postgres.py` (avec `AIOPS_TEST_DATABASE_URL`) : reçus liés à l'incident, notification en retard rattachée à son propre épisode (2 épisodes successifs), retry dédupliqué, **l'incident reste `open` après un reçu `resolved`**, reçu sans incident conservé.
- **Preuve de livraison réelle** (vrai Alertmanager → API) : à faire en local ou sur S1, voir le PR.
