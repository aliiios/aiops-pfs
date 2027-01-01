# Model Card - CloudLab AIOps

## Identification

- Responsable : M3 - Ali Saba
- Statut : lab_api évalué indépendamment ; host en cours ; production non approuvée
- Méthodes : MAD et Isolation Forest
- Profils : host et lab_api
- Usage : détection d'anomalies d'infrastructure

## Données d'entraînement

| Élément | lab_api | host |
|---|---|---|
| Dataset développement | cloudlab-lab-api-development-v1 | En attente |
| Dataset indépendant | cloudlab-lab-api-independent-v1 | En attente |
| Runs train | 16 | En attente |
| Fenêtres train | 945 | En attente |
| Runs validation | 3 | En attente |
| Fenêtres validation | 75 | En attente |
| Runs test | 4 | En attente |
| Fenêtres test | 82 | En attente |

Empreintes et résultats détaillés :
[évaluation scientifique lab_api](lab-api-scientific-results.md).

## Configuration

- Isolation Forest : 100 arbres.
- Random seed : 42.
- Preprocessing : StandardScaler.
- Entraînement exclusivement sur données saines.
- Seuils calibrés sur validation uniquement.

## Performance réelle

### lab_api — Validation

| Méthode | Précision | Rappel | F1 | Couverture |
|---|---:|---:|---:|---:|
| Seuil statique | 100.00 % | 50.00 % | 66.67 % | 100.00 % |
| MAD | 100.00 % | 50.00 % | 66.67 % | 100.00 % |
| Isolation Forest | 88.89 % | 100.00 % | 94.12 % | 100.00 % |

### lab_api — Test indépendant

| Méthode | Précision | Rappel | F1 | Couverture |
|---|---:|---:|---:|---:|
| Seuil statique | 100.00 % | 16.67 % | 28.57 % | 100.00 % |
| MAD | 100.00 % | 33.33 % | 50.00 % | 100.00 % |
| Isolation Forest | 57.14 % | 100.00 % | 72.73 % | 100.00 % |

Voir le [rapport scientifique détaillé](lab-api-scientific-results.md).

Les résultats du profil host restent en attente de qualification.

## Prévision disque

| Méthode | MAE | RMSE | Couverture |
|---|---|---|---|
| Persistence | Pending | Pending | Pending |
| Linear regression | Pending | Pending | Pending |

## Sécurité et intégrité

- Artefacts et manifestes vérifiés par SHA-256.
- Registre de modèles versionné.
- Chargement uniquement depuis une source de confiance.
- Rejet des modèles non ajustés ou incompatibles.
- Approbation explicite avant promotion.
- Aucun fallback silencieux en cas de registre invalide.

## Utilisation et limites

Les scores d'anomalie signalent des observations inhabituelles.
Ils ne constituent pas une preuve de cause racine.

Les résultats inconnus ne doivent pas être interprétés
comme des observations normales.

Le déploiement final nécessite une validation scientifique
et une vérification opérationnelle M1/M3/M4.

## Approbation de la release

Le profil lab_api a terminé son évaluation indépendante. La qualification scientifique du profil host, la prévision disque et l'approbation explicite du registre de production restent nécessaires.

Ne pas utiliser cette model card comme autorisation
de déploiement en production.
