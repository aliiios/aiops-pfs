# M4 — Backend, alerting et visualisation : vue d'ensemble

> Auteur : M4 (Ilyas). Public : encadrant, jury, équipe, opérateur.
> Ce document explique **ce que fait la partie M4, pourquoi elle est construite ainsi, et comment
> on prouve qu'elle marche**. Les détails sont dans les documents listés à la fin.

## 1. Le rôle de M4 en une phrase

Le moteur ML (M3) dit, chaque minute, si une machine ou une application se comporte bizarrement.
**M4 transforme ces signaux bruts en incidents fiables** (un problème = un incident, qui ne se ferme
qu'avec une preuve), **les expose** (API, Grafana) et **fait partir une notification** quand un
incident est actif.

## 2. Architecture

```mermaid
flowchart LR
    subgraph M1[M1 - Infrastructure]
        NE[node_exporter / cAdvisor]
        BB[Blackbox<br/>sonde HTTP]
        P[Prometheus]
    end
    subgraph M2[M2 - Données]
        ETL[ETL] --> DB[(PostgreSQL)]
    end
    subgraph M3[M3 - ML]
        ML[moteur ML]
    end
    subgraph M4[M4 - cette partie]
        W[worker d'incidents]
        API[API FastAPI]
        AM[Alertmanager]
        G[Grafana]
    end
    NE --> P --> ETL
    DB -- metric_windows --> ML -- analysis_results --> DB
    DB -- analysis_results --> W
    BB --> P -- état de la sonde --> W
    W -- incidents + historique --> DB
    DB --> API
    P -- lit /metrics --> API
    P -- règles d'alerte --> AM
    AM -- webhook + jeton --> API
    API -- notifications --> DB
    DB --> G
    P --> G
```

| Composant | Rôle | Code / configuration |
|---|---|---|
| **Worker d'incidents** | Lit les résultats ML de chaque minute, applique le cycle de vie, écrit incidents + historique | `api/src/aiops_api/worker/`, `services/incident_lifecycle.py` |
| **API** | Lecture (résultats, incidents), `/metrics` pour Prometheus, réception des notifications | `api/src/aiops_api/routes/` |
| **Règles d'alerte** | Transforment « incident actif » en alerte | `alerts/rules/incidents.yml` |
| **Alertmanager** | Regroupe, évite le spam, livre au webhook | `alerts/alertmanager.yml` |
| **Grafana** | 3 tableaux de bord en lecture seule | `dashboards/` |
| **Déploiement** | Compose M4 sur S1 (node0) | `deploy/m4/` |

## 3. Le déroulé d'une minute

Une « fenêtre » W = la minute qui se termine à W (ex. W = 10:05 couvre 10:04:00 → 10:05:00).

| Instant | Qui | Quoi |
|---|---|---|
| W | — | la minute se ferme |
| ≈ W + 18 s | ETL (M2) | agrège la minute dans `metric_windows` |
| ≈ W + 30 s | ML (M3) | écrit tous les résultats de la minute dans `analysis_results` (une transaction) |
| W + 40 s | worker (M4) | traite la fenêtre : ouvre / garde / résout les incidents |
| ≤ W + 55 s | Prometheus | lit `/metrics` (toutes les 15 s) et évalue la règle (toutes les 15 s) |
| + 30 s | Alertmanager | attente de regroupement (`group_wait`), puis webhook vers l'API |

Mesuré par la preuve (section 6) : **36 à 45 s entre l'incident ouvert et la notification
enregistrée** (4 passages). Le délai entre le début d'une panne et l'incident dépend surtout du ML
(il faut que la minute soit finie et analysée).

## 4. Les choix et leur justification

| Choix | Pourquoi | Alternative écartée |
|---|---|---|
| Un incident = une clé **(cible, type)** | 60 alertes « CPU haut » de suite ne font qu'**un** incident | une alerte par minute : spam, aucun historique lisible |
| Résolution seulement après **3 minutes normales consécutives** (hystérésis) | évite le « clignotement » ouvert/fermé quand la valeur oscille autour du seuil | fermer à la 1re minute normale |
| **Donnée absente ≠ guérison** : l'incident passe en `unknown` | si le ML ou l'ETL tombe, on ne sait pas ; fermer serait mentir | traiter l'absence comme « normal » |
| Rechute dans les **10 min** = même incident rouvert (`reopen_count`, `flapping`) | un problème qui revient est le même problème | créer un nouvel incident à chaque rechute |
| Applications : la **sonde HTTP** doit être saine pour résoudre (règle 9 stricte) ; une panne HTTP de 3 min ouvre un incident `availability` (règle 13) | un service peut avoir un CPU normal et être pourtant **injoignable** | se fier au seul ML |
| **Un seul worker actif** (verrou PostgreSQL) ; curseur sauvegardé ; rattrapage ≤ 30 min | un redémarrage ne perd ni ne double rien | état en mémoire : perdu au redémarrage |
| Tout est écrit dans **une transaction par minute** | jamais d'état à moitié écrit après une panne | plusieurs écritures indépendantes |
| Les **notifications passent par Prometheus + Alertmanager**, pas directement par le worker | outils standard : regroupement, répétition, inhibition, `resolved` gratuits | envoyer des e-mails depuis le code |
| La notification **ne modifie jamais** l'incident ; elle est seulement enregistrée et rattachée | une seule source de vérité : le worker. Pas de boucle | laisser l'alerte fermer l'incident |
| **Deux jetons séparés** (lecture / webhook), refus par défaut, secrets en fichiers, journaux filtrés | un jeton volé ne donne qu'un seul droit ; jamais de mot de passe dans un journal | un seul jeton partagé |
| Ports publiés sur **127.0.0.1** seulement (accès par tunnel SSH) | rien n'est exposé sur le réseau du labo | ports ouverts à tous |

## 5. Ce que M4 reçoit et fournit (contrats)

| Avec | M4 reçoit | M4 fournit |
|---|---|---|
| **M2** (base) | schéma (`data/migrations/`), catalogue `targets`, comptes `aiops_api_svc` / `aiops_grafana_svc` | tables `incidents`, `incident_events`, `notifications` et le curseur du worker (table `cursors`) remplis |
| **M3** (ML) | `analysis_results` (contrat `contracts/result.schema.json`) | ordre de priorité des méthodes : `isolation_forest` > `mad` > `static` |
| **M1** (infra) | Prometheus (sonde Blackbox `probe_success`), réseau Docker, configuration de chargement des règles | `GET /metrics` (`aiops_incident_active`, `aiops_source_up`), `alerts/rules/incidents.yml` |
| **Utilisateurs** | — | API documentée (OpenAPI), Grafana, notifications |

## 6. Preuves

| Exigence | Preuve |
|---|---|
| Le cycle de vie fait ce qui est écrit | tests unitaires par règle (`tests/api/`) |
| Chaîne de notification complète | **`notification-proof.md`** : vrais Prometheus, Alertmanager, worker, API et PostgreSQL ; résultat dans `evidence/notification-proof.json` |
| Sécurité (401/403/503/413/422, journaux sans secret) | `security.md` + tests |
| Pannes (base coupée, Prometheus arrêté, redémarrage, coupure réseau) | `failure-scenarios.md` + `scripts/m4/` |
| Déploiement réel | node0 sur `main` (`0be7f5f`) : `deploy.sh`, puis `scenarios.sh` → `SCENARIOS M4 : TOUS OK` (28/12/2026) |
| Chaîne de notification en production | `live-check.sh` (après activation des alertes par M1), archive `collect-evidence.sh` |

## 7. Limites connues (honnêtes)

- **Un incident par (cible, type)** : deux causes différentes qui touchent la même métrique de la
  même cible dans la même période sont fusionnées. Piste : ajouter une « signature » (ex. conteneur
  ou processus responsable, via cAdvisor) dans la clé.
- Les libellés `host_id`, `service_id`, `kind`, `env` d'une alerte d'incident viennent du job de
  scrape et décrivent **l'API**, pas la cible touchée : seuls `target_id`, `type`, `severity`
  décrivent la cible (voir `operator-guide.md`). Évolution possible, à décider avec M1 : exporter
  les vrais libellés de la cible depuis le catalogue.
- Le récepteur des notifications est l'API elle-même (preuve et historique). Un canal humain
  (e-mail, Slack…) s'ajoute dans `alerts/alertmanager.yml` sans toucher au code.
- La qualité de détection dépend du ML (M3) ; M4 garantit seulement qu'un signal est traité
  correctement et qu'une absence de signal n'est jamais prise pour une guérison.

## 8. Index des documents M4

| Document | Contenu |
|---|---|
| `incident-lifecycle.md` | règles détaillées du cycle de vie (états, transitions 1 → 14) |
| `api-guide.md` | utiliser l'API : authentification, routes, codes, exemples |
| `interface-web.md` | interface web (Architecture en direct, Mesures, Scénarios) : ouvrir, lire, règles, limites |
| `operator-guide.md` | exploitation : vérifications, réponse à chaque alerte, pannes, jetons |
| `alerting.md` | Alertmanager et webhook |
| `notification-proof.md` | preuve de notification de bout en bout, reproductible |
| `security.md` | jetons, journaux, moindre privilège, test de charge |
| `failure-scenarios.md` | matrice des pannes et démonstration |
| `grafana-mockups.md` | conception des tableaux de bord |
| `demo.md` | démonstration de bout en bout sur node0 (déroulé, phrases clés, plans de secours) |
| `bilan-individuel.md` | bilan individuel de M4 |
| `../../deploy/m4/README.md` | déploiement pas à pas sur node0 ; §8 : scripts `deploy/m4/node0/` (déploiement, vérification de la chaîne, pannes, preuves) |
| `../../contracts/openapi.json` | contrat OpenAPI de l'API |
