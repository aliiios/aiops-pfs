# M3 — Évaluation scientifique réelle du profil lab_api

## Statut au 1er janvier 2027

Le profil lab_api a été entraîné, calibré, gelé et évalué
sur des observations CloudLab indépendantes.

Les preuves d'évaluation ont été vérifiées par M2.
Cette évaluation ne constitue pas une autorisation
de mise en production.

## Protocole et données

- Entraînement : 16 runs, 945 fenêtres normales.
- Validation : 3 runs, 75 fenêtres, dont 8 anormales.
- Test indépendant : 4 runs, 82 fenêtres.
- Partitionnement chronologique et disjoint par run.
- Embargo : 660 secondes.
- Prétraitement ajusté uniquement sur le train.
- Calibration et sélection uniquement sur la validation.
- Aucun réentraînement après le gel de la sélection.
- Profil : lab_api ; cible : s3.lab-api.

## Résultats de validation

| Méthode | Précision | Rappel | F1 | Couverture |
|---|---:|---:|---:|---:|
| Seuil statique | 100.00 % | 50.00 % | 66.67 % | 100.00 % |
| MAD | 100.00 % | 50.00 % | 66.67 % | 100.00 % |
| Isolation Forest | 88.89 % | 100.00 % | 94.12 % | 100.00 % |

### Matrices de confusion

| Méthode | VP | VN | FP | FN | Inconnus |
|---|---:|---:|---:|---:|---:|
| Seuil statique | 4 | 67 | 0 | 4 | 0 |
| MAD | 4 | 67 | 0 | 4 | 0 |
| Isolation Forest | 8 | 66 | 1 | 0 | 0 |

## Résultats du test indépendant

| Méthode | Précision | Rappel | F1 | Couverture |
|---|---:|---:|---:|---:|
| Seuil statique | 100.00 % | 16.67 % | 28.57 % | 100.00 % |
| MAD | 100.00 % | 33.33 % | 50.00 % | 100.00 % |
| Isolation Forest | 57.14 % | 100.00 % | 72.73 % | 100.00 % |

### Matrices de confusion

| Méthode | VP | VN | FP | FN | Inconnus |
|---|---:|---:|---:|---:|---:|
| Seuil statique | 2 | 70 | 0 | 10 | 0 |
| MAD | 4 | 70 | 0 | 8 | 0 |
| Isolation Forest | 12 | 61 | 9 | 0 | 0 |

## Méthode retenue

Isolation Forest a été sélectionnée sur la validation,
avant l'accès aux observations indépendantes.

- F1 validation : 94.12 %.
- F1 test indépendant : 72.73 %.
- Rappel test : 100.00 %.
- Précision test : 57.14 %.
- Faux positifs test : 9.
- Seuil Isolation Forest gelé : 0.0711557532282514.

La baisse de performance entre validation et test
doit être prise en compte dans l'interprétation.
Le rappel élevé ne supprime pas le coût opérationnel
des faux positifs.

## Reproductibilité

- Dataset de développement :
  cloudlab-lab-api-development-v1.
- Dataset indépendant :
  cloudlab-lab-api-independent-v1.
- Manifeste développement SHA-256 :
  `ee6605544bc6c990a8c032afd86a5cc292e5718c1f4ff7fd9b9e2f7c83b1ab3c`.
- Manifeste indépendant SHA-256 :
  `e91aa73bcd16703d20e9b33659cc14ebd082f882061445a1105936354eef0951`.
- Rapport de validation SHA-256 :
  `fdc1edd32b1d14ae55e744d9d23dc0e4d054ab8be14b15aae5150b0bb82a55ef`.
- Rapport indépendant SHA-256 :
  `e600fc4df7b18f11dd256da431234c9a2bfdfe058916d3c3fef15761252484f1`.

Les artefacts, autorisations et inventaires privés
restent conservés hors Git.

## Limites

- Taille limitée du jeu indépendant.
- Nombre limité de répétitions expérimentales.
- Une validation par scénario n'est pas une preuve
  de généralisation à toutes les infrastructures.
- Le profil host et la prévision disque nécessitent
  leurs propres résultats scientifiques.
- L'activation du registre complet reste conditionnée
  par l'approbation de release et la validation opérationnelle.
