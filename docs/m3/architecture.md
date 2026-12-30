# M3 - Architecture Machine Learning

## Architecture fonctionnelle

~~~mermaid
flowchart TD
    A[M1 - Prometheus] --> B[M2 - ETL]
    B --> C[(PostgreSQL)]
    C --> D[Dataset J10 versionne et approuve]
    D --> E[Train sain]
    D --> F[Validation]
    D --> G[Test independant]
    E --> H[Entrainement MAD et Isolation Forest]
    H --> I[Calibration]
    F --> I
    I --> J[Selection et gel]
    J --> K[Evaluation finale]
    G --> K
    K --> L[Approbation explicite]
    L --> M[Registre valide]
    C --> N[Worker inference 60 s]
    M --> N
    N --> O[Static - MAD - Isolation Forest]
    N --> P[Persistence - Regression lineaire]
    O --> Q[(analysis_results)]
    P --> Q
    Q --> R[M4 - Incidents et notifications]
~~~

## Separation des responsabilites

- M1 : infrastructure, collecte et experimentations.
- M2 : ETL, PostgreSQL, ground truth et datasets.
- M3 : detection, prediction et evaluation scientifique.
- M4 : incidents, alertes, API et visualisation.

## Entrainement hors ligne

L'entrainement utilise uniquement les observations saines
approuvees. La calibration utilise la validation.

Les methodes retenues sont gelees avant le test final.

Les artefacts sont publies dans un registre versionne
apres verification scientifique et approbation explicite.

## Inference continue

Le worker traite les fenetres de 60 secondes.

Il valide le profil, les features et leur qualite.

Il publie des resultats deterministes et idempotents
dans analysis_results.

Un resultat inconnu ne constitue pas un resultat normal.

## Modes de fonctionnement

- Provisional : seuils statiques et prevision disque.
- Model registry : ajoute MAD et Isolation Forest valides.

Un registre invalide empeche le demarrage.

## Securite

- Connexion PostgreSQL via AIOPS_ML_DSN.
- Permissions SQL limitees au role ML.
- Artefacts de confiance uniquement.
- Verification des empreintes SHA-256.
- Registre monte en lecture seule.
- Aucun secret ou modele binaire publie dans Git.

## Etat actuel

Le pipeline est implemente et teste.

Le passage au registre CloudLab valide reste conditionne
par le dataset J10, l'evaluation et l'approbation finale.

## Interface avec M4

Le worker M4 regroupe les resultats par cible
et par combinaison kind:metric.

La priorite est appliquee dans chaque groupe :

- Anomalies : isolation_forest > mad > static.
- Previsions : linear > persistence.

Seuls les resultats valides avec une decision
exploitable participent a la selection.

Isolation Forest utilise metric=multivariate.

Le scenario E2E conserve deux types d'incidents :

- anomaly:multivariate : anomalie globale.
- anomaly:<metrique> : anomalie individuelle MAD/static.

La selection actuellement autorisee pour la promotion
est Isolation Forest pour host et lab_api, et linear
pour la prevision disque.

Toute modification de cette politique doit etre
coordonnee avec M4.

Une fusion future des incidents par cible relevera
d'une PR M4 distincte, apres accord collectif.
