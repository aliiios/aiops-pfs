# Bilan individuel technique M2 — version de suivi

**Auteur :** Andahmou-Mouatassime

**Périmètre :** PostgreSQL, ETL, datasets/ground truth, sauvegarde et reprise

**Date de mise à jour :** 2026-12-27

Ce bilan résume les faits actuellement vérifiés. Il pourra être adapté au
gabarit académique demandé par l’encadrant; aucun gabarit ou barème final n’a
été fourni dans le dépôt.

## Contributions et état des preuves

| Domaine | Développé | Tests exécutés | Validé/déployé | Limite restante |
|---|---|---|---|---|
| PostgreSQL et ETL transactionnel | Schéma v1, migrations, rôles/vues, upsert/checkpoint atomique, lots bornés et replay | Tests de contrat, unité et intégration sur PostgreSQL jetable/CI | Les tables et services sont utilisés sur S1; sauvegarde/restauration indépendante vérifiée | Les seuils d’exploitation de couverture et lag p95 doivent être mesurés continuellement |
| Import ground truth | Import transactionnel/idempotent, réconciliation des statuts, sender/worker proposés | 216 tests data passés sur la branche candidate; CI #75 5/5 verte | Import autorisé : 148 inserts, une transition `running → done`; rejeu 149 inchangés | Sender et timer CloudLab non déployés; configuration M1 attendue |
| Dataset | Pipeline immuable, splits chronologiques, audit d’exclusions, manifest, SHA-256, data card et dictionnaire | Contrôles qualité/fuite et loader actuel #68 exécutés | Candidat vérifié sur node-0 et node-1; 8/8 sommes valides | 77 fenêtres du pilote ne suffisent pas à l’évaluation finale; aucune nouvelle approbation de run |
| Sauvegarde/restauration | Scripts, rétention et runbooks dans les changements M2 dédiés | Restore isolée, checksums/tables/cursors/grants | RPO 1 315.519 s; RTO 10 s sur la preuve du 26 décembre | PR #62 ouverte; une preuve ne remplace pas la surveillance répétée |
| Santé/metrics ETL (#15) | `/health`, `/metrics`, métriques de cycles/cursor/rows/dépendances, healthcheck Compose | Suite data locale, tests HTTP et intégration CI en attente | Aucun déploiement CloudLab effectué | CI issue #15, revue M1 et configuration scrape Prometheus requises |

## Dataset et protocole

Le candidat `cloudlab-lab-api-20261227-candidate-v1` couvre
`s3.lab-api` et contient 8 904 fenêtres source (8 903 valides, une partielle),
77 fenêtres approuvées (train 10, validation 59, test 8) et 8 827 exclusions.
Le test actuel n’est pas un jeu final représentatif. Les nouveaux runs importés
ne sont pas couverts par les quatre approbations existantes. Les données brutes
restent sur les hôtes privés et ne sont pas versionnées dans Git. CF6C demeure
non identifié; aucun label n’est déduit du nom de scénario.

## Principaux commits et PRs

- #62 backup/restore : HEAD observé `7df627b`, ouverte, approuvée par M1,
  revues M3/M4 demandées.
- #74 counts ETL/M3 : `0ebc762`, ouverte; revue M3 attendue.
- #75 ground truth/dataset/automatisation/documentation : HEAD observé
  `45a8643`, CI 5/5 verte, revue M3 demandée; timer non activé.
- Observabilité #15 : branche `feat/m2-etl-observability` depuis
  `origin/main`; commits `9925d4e`/`edcf0d9`, PR #76 ouverte, CI 5/5 verte.
  Pas encore déployé; configuration Prometheus et revue M1 attendues.

## Ce que les preuves ne démontrent pas

- La couverture saine ≥95 %, le lag p95 ≤90 s et la détection stale récurrente
  doivent être mesurés dans le protocole autorisé avec unités et dénominateurs.
- L’acceptation du loader #68 confirme la compatibilité de cette version; elle
  n’approuve pas le protocole d’évaluation ni les nouveaux labels.
- Les unités systemd proposées ne démontrent pas leur fonctionnement sur
  CloudLab puisqu’elles n’y sont ni installées ni activées.
- Une CI verte ne remplace pas les revues M1/M3/M4 ni les preuves live.

## Prochaines étapes

1. Finaliser et faire relire #15; M1 doit fournir le scrape Prometheus réel.
2. Obtenir les approbations de runs et la décision CF6C de M1/M3 avant tout
   nouvel usage ML; garder le candidat courant et ses preuves immuables.
3. Attendre les revues de #62, #74 et #75 sans fusionner sans autorisation.
4. Adapter ce bilan au barème de cours et compléter une démonstration croisée
   ETL → PostgreSQL → dataset → restauration si le protocole le demande.
