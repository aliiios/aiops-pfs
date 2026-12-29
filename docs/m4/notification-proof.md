# Preuve de notification de bout en bout (M4, issue #30)

> Critère d'acceptation de #30 : « expliquer l'architecture et la preuve de notification ».
> Architecture : `README.md`. Ce document décrit la preuve, comment la rejouer et ce qu'elle montre.

## 1. Ce qui est prouvé

Qu'un incident ouvert par le worker produit **réellement** une notification, reçue par l'API,
enregistrée et rattachée au **bon** incident ; puis que la fin de l'incident produit un message
`resolved`, sans que la notification ne ferme jamais l'incident elle-même.

```
résultat ML anormal ──> worker M4 ──> incident "open" ──> API /metrics ──> Prometheus (règle AIOpsIncidentActive)
   (rôle aiops_ml)                                                              │
                                                                                v
 table notifications <── API (webhook + jeton) <── Alertmanager (regroupement, 30 s)
```

## 2. Comment c'est construit (et pourquoi on peut y croire)

| Élément | Dans la preuve | Identique à la production ? |
|---|---|---|
| Schéma PostgreSQL | migrations **001 → 005** + catalogue de M2, appliquées sur une base **jetable** | oui (fichiers de `main`) |
| Droits | comptes `aiops_api_svc` et `aiops_ml_svc` créés dans les rôles de M2, mots de passe aléatoires | oui (mêmes rôles) |
| Worker, API | le **vrai** code M4 (`python -m aiops_api.worker`, `uvicorn aiops_api.main:app`) | oui ; seul l'intervalle du worker passe de 60 s à 5 s pour aller plus vite |
| Prometheus | binaire officiel **3.17.0** (même version que M1) ; règles `alerts/rules/incidents.yml` **copiées telles quelles** ; job `aiops-api` **copié** de `monitoring/prometheus/prometheus.yml` | oui ; seule l'adresse de l'API change |
| Alertmanager | binaire officiel **0.35.1** (même version que le déploiement) ; `alerts/alertmanager.yml` | oui ; seules l'URL du webhook et le chemin du fichier jeton changent |
| Moteur ML (M3) | **simulé** : le script écrit un résultat valide par minute (contraintes du schéma respectées), avec le rôle `aiops_ml`, à W + 30 s comme le vrai moteur | non : la détection elle-même n'est pas l'objet de cette preuve |
| Sonde HTTP (Blackbox) | absente : la cible est un **hôte** (`s3.host`), qui n'a pas de sonde HTTP | — |

Des tests (`tests/api/test_notification_proof.py`) garantissent que les configurations utilisées
par la preuve restent **identiques à `main`**, sauf les adresses : si quelqu'un change les règles
ou `alertmanager.yml`, la preuve teste automatiquement la nouvelle version.

Sécurité : tout tourne en local (`127.0.0.1`), dans un dossier temporaire supprimé à la fin, même
après une erreur ou un `Ctrl+C`. Les mots de passe et jetons sont générés à chaque lancement, ne
sont jamais affichés, et le script **vérifie** qu'ils n'apparaissent ni dans les journaux des
5 processus ni dans le fichier de preuve.

## 3. Les vérifications (toutes doivent passer)

| # | Vérification | Ce que ça prouve |
|---|---|---|
| 1 | Prometheus charge les 3 règles M4 | le fichier de règles est valide |
| 2 | webhook : 401 sans jeton, 403 avec le jeton de lecture | personne ne peut injecter de fausse alerte |
| 3 | le worker ouvre l'incident à partir du résultat ML | M3 → M4 |
| 4 | `AIOpsIncidentActive` déclenchée avec le bon `target_id` et le bon `type` | M4 → M1 (`honor_labels` garde la cible) |
| 5 | Alertmanager livre et l'API enregistre la notification | M1 → Alertmanager → M4 |
| 6 | la notification est rattachée au **bon** incident (`incident_id`) | historique exploitable |
| 7 | le reçu ne modifie pas l'incident | une seule source de vérité |
| 8 | résolution **exactement** à la 3e fenêtre saine consécutive | hystérésis |
| 9 | reçu `resolved` enregistré, même incident | message de fin |
| 10 | l'incident était déjà résolu **avant** le reçu `resolved` | la notification ne ferme jamais l'incident |
| 11 | exactement 1 reçu `firing` + 1 `resolved`, aucun autre | pas de spam, pas de doublon |
| 12–13 | aucun secret dans les journaux ni dans la preuve | journaux sûrs |

## 4. Résultat enregistré

Fichier : `evidence/notification-proof.json` — produit le 27/12/2026 sur le commit `e5a9dcb`
(dépôt sans modification locale), PostgreSQL 16, Prometheus 3.17.0, Alertmanager 0.35.1.
Résultat : **13 / 13 vérifications OK**. Historique de l'incident : `opened`, `updated` × 3,
`resolved`.

| Étape | Heure (UTC) | Écart | Explication |
|---|---|---|---|
| incident ouvert par le worker | 23:49:25 | — | — |
| alerte Prometheus active | 23:49:32 | + 7 s | lecture de `/metrics` et évaluation des règles, toutes les 15 s (≤ 30 s) |
| notification enregistrée en base | 23:50:02 | + 30 s | `group_wait` d'Alertmanager |
| incident résolu par le worker | 23:52:47 (fenêtre 23:52) | 3 fenêtres saines | hystérésis |
| reçu `resolved` enregistré | 23:55:02 | + 2 min 15 s | prochain `group_interval` d'Alertmanager (≤ 5 min) |

Sur 4 passages complets : **36 à 45 s** entre l'ouverture de l'incident et la notification
enregistrée. Le délai du message `resolved` dépend du cycle de regroupement d'Alertmanager
(jusqu'à 5 min) : c'est un réglage (`group_interval`), pas une lenteur du code.

Libellés de l'alerte : `target_id`, `type`, `severity` décrivent la cible touchée ; `host_id`,
`service_id`, `kind`, `env`, `job`, `instance` viennent du job de scrape et désignent l'API
(voir `operator-guide.md` §3).

## 5. Rejouer la preuve

Prérequis : une machine **Linux** (ou WSL) avec Python, `uv`, PostgreSQL (binaires `initdb` /
`pg_ctl`, aucun serveur à lancer), et un compte **non root** (PostgreSQL refuse root).

```bash
# 1. Binaires officiels, mêmes versions que le projet, empreintes vérifiées
mkdir -p ~/aiops-proof && cd ~/aiops-proof
base=https://github.com/prometheus
curl -fsSLO $base/prometheus/releases/download/v3.17.0/prometheus-3.17.0.linux-amd64.tar.gz
curl -fsSL  $base/prometheus/releases/download/v3.17.0/sha256sums.txt -o prom.sha256
curl -fsSLO $base/alertmanager/releases/download/v0.35.1/alertmanager-0.35.1.linux-amd64.tar.gz
curl -fsSL  $base/alertmanager/releases/download/v0.35.1/sha256sums.txt -o am.sha256
sha256sum -c --ignore-missing prom.sha256 && sha256sum -c --ignore-missing am.sha256   # 2 x "OK"
tar -xzf prometheus-3.17.0.linux-amd64.tar.gz && tar -xzf alertmanager-0.35.1.linux-amd64.tar.gz

# 2. Preuve (depuis api/ du dépôt) : ~1 min, ou 6 à 9 min avec --with-resolve
cd <dépôt>/api
uv run python ../scripts/m4/notification_proof.py \
  --prometheus ~/aiops-proof/prometheus-3.17.0.linux-amd64/prometheus \
  --alertmanager ~/aiops-proof/alertmanager-0.35.1.linux-amd64/alertmanager \
  --pg-bin /usr/lib/postgresql/16/bin \
  --with-resolve --evidence ../docs/m4/evidence/notification-proof.json
```

Dernière ligne attendue : `PREUVE DE NOTIFICATION : TOUT OK` (code de sortie 0). Toute
vérification en échec donne le code 1 et indique laquelle ; `Ctrl+C` donne le code 130, et
l'environnement jetable est quand même nettoyé (processus arrêtés, dossier supprimé : vérifié).

## 6. Limites (ce que cette preuve ne montre pas)

- La **qualité de détection** du ML : le résultat anormal est fourni par le script.
- Le réseau Docker et le déploiement de node0 : couverts par `deploy/m4/README.md` et
  `failure-scenarios.md`. Sur node0, l'activation des règles par M1 (`docs/m1/prometheus-alerting.md`)
  se vérifie avec un incident réel, en suivant `operator-guide.md` §4.2.
- Un canal humain (e-mail, messagerie) : non configuré ; le récepteur est l'API (historique).
