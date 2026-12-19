# Isolation Forest — evaluation synthetique et model card

## Identification

- Version : if-synthetic-v1
- Statut : synthetique provisoire
- Methode : Isolation Forest (scikit-learn)
- Graine aleatoire : 42
- Nombre d'arbres : 100
- Contamination : auto
- Preprocessing : StandardScaler
- Score : -decision_function
- Seuil : 0.1264734121224158

## Features

Ordre obligatoire :

1. cpu_pct : pourcentage d'utilisation CPU
2. disk_pct : pourcentage d'utilisation disque

Les features sont provisoires, en attendant le contrat
des donnees reelles fourni par M2.

## Protocole scientifique

- Entrainement : 60 fenetres saines.
- Validation : 60 fenetres.
- Test : 60 fenetres.
- Separation chronologique stricte.
- Preprocessing ajuste exclusivement sur les donnees
  saines d'entrainement.
- Calibration des seuils sur validation uniquement.
- Pas d'ajustement sur le jeu de test.
- Label multivarie : anomalie CPU OU anomalie disque.
- Comparaison sur les memes 59 fenetres admissibles.
- Une fenetre inconnue exclue des metriques de
  classification dans chaque partition d'evaluation.

## Resultats de validation synthetique

| Methode | TP | TN | FP | FN | F1 |
|---|---:|---:|---:|---:|---:|
| Static | 18 | 35 | 0 | 6 | 0.857143 |
| MAD | 24 | 35 | 0 | 0 | 1.000000 |
| Isolation Forest | 24 | 30 | 5 | 0 | 0.905660 |

## Resultats de test synthetique

| Methode | TP | TN | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Static | 18 | 35 | 0 | 6 | 1.000000 | 0.75 | 0.857143 |
| MAD | 24 | 35 | 0 | 0 | 1.000000 | 1.00 | 1.000000 |
| Isolation Forest | 24 | 28 | 7 | 0 | 0.774194 | 1.00 | 0.872727 |

Couverture : 59/60, soit 98.33 %, pour chaque methode.

## Interpretation

MAD est la meilleure methode sur ce jeu de test
synthetique. Isolation Forest detecte toutes les fenetres
anormales mais genere sept faux positifs.

Le seuil statique manque six fenetres anormales.

Nous conservons MAD comme meilleure reference sur
cette evaluation synthetique.

Nous ne modifions pas les seuils en fonction des
resultats de test.

## Artefact et tracabilite

- Artefact : if-synthetic-v1.joblib
- Manifeste : ml/models/manifests/if-synthetic-v1.json
- SHA-256 : 26609cfae91717f3675558b43ee210c7b977acf8e275a4af2f5f327ef9056b4a
- Commit source : 8c7c37c45d34ab5b0ffe7716b899a2c5748f4502
- Taille locale : environ 107 KiB
- Python : 3.12.16
- Scikit-learn : 1.10.0

L'artefact contient le preprocessing, le modele
entraine, son seuil et son identifiant de version.

Le fichier binaire n'est pas stocke dans Git.
Les versions des dependances sont dans le manifeste.

Le chargement verifie le hash, la version, les
dependances, le seuil et l'ordre des features.

Charger uniquement des artefacts issus de sources
de confiance.

## Limites et travaux futurs

- Donnees exclusivement synthetiques.
- Seulement deux features provisoires.
- Trois partitions de petite taille.
- Le seuil MAD correspond a la borne superieure
  de la grille de calibration utilisee.
- Pas de preuve de generalisation sur CloudLab.
- Evaluation par fenetre, pas encore par episode.
- Les faux incidents par heure, delais de detection
  et scenarios repetes restent a evaluer.
- Le modele n'est pas valide pour la production.
- La distribution de l'artefact vers CloudLab reste
  a definir.

## Reproductibilite

Depuis la racine du depot :

uv run --project ml --locked python -m ml.eval.compare_models
