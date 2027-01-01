# Bilan individuel technique — Membre 2

## Complément du 30 décembre 2026

J’ai rapproché les sources des lots de 24 et 17 runs de leurs reçus transactionnels, puis vérifié le transfert et les deux passages du service installé. Le premier a inséré huit runs et laissé 224 lignes inchangées. Le second a retrouvé 232 lignes inchangées, sans conflit ni mise à jour. La [matrice](reconciliation-j10-20261229.md#rapprochement-par-uuid-au-30-décembre) relie ces imports aux mesures de qualité et au catalogue.

Les quatre runs sains lab-api documentés ont atteint 237/237 fenêtres SQL valides et un lag p95 de 0 s. La mesure host prospective et le pilote automatique restent ouverts. La répétition isolée et le reçu opérationnel sont prêts pour la [présentation collective](presentation-16.md).

**Auteur :** Andahmou-Mouatassime

**Projet :** PFS AIOps — Niveau 1

**Périmètre :** Data Engineering et fiabilité des données

**Date :** 2026-12-27

## 1. Mission

Ma responsabilité consiste à assurer la collecte, la transformation,
le stockage, la qualité et la disponibilité des données utilisées
par les composants ML, API et monitoring du projet.

Le périmètre comprend PostgreSQL, le pipeline ETL, les contrats SQL,
la gestion du ground truth, les datasets versionnés, la rétention
et la restauration des données.

## 2. Contributions techniques

### PostgreSQL et contrats

- Schéma SQL versionné et migrations 001 à 005.
- Contraintes, clés, indexes, vues et rôles applicatifs.
- Contrat de consommation des features pour M3.
- Gestion des données manquantes sans remplacement artificiel par zéro.
- Validation des contraintes et des permissions en CI.

### Pipeline ETL

- Client Prometheus query_range avec retry borné.
- Fenêtres de collecte de 60 secondes alignées sur UTC.
- Normalisation, agrégation et classification de la qualité.
- Upsert transactionnel et checkpoint durable.
- Reprise après interruption et protection contre les doublons.
- Correction du comptage des échantillons intégrée par la PR #74.

### Ground truth et datasets

- Import transactionnel et idempotent des métadonnées expérimentales.
- Réconciliation des runs terminés et interrompus.
- Séparation chronologique par run.
- Exclusion des fenêtres incomplètes, non approuvées ou ambiguës.
- Vérification de la provenance de configuration.
- Manifest versionné, SHA-256, data card et dictionnaire.
- Publication immuable des datasets.
- Protection contre les changements de génération pendant l'import.

### Sauvegarde et disaster recovery

- Sauvegarde PostgreSQL et réplication sur S2.
- Copie chiffrée hors CloudLab.
- Vérification des archives par SHA-256.
- Restauration dans une instance PostgreSQL isolée.
- Contrôle des tables, cursors et privilèges.
- Politique de rétention et scénarios de panne jetables.

### Observabilité ETL

- Endpoints internes /health et /metrics.
- Healthcheck Compose.
- Indicateurs de fraîcheur du cursor, lag et durées de cycle.
- Compteurs de lignes insérées et mises à jour.
- Observation distincte des dépendances PostgreSQL et Prometheus.
- Conservation de l'état Prometheus lors des cycles sans requête.
- Logs structurés sans exposition de credentials.

## 3. Résultats vérifiés

### Import des expériences

| Indicateur | Résultat |
|---|---:|
| Nouvelles insertions | 148 |
| Transition running vers done | 1 |
| Conflits | 0 |
| Enregistrements inchangés au rejeu | 149 |
| Runs terminés lors de l'audit | 151 |
| Runs interrompus | 5 |

L'audit du 27 décembre confirme que les expériences actuellement
importées ciblent s3.lab-api.

Quatre runs possèdent une approbation de configuration vérifiée.
Les 147 autres runs terminés ne disposent pas encore
d'approbation enregistrée.

Voir dataset-readiness-20261227.md.

### Dataset candidat

Version : cloudlab-lab-api-20261227-candidate-v1.

| Indicateur | Résultat |
|---|---:|
| Fenêtres source | 8904 |
| Fenêtres valides | 8903 |
| Fenêtres partielles | 1 |
| Train | 10 |
| Validation | 59 |
| Test | 8 |
| Exclusions auditées | 8827 |
| Checksums valides | 8/8 sur chaque noeud |

Le dataset a été vérifié sur node-0 et node-1.

Le candidat reste réservé aux tests d'intégration.
Il ne constitue pas le dataset scientifique final J10.

CF6C a été identifié et est exclu des futurs splits selon la
politique implémentée. Le candidat publié reste immuable.

### Restauration indépendante

Preuve du 26 décembre 2026 :

| Indicateur | Mesure | Objectif |
|---|---:|---:|
| RPO | 1315.519 s | <= 3600 s |
| RTO | 10 s | <= 900 s |
| Tables vérifiées | 8 | Concordance |
| Feature rows restaurées | 35336 | Concordance |
| Cursors restaurés | 2 | Concordance |

La restauration a utilisé une copie chiffrée locale indépendante
de CloudLab, avec vérification des privilèges et des checksums.

Ces résultats concernent une restauration documentée et ne
garantissent pas un RPO/RTO identique pour toutes les périodes.

## 4. Validation automatisée

- PR #75 : 220 tests data réussis, 10 tests PostgreSQL
  ignorés dans le contexte local.
- PR #76 : 212 tests data réussis, 10 tests PostgreSQL
  ignorés dans le contexte local.
- Intégration locale sender / worker : 9/9 avec rsync/rrsync
  et persistance PostgreSQL simulée.
- Tests offsite restore : 6/6.
- Tests de rétention et scénarios jetables précédemment validés.
- CI GitHub : cinq jobs réussis pour les PR #62, #75 et #76
  lors des dernières vérifications.

Les suites PostgreSQL d'intégration ont également réussi en CI.

## 5. Traçabilité des contributions

| PR | Contribution | Dernier état vérifié |
|---|---|---|
| #62 | Backup et restauration | Fusionnée à `0c8917a`, CI 5/5, M1/M3/M4 approuvent |
| #80 | Privilèges de restauration M4 et shebangs | `3d3e33e`, CI 5/5, revue M4 demandée |
| #74 | Correction du count ETL | Fusionnée |
| #75 | Ground truth et datasets | Fusionnée |
| #76 | Observabilité ETL | Fusionnée |

Les contributions historiques couvrent également les migrations
SQL, le client Prometheus, le contrat ML et le déploiement ETL.

## 6. Choix techniques à expliquer

- La transaction garantit la cohérence entre features et checkpoint.
- L'idempotence permet le rejeu sans création de doublons.
- Les NULL et indicateurs de qualité distinguent absence de mesure
  et valeur numérique réelle.
- Le split par run limite les fuites entre partitions.
- Les labels proviennent des preuves expérimentales, pas des features.
- La copie hors CloudLab réduit la dépendance à l'infrastructure.
- RPO et RTO mesurent respectivement la perte potentielle de données
  et le délai de reprise.

## 7. Limites et travaux restants

- Le dataset final J10 nécessite davantage d'approbations,
  de preuves et de couverture expérimentale.
- Le candidat de 77 fenêtres reste limité à l'intégration.
- Le run observé sur S2 a 59/59 fenêtres SQL valides et un lag p95 de
  0 s sur 59 slots. L’acceptation host reste à documenter sur la cohorte
  prospective approuvée.
- Le scrape ETL partagé a été validé dans le
  [suivi CloudLab](cloudlab-validation-20261228.md).
- L’importeur a été utilisé en mode ponctuel. Les cycles automatiques
  restent soumis à la coordination infrastructure.
- Les expérimentations disque/DB doivent rester isolées de S1.
- La présentation collective et la revue de son reçu restent à réaliser.

## 8. Conclusion

Le développement principal du périmètre M2 est réalisé et testé.

Les garanties de stockage, de reprise, d'intégrité et de traçabilité
ont été démontrées sur les périmètres documentés.

La finalisation nécessite les validations opérationnelles,
les données expérimentales approuvées et la coordination avec
les autres membres, sans prétendre que les critères non mesurés
sont déjà satisfaits.

## 9. Documentation associée

- [postgresql](postgresql.md)
- [prometheus_client](prometheus_client.md)
- [etl](etl.md)
- [datasets](datasets.md)
- [DATA_CARD](DATA_CARD.md)
- [dataset_data_dictionary](dataset_data_dictionary.md)
- [ground_truth_automation](ground_truth_automation.md)
- [backup_restore_validation](backup_restore_validation.md)
- [dataset-readiness-20261227](dataset-readiness-20261227.md)

Ce bilan technique sera adapté au format académique final
si un gabarit est fourni par l'encadrant.
- [etl-operational-audit-20261227](etl-operational-audit-20261227.md)

[Matrice des sept lots](PLAN.md) · [Démo et questions techniques](soutenance-m2.md)
