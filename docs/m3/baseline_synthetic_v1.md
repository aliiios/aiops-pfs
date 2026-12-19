# Evaluation initiale des baselines sur donnees synthetiques

## Objectif

Comparer une baseline a seuil fixe et une baseline robuste
mediane/MAD avant integration des donnees reelles CloudLab.

## Protocole experimental

- Configuration : baseline-dev-v1
- Graine aleatoire : 42
- Nombre total de fenetres : 180
- Entrainement : 60 fenetres saines
- Validation : 60 fenetres
- Test : 60 fenetres
- Separation chronologique stricte
- Calibration du seuil MAD sur validation uniquement
- Evaluation sur les memes observations admissibles
- Une observation inconnue par partition d'evaluation

Seuils candidats MAD :
1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 8 et 10.

Selection : F1 maximal, puis minimum de faux positifs,
puis seuil le plus eleve en cas d'egalite.

## Resultats sur test synthetique

| Feature | Methode | Seuil | TP | TN | FP | FN | F1 |
|---|---|---:|---:|---:|---:|---:|---:|
| CPU | Statique | 80 | 6 | 47 | 0 | 6 | 0.667 |
| CPU | MAD | 10 | 12 | 47 | 0 | 0 | 1.000 |
| Disque | Statique | 80 | 12 | 47 | 0 | 0 | 1.000 |
| Disque | MAD | 10 | 12 | 47 | 0 | 0 | 1.000 |

Couverture : 59/60, soit 98.33 %, pour chaque methode.

## Interpretation

La baseline MAD detecte six fenetres anormales CPU
supplementaires sans faux positifs sur cette fixture.

Pour le disque, les deux methodes obtiennent les memes
resultats. Le seuil fixe reste une reference pertinente.

## Limites

Ces performances concernent exclusivement des donnees
synthetiques simples et ne constituent pas une validation
sur une infrastructure reelle.

Le seuil MAD selectionne correspond a la borne superieure
de la grille de calibration. Il n'est pas valide pour
CloudLab a ce stade.

La baseline statique conserve un seuil operationnel fixe,
alors que MAD est calibre sur la validation.

Les metriques par episode, les delais de detection et les
faux incidents par heure restent a evaluer.

## Reproductibilite

Executer depuis la racine du depot :

uv run --project ml --locked python -m ml.eval.compare_baselines

Validation technique initiale : 82 tests passes.
