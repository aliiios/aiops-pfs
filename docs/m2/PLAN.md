# Plan M2 actualisé — Niveau 1 AIOps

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
| Ground truth/dataset : splits chronologiques par run, manifest JSON + SHA-256, CSV/Parquet, dictionnaire, sans labels dans les features (p. 6, 10–12, 17–20) | Pipeline réalisé; dataset final J10 partiel/non validé | Import transactionnel/idempotent, labellisation whole-run et phase, exclusions auditées, split chronologique par run, export CSV séparé features/ground truth, hashes/manifeste immuable, tests de fuite/chevauchement. Dataset pilote versionné cloudlab-lab-api-20261220-v1 documenté. | Le pilote se concentre sur s3.lab-api et une expérience CPU pressure selon docs/m2/datasets.md. Il ne constitue pas le jeu final J10 des familles/runs approuvés. Pas de data card autonome retrouvée. La copie M3 existe au chemin documenté sous /home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1/ sur node-1; manifeste et 8 sommes valides. Le dataset reste un pilote, non le gel J10. |
| Rétention, backups S2 + hors CloudLab, restore distinct, checksums, scénarios disque/DB, RPO/RTO (p. 6, 17–19) | Réalisé et validé pour la restauration; exploitation/rétention surveillées | Tests de rétention 6/6; tests de scénarios jetables disque et panne DB passés; restauration offsite indépendante de CloudLab et sans SSH, SHA-256, tables/cursors/privilèges concordants, hashes secrets exclus; timer offsite workstation activé. Preuve 2026-12-26T210000Z : RPO 1315.519 s et RTO 10 s, objectifs PDF ≤3600/≤900 s satisfaits. PR #62 ouverte, approuvée M1, cinq jobs CI étaient verts sur c46bafa. | Reviews M3/M4 et décision de fusion #62 encore attendues. Aucun test destructif sur production. Vérifier et consigner les rétentions/copies aux emplacements définis sans supprimer de données. |
| Dockerfile ETL, health/metrics, CI, comptes refusés, stale/retry, logs sans mot de passe (p. 6, 12, 18–19) | Dockerfile, tests et logs présents; endpoint/healthcheck ETL partiels | Dockerfile non-root; Compose ETL et tests unitaires, SQL et intégration PostgreSQL; logs de cycle en JSON sans secret. | Le processus ETL est un worker CLI; le service Compose ETL n’a pas de healthcheck ni d’endpoints ETL /health et /metrics. L’API M4 possède ses endpoints, mais ils ne prouvent pas la santé/fraîcheur ETL. L’issue mentionne pytest alors que le projet lance unittest; confirmer l’acceptation ou faire découvrir la suite par pytest sans remplacer les tests. |
| Documentation, runbooks, data card, bilan individuel et démo de reprise (p. 6, 19–21) | Runbooks et docs de schéma/ETL/dataset/DR réalisés; livrable académique partiel | docs/m2 contient postgresql, etl, deployment-s1, datasets, backup_restore et preuves de restauration. | Data card structurée et bilan de contribution M2 absents des fichiers examinés. Démo/relecture croisée finale non attestées. Le format de cours est à demander avant de figer le rapport. |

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
2. **Définir puis instrumenter la santé ETL.** Cadrer avec M1/M4 la découverte Prometheus et la sémantique de santé d’un worker batch : dernier cycle réussi, retard du checkpoint, qualité/compteurs de batch, panne Prometheus/SQL et stale. Ajouter seulement le mécanisme minimal compatible avec Compose et le contrat de monitoring; ne pas présenter une simple présence du PID comme fraîcheur des données. Ajouter un healthcheck adapté et les tests qui manquent. Les endpoints HTTP de l’API M4 ne remplacent pas cette preuve. Le choix d’hébergement /health et /metrics reste soumis à la réponse du propriétaire et à l’accord M1.
3. **Importer et réconcilier le nouveau ground truth, puis construire le dataset J10 avec M1/M3.** Le lot staging du 26 décembre a 144 runs done, 4 aborted et 2 cas isolés; un run interrupted reste en statut running dans PostgreSQL. Le lot de base confirmé à importer contient 148 insertions prévisionnelles et une transition running→done; le cas validation-only reste suspendu jusqu’à la décision CF6C. Confirmer labels/config_hash et les scénarios approuvés, notamment CF6C. Construire une version immuable après validation du split chronologique et du gap lookback/horizon, vérifier absence de fuite, produire manifest/checksums, dictionnaire et data card. Aucun résultat scientifique ne doit être inventé.
4. **Publier les prochains datasets vers S2.** Le pilote v1 est déjà disponible et vérifié sur node-1 au chemin documenté dans docs/m2/datasets.md. Pour chaque nouvelle version immuable, faire confirmer le protocole de transfert/consommation M3, puis vérifier manifeste et SHA-256 côté producteur et consommateur; ne jamais écraser une version.
5. **Automatiser le transfert et l’import après coordination d’accès.** Le worker node-0 et le chemin producteur node-2 sont identifiés, mais node-0 ne dispose pas d’accès SSH node-2 et la lecture du spool est refusée au compte courant. Demander à M1 un transfert push/pull restreint et documenté; développer/tests en local avant de demander l’installation ou l’activation d’un timer.
6. **Mesurer les critères opérationnels en sain et en panne.** Sur des essais autorisés et isolés : couverture de fenêtres valides ≥95 % en phase saine, lag p95 ≤90 s, stale >120 s détecté, replay 2× sans doublon, taux de reprise et limites de lot. Garder numérateur/dénominateur, run_id, heures UTC et config_hash. Séparer clairement mesures saines, récupération et fixtures synthétiques.
7. **Terminer les revues de la restauration.** Conserver les preuves déjà valides de #62 et demander/attendre revues M3/M4. Ajouter des pièces uniquement si la revue identifie un manque concret. Ne pas relancer ou refaire le backup/restore déjà prouvé sans motif; aucune fusion de PR sans autorisation explicite.

### P1 — documentation et livraison J11–J14

7. Écrire une data card fondée sur le manifest réel : provenance, date/version, cibles/runs, splits, schéma, comptes, limites/biais, checksums et règles d’usage. Exclure secrets et données lourdes du dépôt.
8. Préparer le bilan individuel M2 et le guide de démo : qualité SQL, ETL, import run_id, replay, backup/restore, limites et preuves. Adapter le rendu au barème transmis par le propriétaire.
9. Faire une relecture circulaire M1→M4→M3→M2 sur interfaces et preuves; exécuter la validation finale autorisée après les changements de code, documenter les résultats exacts et publier le tag/rapport commun seulement dans le processus d’équipe.

## Dépendances

- **M1** : catalogue métrique, labels et scrape Prometheus, réseau/ACL, définition de la santé ETL, autorisation et isolation du laboratoire, scénarios communs et collecte J10. M1 possède l’infrastructure et l’issue #8; M2 ne teste pas une panne sur S1/S2 de production.
- **M3** : schéma features, counts et seuils de qualité, politique d’historique/lookback/horizon, splits et évaluation held-out, consommation du manifest et copie S2. M3 doit revoir #74 et le dataset final.
- **M4** : tables/rôles, vues et health/metrics de l’API, alertes et dashboard; revue de restauration/rôles/cursors dans #62. L’API M4 est le consommateur des vues/résultats mais n’est pas l’endpoint de santé du processus ETL.
- **M1/M2/M3/M4** : l’acceptation finale demande code, test, preuve, documentation, intégration de bout en bout et limites honnêtes. Les contrats partagés changent par PR propriétaire et accord des consommateurs.

## Règle de clôture

Une issue fermée ou un test unitaire n’est pas à lui seul une preuve de satisfaction du PDF. Clore une exigence uniquement avec implémentation identifiable, test reproductible, preuve datée/horodatée si elle concerne l’exploitation, documentation et revue des dépendances. Si une mesure n’existe pas, l’indiquer comme non mesurée.
