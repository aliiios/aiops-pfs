# Model Card - CloudLab AIOps

## Identification

- Responsable : M3 - Ali Saba
- Statut : en attente de validation scientifique
- Méthodes : MAD et Isolation Forest
- Profils : host et lab_api
- Usage : détection d'anomalies d'infrastructure

## Données d'entraînement

| Élément | Valeur |
|---|---|
| Version du dataset | En attente |
| SHA-256 du manifeste | En attente |
| Nombre de fenêtres train | En attente |
| Nombre de fenêtres validation | En attente |
| Nombre de fenêtres test | En attente |
| Runs autorisés | En attente de qualification |

## Configuration

- Isolation Forest : 100 arbres.
- Random seed : 42.
- Preprocessing : StandardScaler.
- Entraînement exclusivement sur données saines.
- Seuils calibrés sur validation uniquement.

## Performance réelle

| Méthode | Precision | Recall | F1 | Couverture |
|---|---|---|---|---|
| Static | Pending | Pending | Pending | Pending |
| MAD | Pending | Pending | Pending | Pending |
| Isolation Forest | Pending | Pending | Pending | Pending |

Les performances seront rapportées par profil,
cible et scénario.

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

En attente du dataset J10 et des résultats scientifiques.

Ne pas utiliser cette model card comme autorisation
de déploiement en production.
