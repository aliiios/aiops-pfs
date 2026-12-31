# Démo de bout en bout sur node0 (soutenance)

> Objectif : montrer en direct qu'une **vraie panne** devient un **incident**, puis une **alerte**,
> puis une **notification enregistrée**, et que l'incident se **résout seul avec preuve**.
> Durée : environ 15 minutes de scénario, à lancer pendant la présentation de l'architecture.
> Rôles : M1 (Mehdi) lance la panne, M3 (Ali) garantit que le ML tourne, M4 (Ilyas) présente.

## 1. Prérequis (à cocher la veille, puis 15 min avant)

| # | Prérequis | Qui | Vérification |
|---|---|---|---|
| 1 | Services M4 déployés sur la version de `main` | M4 | `deploy/m4/node0/deploy.sh` terminé par `M4 DEMARRE` |
| 2 | Moteur ML en marche sur node0 | M3 | `analysis_results` reçoit une ligne par cible chaque minute (Grafana, panneau **Fraicheur ML** vert) |
| 3 | Alertes activées dans Prometheus | M1 | `docs/m1/prometheus-alerting.md` appliqué |
| 4 | Chaîne de notification saine | M4 | `bash /srv/aiops/m4/project/deploy/m4/node0/live-check.sh` → `CHAINE DE NOTIFICATION M4 : OK` |
| 5 | Scénario de panne prêt sur node2 | M1 | `docs/m1/cpu-pressure.md` (déploiement des scénarios fait) |
| 6 | Tunnel SSH ouvert et Grafana **déjà connecté** | M4 | voir §2 ; ne jamais afficher le mot de passe Grafana pendant la démo |
| 7 | Répétition faite une fois, captures d'écran gardées | tous | §5 (plan B) |

## 2. Préparer l'écran (PC, PowerShell)

Tunnel vers node0 (laisser cette fenêtre ouverte ; la passphrase de la clé est tapée par toi) :

```powershell
ssh -N -i C:\Users\hp\Downloads\project1 -L 8000:localhost:8000 -L 3000:localhost:3000 -L 9090:localhost:9090 -L 9093:localhost:9093 rssp@c220g1-031119.wisc.cloudlab.us
```

Onglets à ouvrir dans le navigateur :

| Onglet | Adresse | Ce qu'on y montre |
|---|---|---|
| Interface AIOps — Architecture en direct | http://127.0.0.1:8000/ui/ (jeton de lecture) | les trois machines, les signaux réels de chaque minute, l'incident qui s'allume ; « Visite guidée » pour présenter |
| Interface AIOps — Mesures / Scénarios | même page, menu de gauche | les courbes avec les minutes anormales ; la chaîne de réaction et « Rejouer sur l'architecture » |
| Grafana — AIOps — Vue globale | http://127.0.0.1:3000 | état des serveurs, CPU de l'application de lab |
| Grafana — AIOps — Incidents et ML | même Grafana | incidents ouverts / résolus, scores ML, fraîcheur ML |
| Prometheus — Alerts | http://127.0.0.1:9090/alerts | règle `AIOpsIncidentActive` qui passe en *firing* |
| Alertmanager | http://127.0.0.1:9093 | l'alerte reçue, regroupée par cible et type |

Une seconde fenêtre PowerShell avec une session SSH sur node0 (pour `live-check.sh`).

## 3. Déroulé

| Temps | Qui | Action | Ce qu'on montre et ce qu'on dit |
|---|---|---|---|
| T−2 min | M4 | `live-check.sh` | tout est **OK**, aucun incident actif : « la chaîne est prête » |
| T0 | M1 | lance la pression CPU sur node2 (`docs/m1/cpu-pressure.md`, ~15 min : 5 normal, 5 pression, 5 retour) | — |
| T0 → T+5 | M4 | présente l'architecture (`docs/m4/README.md` §2) | Grafana **Vue globale** : tout est vert (phase normale) |
| T+5 | — | la pression commence | Grafana : le CPU de `s3.lab-api` monte |
| T+6 → T+8 | — | le ML marque les minutes anormales, le worker ouvre l'incident | expliquer le déroulé d'une minute (README §3) : ETL → ML (W+30 s) → worker (W+40 s) |
| dès l'incident | M4 | Grafana **Incidents et ML** | « Incidents ouverts » = 1, avec la cible et le type (`anomaly:cpu_pct`) |
| + ≤ 30 s | M4 | onglet Prometheus | `AIOpsIncidentActive` *firing*, libellés `target_id` et `type` = la cible touchée |
| + 30 s | M4 | onglet Alertmanager, puis `live-check.sh` | l'alerte est reçue ; la ligne de l'incident affiche **série → alerte Prometheus → alerte Alertmanager → reçu firing en base** |
| T+10 | — | fin de la pression | « le CPU redescend, mais l'incident **reste ouvert** : il faut une preuve » |
| T+13 → T+14 | — | 3 minutes normales consécutives | l'incident passe à **résolu** dans Grafana (hystérésis) |
| + ≤ 5 min | M4 | `live-check.sh` | « reçu resolved en base » : la fin de l'alerte est notifiée, **après** la résolution par le worker |
| fin | M4 | `collect-evidence.sh` | archive de preuves sans secret (§4) |

Les temps T+6 → T+14 dépendent du modèle de M3 et de la charge réelle : les **mesurer pendant la
répétition** et ajuster le discours.

Phrases clés à dire :
- « Un incident, c'est **un** problème sur **une** cible : 10 minutes de CPU haut donnent **un** incident, pas 10 alertes. »
- « L'incident ne se ferme pas à la première minute normale : il faut **3 minutes normales de suite**. »
- « Si le ML s'arrête, l'incident passe en **inconnu**, jamais en résolu : on n'annonce pas une guérison qu'on n'a pas vue. »
- « La notification est enregistrée et rattachée à l'incident, mais elle ne le modifie jamais : **une seule source de vérité**, le worker. »

## 4. Après la démo : garder les preuves

```bash
bash /srv/aiops/m4/project/deploy/m4/node0/collect-evidence.sh
```

L'archive (`/tmp/m4-evidence-<date>.tar.gz`) contient l'état de l'API, des incidents, des
notifications, de Prometheus et d'Alertmanager, les journaux et la sortie de `live-check.sh`,
avec l'empreinte de chaque fichier. Elle est **vérifiée sans secret** avant d'être créée.
La récupérer sur le PC :

```powershell
scp -i C:\Users\hp\Downloads\project1 "rssp@c220g1-031119.wisc.cloudlab.us:/tmp/m4-evidence-*.tar.gz" "$env:USERPROFILE\Downloads\"
```

## 5. Plans de secours

| Problème le jour J | Plan |
|---|---|
| Le ML ne tourne pas (pas d'incident possible) | montrer la **preuve de notification** (`notification-proof.md` + `evidence/notification-proof.json`, 13/13) et rejouer en direct une panne courte qui ne dépend pas du ML : base coupée 20 s pour l'API (`failure-scenarios.md`, scénario 4) → `/ready` 503 puis 200 |
| Le ML ne détecte pas la pression CPU | même plan ; le dire franchement : la détection est la partie de M3, M4 garantit le traitement d'un signal |
| Les alertes ne sont pas activées dans Prometheus | `live-check.sh` montre exactement quel maillon manque ; montrer l'incident dans Grafana et l'API, puis la preuve de notification |
| Accès CloudLab expiré | montrer l'archive de `collect-evidence.sh` faite pendant la répétition, les captures d'écran, et la preuve de notification |
| Réseau de la salle coupé | captures d'écran de la répétition (Grafana, Prometheus, Alertmanager, sortie de `live-check.sh`) |

**Répétition (obligatoire, une fois)** : dérouler le §3 en entier avec M1 et M3, faire les captures
d'écran de chaque étape, lancer `collect-evidence.sh`, et noter les temps réels observés.
