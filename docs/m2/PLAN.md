# Plan M2 actualisé — Niveau 1 AIOps

## Mise à jour prioritaire — 2026-12-27

- PR #74 : fusionnée dans main, contrat counts ETL/M3 intégré.
- PR #75 : approuvée par M1/M3 et fusionnée (84da373).
- PR #76 : approuvée par M1 et fusionnée (5271a88).
- PR #73 : fusionnée (8fd3c33).
- PR #62 : approuvée par M1/M3 ; revue M4 encore attendue.
- PR #77 : la régression counts précédemment signalée
  n'est pas établie par le diff réel de la PR.
  Un commentaire de correction a été publié.
  La simulation de fusion révèle un conflit dans le workflow CI.
- Issue #13 : dataset final J10 toujours en attente des approbations
  par run et de la validation du protocole avec M1/M3.
- Issue #15 : code intégré ; configuration Prometheus et validation
  CloudLab à coordonner avec M1.
- Issue #16 : documentation technique présente, finalisation restante.

Cette mise à jour prévaut sur les anciens états de PR et de branches
conservés ci-dessous à titre historique.


Mise à jour : 2026-12-26  
Référence de cadrage : AIOps_Niveau_1_Architecture_Repartition_14_Jours.pdf, ENSA Marrakech, 18 décembre 2026, 21 pages. Fichier local : ~/Projects/aiops-context/AIOps_Niveau_1_Architecture_Repartition_14_Jours.pdf. SHA-256 : 3c0a279029f01281613082613502a2f5a28a8a605ac246c23d3a3d3f33c449a3.

Ce plan ne rouvre pas les composants déjà livrés. Il cible leurs écarts prouvés, les validations restantes et les dépendances de niveau 1. Le PDF précise que ses seuils sont des objectifs initiaux à mesurer, pas des résultats acquis.

## Décision de périmètre

M2 est responsable du schéma SQL et des garanties ETL, du client Prometheus, des jeux de données et labels, des sauvegardes/restaurations, des scénarios disque/DB jetables et des preuves/data card. Les contrats communs sont maintenus par M2 avec accord de leurs producteurs et consommateurs.

Rester au Niveau 1 : PostgreSQL, ETL Python, Prometheus, jeux de données versionnés, restauration et scénario d’alerte/intégration du monorepo. Ne pas introduire Kubernetes, Helm, Argo CD, MLflow, Kafka/Spark, Loki/Tempo, RCA avancée, copilot, remédiation automatique ou une interface React. Ne pas ajouter une nouvelle chaîne de données ou réécrire les composants qui satisfont déjà leur contrat.

## Matrice exigences M2 contre dépôt et preuves

| Lot du PDF | État constaté | Validation ou preuve disponible | Écart qui reste |
|---|---|---|---|
| Contrats SQL/JSON v1, migrations, index, rôles (p. 6, 10–12) | Réalisé et validé | Migrations 001–005, tables targets/features/experiment_runs/analysis_results/incidents/notifications/cursors, contraintes, vues, rôles sans superuser applicatif, fixtures et tests SQL. #42, #43, #57 fusionnées. | Préserver la revue consommateur pour toute incompatibilité. Le nouveau plafond de counts attend la revue M3 dans #74. |
| Client Prometheus query_range : step 60, fenêtre UTC fermée, retry borné, NaN/absence explicites (p. 6, 11–12) | Réalisé et validé au niveau code/tests, avec preuve live partielle | Client parser, timeout/retry et valeurs absentes; tests mock/HTTP; doc de smoke live pour les dix métriques; #47/#58 fusionnées. | La conformité en phase saine doit être mesurée avec les critères de couverture et de latence du PDF, pas déduite des seuls tests. |
| ETL : normalisation, agrégats/qualité, upsert transactionnel, checkpoint après commit, lots bornés, lag (p. 6, 11–12, 18–19) | Fonctionnalité réalisée; validation d’exploitation partielle | Pipeline minute UTC, replay/upsert/checkpoint atomique, retry et batch borné. Tests unitaires et PostgreSQL jetable; preuve de reprise live après incident Prometheus (6 fenêtres, 24 lignes; 18 valid et 6 partial). Logs JSON de synthèse. #12/#58 fusionnées. | La preuve de reprise à 75 % de lignes valides est un cas de récupération et ne satisfait ni ne réfute le seuil de 95 % en phase saine. Lag p95 ≤90 s et stale >120 s ne sont pas encore documentés comme mesures. |
| Counts ETL vers contrat M3 | Écart actif sur la base main de cadrage | Le commit 0ebc762 de la branche fix/m2-etl-m3-counts borne à 4 le count transmis tout en agrégeant les valeurs utilisables; 16 tests ciblés et 207 tests data/ETL ont passé, 10 tests PostgreSQL ignorés en mode unitaire, Ruff F passé. PR #74 ouverte et mergeable. | Le code de cette branche n’est pas encore dans main. Revue M3 et validation du sens du champ count requises avant de déclarer le contrat réconcilié. |
| Ground truth/dataset : splits chronologiques par run, manifest JSON + SHA-256, CSV/Parquet, dictionnaire, sans labels dans les features (p. 6, 10–12, 17–20) | Pipeline réalisé; candidat 2026-12-27 vérifié; dataset final J10 partiel/non validé | Candidat `cloudlab-lab-api-20261227-candidate-v1` : 77 fenêtres du pilote, 8 827 exclusions; 8/8 hashes valides sur node-0/node-1 et loader actuel #68 accepté. Data card/dictionnaire versionnés dans la branche #75. | Aucun run du nouvel import n’est approuvé. M1 a identifié CF6C (`88cf4ab0-130c-464b-80b0-e3dc54e69e1e`); le splitter M2 l’exclut par défaut de tout split futur et conserve l’ID/métadonnées dans le manifest/audit. Le candidat immuable antérieur n’a pas été modifié. Candidat petit et non représentatif d’une évaluation finale; approbations et protocole final M1/M3 manquants. |
| Rétention, backups S2 + hors CloudLab, restore distinct, checksums, scénarios disque/DB, RPO/RTO (p. 6, 17–19) | Réalisé et validé pour la restauration; exploitation/rétention surveillées | Tests de rétention 6/6; tests de scénarios jetables disque et panne DB passés; restauration offsite indépendante de CloudLab et sans SSH, SHA-256, tables/cursors/privilèges concordants, hashes secrets exclus; timer offsite workstation activé. Preuve 2026-12-26T210000Z : RPO 1315.519 s et RTO 10 s, objectifs PDF ≤3600/≤900 s satisfaits. PR #62 ouverte, approuvée M1, cinq jobs CI étaient verts sur c46bafa. | Reviews M3/M4 et décision de fusion #62 encore attendues. Aucun test destructif sur production. Vérifier et consigner les rétentions/copies aux emplacements définis sans supprimer de données. |
| Dockerfile ETL, health/metrics, CI, comptes refusés, stale/retry, logs sans mot de passe (p. 6, 12, 18–19) | Implémenté et CI validée sur branche dédiée, pas encore déployé | `/health`, `/metrics`, Compose healthcheck, compteurs/lag/cursor/dépendances et tests HTTP. 209 tests data locaux passent (10 PG sautés localement); CI #76 5/5, dont PostgreSQL integration. | Scrape M1 et validation de bout en bout restent requis. Aucun déploiement CloudLab effectué. |
| Documentation, runbooks, data card, bilan individuel et démo de reprise (p. 6, 19–21) | Documentation technique en cours de livraison | docs/m2 contient postgresql, etl, deployment-s1, datasets, data card, dictionnaire, runbook sync, preuve backup/restore et bilan individuel provisoire sur #75. | Format de cours et démo finale/croisée à confirmer. |

## Jalons J1–J14 : état utile

| Jalon | Attente M2 du PDF | État |
|---|---|---|
| J1–J2 | Schéma/fixtures, migrations/rôles, parser mock | Réalisé; #42/#43 et tests de schéma. |
| J3–J4 | query_range réel, fenêtres minute, upsert, checkpoint, slice source→PostgreSQL | Réalisé; ETL et déploiement S1 documentés; reprise live déjà observée. |
| J5–J7 | Scénarios disque/DB jetables, labels/splits, quality flags et premier split | Code/test de scénario et pipeline de dataset présents; jeu final et couverture expérimentale restent partiels. |
| J8–J9 | Répétition DB/disque, lag/recovery, backup distant et restore isolé | Restore indépendante réalisée avec preuves; mesures répétées du lag et preuve consolidée de scénarios encore à compléter. |
| J10 | Reprise transactionnelle, mesure qualité, gel du dataset test | Non atteint : dataset actuel déclaré pilote, runs/évaluation J10 à compléter. |
| J11–J12 | Rétention/grants/runbook, data card, gel fonctionnel et CI/smoke | Rétention, grants, runbook et CI réalisés; data card et gel du dataset final absents. |
| J13–J14 | Traces/hashes, rapport et démonstration ETL/historique/restore | Preuves DR et manifests existent; package final de traces/démo/rapport n’est pas attesté. |

Les jours sont les jalons du cadrage; ce tableau ne prétend pas que les tâches ont été exécutées à la date nominale du PDF.

## Plan d’action priorisé

### P0 — fermer les écarts qui bloquent l’acceptation Niveau 1

1. **Réconcilier le contrat counts ETL/M3.** Faire relire #74 par M3; confirmer que le nombre agrégé et le champ count ont un sens accepté par le producteur et le consommateur; garder les tests existants comme validation. Ne pas recopier le correctif dans une autre branche. Après revue, vérifier CI et mettre à jour ce suivi. La fusion exige l’autorisation prévue par l’équipe.
2. **Faire relire puis intégrer l’observabilité ETL.** La PR #76 expose `/health` et `/metrics`, distingue les erreurs Prometheus/PostgreSQL, mesure l’âge du cursor, les cycles et les lignes écrites, et rend le stale non sain. CI 5/5; revue/configuration scrape M1 encore attendue. Aucun changement d’infrastructure partagée n’est inclus.
3. **Obtenir les approbations puis construire le jeu J10 avec M1/M3.** Le lot est importé (148 insertions, une transition `running → done`; rejeu 149 inchangés) et le validation-only est exclu. Obtenir les approbations/config_hash autoritatifs, les phases/preuves par run et le protocole exact de splits; la politique CF6C est déjà en place. Aucun résultat scientifique ne doit être inventé.
4. **Maintenir le candidat et préparer les transferts suivants.** La version `cloudlab-lab-api-20261227-candidate-v1` est disponible sur node-1 et ses 8 hashes passent. Garder cette version immuable; publier un nouveau jeu uniquement après approbations et validation des splits.
5. **Automatiser le transfert et l’import après coordination d’accès.** Le sender rsync et le worker sont implémentés sur #75; M1 doit fournir compte/clé restreints, staging owner, textfile collector et cadence. Demander l’installation/activation séparément après validation. Aucun timer CloudLab n’est actif.
6. **Mesurer les critères opérationnels en sain et en panne.** Sur des essais autorisés et isolés : couverture de fenêtres valides ≥95 % en phase saine, lag p95 ≤90 s, stale >120 s détecté, replay 2× sans doublon, taux de reprise et limites de lot. Garder numérateur/dénominateur, run_id, heures UTC et config_hash. Séparer clairement mesures saines, récupération et fixtures synthétiques.
7. **Terminer les revues de la restauration.** Conserver les preuves déjà valides de #62 et demander/attendre revues M3/M4. Ajouter des pièces uniquement si la revue identifie un manque concret. Ne pas relancer ou refaire le backup/restore déjà prouvé sans motif; aucune fusion de PR sans autorisation explicite.

### P1 — documentation et livraison J11–J14

7. La data card et le dictionnaire du candidat réel sont versionnés sur #75; maintenir comptes/hashes synchronisés pour toute version future. Exclure secrets et données lourdes du dépôt.
8. Le bilan individuel technique provisoire est versionné sur #75. Adapter le rendu au barème transmis par le propriétaire et préparer le guide de démo : qualité SQL, ETL, import run_id, replay, backup/restore, limites et preuves.
9. Faire une relecture circulaire M1→M4→M3→M2 sur interfaces et preuves; exécuter la validation finale autorisée après les changements de code, documenter les résultats exacts et publier le tag/rapport commun seulement dans le processus d’équipe.

## Dépendances

- **M1** : catalogue métrique, labels et scrape Prometheus, réseau/ACL, définition de la santé ETL, autorisation et isolation du laboratoire, scénarios communs et collecte J10. M1 possède l’infrastructure et l’issue #8; M2 ne teste pas une panne sur S1/S2 de production.
- **M3** : schéma features, counts et seuils de qualité, politique d’historique/lookback/horizon, splits et évaluation held-out, consommation du manifest et copie S2. M3 doit revoir #74 et le dataset final.
- **M4** : tables/rôles, vues et health/metrics de l’API, alertes et dashboard; revue de restauration/rôles/cursors dans #62. L’API M4 est le consommateur des vues/résultats mais n’est pas l’endpoint de santé du processus ETL.
- **M1/M2/M3/M4** : l’acceptation finale demande code, test, preuve, documentation, intégration de bout en bout et limites honnêtes. Les contrats partagés changent par PR propriétaire et accord des consommateurs.

## Règle de clôture

Une issue fermée ou un test unitaire n’est pas à lui seul une preuve de satisfaction du PDF. Clore une exigence uniquement avec implémentation identifiable, test reproductible, preuve datée/horodatée si elle concerne l’exploitation, documentation et revue des dépendances. Si une mesure n’existe pas, l’indiquer comme non mesurée.
