# Sécurité de l'API et du worker M4 (issue #28)

Ce document décrit **qui peut faire quoi**, **comment chaque refus est signalé** et **comment
c'est prouvé** (tests automatiques). Les choix ont été validés par l'équipe le 25/12/2026.

## 1. Deux jetons, deux rôles

| Rôle      | Secret (fichier, recommandé)    | Variable de secours | Routes                                         |
|-----------|---------------------------------|---------------------|------------------------------------------------|
| `read`    | `AIOPS_READ_TOKEN_FILE`         | `AIOPS_READ_TOKEN`  | `GET /api/v1/results`, `GET /api/v1/incidents` |
| `webhook` | `AIOPS_WEBHOOK_TOKEN_FILE`      | `AIOPS_WEBHOOK_TOKEN` | `POST /internal/v1/notifications` (Alertmanager) |

Le jeton s'envoie dans l'en-tête `Authorization: Bearer <jeton>`.
Un jeton qui fuit ne donne accès qu'à **son** rôle : le jeton d'Alertmanager ne permet pas de lire
les incidents, et le jeton de lecture ne permet pas d'injecter de fausses alertes.

### Codes de réponse (toujours les mêmes, testés un par un)

| Situation                                                              | Code |
|------------------------------------------------------------------------|------|
| Jeton absent, mal formé ou inconnu                                     | 401  |
| Jeton valide mais d'un **autre** rôle                                  | 403  |
| Rôle non configuré, jeton de moins de 16 caractères, ou jeton identique à celui de l'autre rôle | 503 (pour tout le monde) |
| Corps de requête de plus de 1 Mio (avec ou sans `Content-Length`)      | 413  |
| `target_id` invalide (motif `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)        | 422  |

**Jamais ouvert par défaut** : une configuration oubliée donne 503, pas un accès libre.
La comparaison des jetons se fait en temps constant (`hmac.compare_digest`) et contre **tous**
les jetons, pour ne pas révéler par le temps de réponse lequel était le bon.

### Routes laissées ouvertes (choix documenté)

- `GET /health` et `GET /ready` : sondes de Docker et de Prometheus (aucune donnée métier).
- `GET /metrics` : lu par Prometheus. Il publie `aiops_source_up` et, pour chaque incident actif,
  `aiops_incident_active{target_id, type, severity}` : la liste minimale des incidents en cours,
  sans détail, sans jeton ni secret. Choix de l'équipe : **ouvert** (Prometheus n'envoie pas de
  jeton dans cette configuration), car le port n'est publié que sur `127.0.0.1` du serveur (voir
  `deploy/m4/compose.yml`) ; seuls les conteneurs des réseaux Docker du projet (dont Prometheus) y accèdent directement.
  Le détail des incidents reste derrière le jeton `read` (`GET /api/v1/incidents`).

## 2. Journaux sans secrets

`aiops_api/log_redaction.py` pose un filtre sur les sorties des journaux de l'API (uvicorn
compris) et du worker. Avant écriture, il remplace par `***` :

- le mot de passe PostgreSQL (lu dans `AIOPS_DATABASE_URL` ou `AIOPS_DATABASE_URL_FILE`)
  **et ses morceaux** : avec un `@` non encodé dans le mot de passe, psycopg affiche une partie du
  mot de passe comme nom d'hôte dans ses erreurs (cas reproduit dans les tests) ;
- les jetons `read` et `webhook`.

Le message **et** la trace d'erreur sont filtrés.

Rien ne sort sans ce filtre, même hors journal :
- `--once` ne relance plus l'exception (Python l'afficherait brute sur la sortie d'erreur) : la trace
  est écrite dans le journal filtré, puis le processus s'arrête avec un code de sortie
  (`1` = itération en échec, rien n'est écrit ; `2` = un autre worker tient le verrou) ;
- toute exception non rattrapée, dans n'importe quel fil, passe par le journal filtré
  (`log_redaction.install_excepthook`), au lieu de l'affichage brut de Python.
Preuve : un test lance un **vrai processus** worker `--once` avec un mot de passe contenant `@` et
lit la sortie brute. Avec l'ancien code, un morceau du mot de passe y apparaissait. La forme des valeurs est conservée (le journal
d'accès d'uvicorn en a besoin : bug trouvé pendant le test de charge et couvert par un test).

## 3. Contrat OpenAPI

`contracts/openapi.json` publie le schéma `readToken` (Bearer) sur les deux routes de lecture,
avec leurs réponses 401, 403 et 503. `/health` et `/ready` restent sans jeton ; la route interne
d'Alertmanager n'est pas publiée. Un test compare le contrat à l'application : il échoue dès que le
fichier est périmé (commande de régénération dans `tests/api/test_openapi_contract.py`).

## 4. Moindre privilège dans PostgreSQL (migrations M2 003 et 005)

| Rôle            | Peut                                                                 | Ne peut pas (testé : erreur 42501) |
|-----------------|----------------------------------------------------------------------|------------------------------------|
| `aiops_api`     | lire targets, features, analysis_results, les vues ; lire/créer/modifier incidents ; lire/créer notifications et incident_events ; **son** curseur `incident_worker` | écrire analysis_results, features, targets ; supprimer ou vider incidents ; modifier ou supprimer incident_events et notifications ; lire experiment_runs ; voir, créer ou modifier le curseur d'un autre (RLS) ; DDL (CREATE, DROP, ALTER, CREATE ROLE) |
| `aiops_grafana` | lire les 4 vues `v_*`                                                | lire une table de base ; écrire quoi que ce soit |
| `aiops_ml`      | lire features ; écrire analysis_results                              | lire incidents, notifications, incident_events, curseurs ; modifier features ; supprimer des résultats |

Les vues sont des jointures : PostgreSQL refuse toute écriture à travers elles, quel que soit le rôle.

Les 63 tests de `tests/api/test_rbac.py` vérifient aussi les droits **accordés**, pour qu'un test ne
puisse pas réussir à cause d'une faute de frappe. Contrôle par mutation (droit ajouté exprès puis
retiré) : `GRANT DELETE ON incidents TO aiops_api`, `GRANT SELECT ON incidents TO aiops_grafana`,
`GRANT SELECT ON incidents TO aiops_ml` et la désactivation de la RLS sur `cursors` sont tous
détectés.

## 5. Test de charge

Script : `scripts/m4/load_test.py`. Il lit les jetons dans des fichiers (jamais en argument),
mélange toutes les routes (dont des requêtes sans jeton, qui doivent donner 401) et compte comme
erreur tout code différent du code attendu.

Mesure du 25/12/2026, API + PostgreSQL 16 sur la même machine de test (2 cœurs, le générateur de
charge tourne aussi dessus), base remplie avec une semaine de volume (40 324 résultats ML,
2 000 incidents), API en rôle `aiops_api`, 60 s par palier :

| Clients simultanés | Requêtes | Erreurs | p50    | p95    | p99    | Débit     |
|--------------------|----------|---------|--------|--------|--------|-----------|
| 5                  | 7 742    | 0 %     | 41 ms  | 64 ms  | 76 ms  | 129 req/s |
| 20                 | 7 179    | 0 %     | 179 ms | 262 ms | 300 ms | 120 req/s |

Objectif : p95 ≤ 300 ms et erreurs ≤ 1 % → **tenu aux deux paliers**. Détail par route :
`docs/m4/load-test/load-c5.json` et `load-c20.json`. Un débit d'environ 120 req/s dépasse
largement le besoin réel (Alertmanager et quelques clients de lecture ; Grafana lit directement
les vues PostgreSQL). La hausse du p95 à 20 clients est de l'attente en file : le débit ne baisse pas.

À refaire sur node0 après le déploiement :

```bash
cd /srv/aiops/m4/project/api
python ../scripts/m4/load_test.py --base-url http://127.0.0.1:8000 \
  --read-token-file /srv/aiops/secrets/aiops_read_token \
  --duration 60 --concurrency 5 --out /tmp/load-node0.json
```

Par défaut le script **n'écrit rien** (lecture et sondes seulement). `--include-webhook`
(avec `--webhook-token-file`) ajoute la route d'Alertmanager, qui crée de vraies lignes de test
(`alertname=AIOpsLoadTest`) dans `notifications` : à réserver à une base de test (c'est ainsi
qu'ont été obtenues les mesures ci-dessus).

## 6. Lancer les tests

```bash
cd api
uv run python -m pytest -q                       # sans PostgreSQL : les tests SQL sont sautés
AIOPS_TEST_DATABASE_URL=postgresql://aiops_admin:...@127.0.0.1:5432/aiops uv run python -m pytest -q
```

Fichiers : `test_security.py` (codes 401/403/503/413/422), `test_no_secrets_in_logs.py`,
`test_rbac.py` (PostgreSQL réel).

En CI, `.github/workflows/m4-api-postgres.yml` lance toute la suite sur **PostgreSQL 17** (même
version majeure que node0) avec les migrations M2 001 → 005. Un garde-fou fait échouer le job si les
tests PostgreSQL ont été sautés au lieu de tourner.
