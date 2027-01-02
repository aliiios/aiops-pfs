# M3 - Bilan individuel

## Responsable

Ali Saba - M3 : Machine Learning, détection d'anomalies,
prévision et évaluation scientifique.

## 1. Objectif

Transformer les métriques d'observabilité en résultats
exploitables pour la détection et l'anticipation des incidents.

Comparer les méthodes simples et les modèles ML afin de
justifier leur valeur ajoutée sur des données réelles.

## 2. Architecture

Prometheus -> ETL M2 -> PostgreSQL -> Worker M3 -> M4

L'entraînement est réalisé hors ligne sur un dataset
versionné et approuvé.

Le worker réalise l'inférence toutes les 60 secondes
et publie ses résultats dans analysis_results.

## 3. Méthodes implémentées

### Seuil statique

Détecter les dépassements des limites CPU et disque.
Les seuils provisoires sont fixés à 80 %.

### MAD

Apprendre la médiane et la dispersion des observations
saines pour chaque cible et métrique enregistrée.

Le score utilise l'écart absolu à la médiane,
normalisé par la MAD.

Une dispersion nulle produit un résultat indisponible.

### Isolation Forest

Détecter les comportements multivariés inhabituels.

- Modèle indépendant pour host et lab_api.
- StandardScaler ajusté sur le train sain.
- 100 arbres.
- Random seed : 42.
- Score : -decision_function.
- Calibration uniquement sur validation.

### Prévision disque

Comparer la persistance et la régression linéaire.

- Six observations historiques consécutives.
- Horizon de prédiction : 300 secondes.
- Seuil de saturation provisoire : 80 %.

## 4. Features utilisées

Profil host :

- cpu_pct
- ram_pct
- disk_pct
- net_rx_Bps
- net_tx_Bps
- net_err_ps

Profil lab_api :

- cpu_pct
- ram_pct
- latency_ms
- err_pct
- availability

L'ordre des features est vérifié au chargement
et pendant l'inférence.

## 5. Garanties scientifiques

- Entraînement exclusivement sur des runs sains.
- Séparation chronologique train/validation/test.
- Aucun run partagé entre partitions.
- Embargo temporel conforme au manifeste approuvé.
- Calibration uniquement sur validation.
- Gel des méthodes avant l'évaluation test.
- Exclusion de CF6C.
- Vérification des empreintes des données et modèles.

## 6. Contributions principales

| Contribution | Référence |
|---|---|
| Protocole scientifique | PR #70 |
| Chargement de datasets | PR #68 |
| Registre des modèles | PR #69 |
| Validation des scénarios sains | PR #95 |
| Pipeline CloudLab | PR #97 |
| Dégradation réseau contrôlée | PR #108 |

L'intégration distante du scénario réseau relève
de la coordination M1/M3 dans la PR #110.

## 7. Validation technique

Les tests automatisés couvrent notamment :

- Validation des entrées et des datasets.
- Rejet des scénarios non sains à l'entraînement.
- Ajustement et calibration des modèles.
- Vérification des artefacts.
- Protection du jeu de test.
- Publication avec approbation explicite.
- Idempotence du worker.
- Contrôle du scénario réseau et récupération.

Les résultats détaillés sont conservés dans les PR
et les rapports de validation correspondants.

## 8. Évaluation scientifique finale

Le profil lab_api a été évalué sur CloudLab.

- 945 fenêtres normales d'entraînement.
- 75 fenêtres de validation.
- 82 fenêtres de test indépendant.
- Isolation Forest : F1 validation 94.12 %.
- Isolation Forest : F1 test 72.73 %.

Voir les [résultats scientifiques lab_api](lab-api-scientific-results.md).

Le profil host et l'évaluation réelle de prévision disque
restent en cours de qualification.

Les résultats synthétiques ne constituent pas une preuve
de généralisation sur CloudLab.

## 9. Limites

- Dépendance à la qualité et à la diversité des données.
- Couverture expérimentale encore incomplète.
- Risque de dérive du comportement normal.
- Absence de réentraînement automatique.
- Prévision linéaire sensible aux changements de tendance.
- Modèles d'anomalie non équivalents à un diagnostic causal.
- Validation opérationnelle finale encore nécessaire.

## 10. Reproductibilité

Consulter :

- ml/README.md
- docs/m3/evaluation_protocol_v1.md
- docs/m3/isolation_forest_synthetic_v1.md

Les modèles finaux devront être associés aux empreintes
du dataset, de la configuration, du code et des artefacts.

## 11. Travaux restants

Le profil lab_api a terminé son entraînement,
sa calibration, son gel et son évaluation indépendante.

Les travaux restants concernent :

- Qualification des observations host.
- Publication du dataset host de développement.
- Entraînement et calibration du profil host.
- Évaluation de la prévision disque.
- Gel de la sélection host.
- Évaluation indépendante host autorisée.
- Approbation et composition du registre dual-profile.
- Déploiement coordonné avec M1 et M4.
- Validation opérationnelle et démonstration finale.
