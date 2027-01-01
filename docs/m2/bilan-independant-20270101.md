# Bilan M2 du 1er janvier 2027

## Import factuel host

Le [reçu S1/S3](evidence/import-s1-s3-host-20270101.json) consigne deux
insertions, zéro conflit et zéro mise à jour. Le rejeu laisse les deux
lignes et leur version PostgreSQL inchangées. Le [reçu S2](evidence/import-s2-host-20270101.json)
établit une insertion et un rejeu inchangé. Les trois observations
terminées ont chacune 59/59 fenêtres SQL valides et 236/236 points pour
chacune des sept séries canoniques. Le lag ETL p95 est de 0 s sur 59
observations dans chaque période contrôlée.

## Dataset indépendant lab_api

`cloudlab-lab-api-independent-v1` a été publié dans l’espace privé sur S1
et S2. Les huit empreintes ont été vérifiées sur chaque copie. Les quatre
CSV train/validation sont identiques aux fichiers de développement
publiés. Les comptes sont 945 train, 75 validation et 82 test. Les quatre
runs du test respectent la séparation chronologique, l’embargo de 660 s
et les exclusions approuvées.

## Résultats indépendants vérifiés

M3 a évalué le candidat Isolation Forest gelé, seuil
`0.0711557532282514`. M2 a contrôlé les empreintes du rapport et du reçu,
leur rattachement au manifeste autorisé, à l’autorisation et aux artefacts
gelés, ainsi que la cohérence des comptes. Les trois méthodes sont
comparées sur les mêmes 82 fenêtres, dont 12 anomalies et 70 normales.

| Méthode | VP | VN | FP | FN | Précision | Rappel | F1 | Épisodes détectés |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Seuil statique | 2 | 70 | 0 | 10 | 100 % | 16,67 % | 28,57 % | 1/3 |
| MAD | 4 | 70 | 0 | 8 | 100 % | 33,33 % | 50,00 % | 1/3 |
| Isolation Forest gelée | 12 | 61 | 9 | 0 | 57,14 % | 100 % | 72,73 % | 3/3 |

Les trois épisodes ont été détectés dès leur première fenêtre de faute
éligible. L’origine du délai est cette fenêtre. Les fenêtres sont issues
de quatre runs seulement et sont corrélées dans le temps. Les 9 faux
positifs sur 70 fenêtres normales donnent 12,86 % sur cette cohorte.
Ces résultats portent sur les scénarios et cibles observés. Le reçu
détaille les empreintes et déclarations d’exécution dans le dossier privé.
M2 a vérifié les agrégats sans répéter l’évaluation.

## Profil host et preuves à compléter

| Preuve relevée | État |
|---|---|
| S1 et S3, 31 décembre 19:20 UTC | Deux observations interrompues. Preuves conservées dans #127. |
| S2, 31 décembre 19:20–20:20 UTC | Observation saine terminée et importée. |
| S1 et S3, 1er janvier 00:25–01:25 UTC | Deux observations terminées et importées. La référence M1 mentionne une observation passive sans partition. |
| S3 CPU, 1er janvier 14:28–14:38 UTC | Terminal interrompu, code 1. Seulement métadonnées et présence de preuves constatées. Aucun usage scientifique attribué. |
| RAM et disque host | Aucun nouveau run terminé relevé dans l’inventaire récent. #123 corrige le staging disque. La preuve de capacité M1 documente une pente projetée sous 80 %. |

Les trois observations terminées précèdent le créneau proposé du
1er janvier à 08:00 UTC. L’inventaire des sources ne donne aucune référence
à un accord qui leur attribuait une partition avant collecte. Elles
restent hors partition. Les intervalles historiques d’infrastructure
servent de contexte, avec leurs lacunes de couverture propres.

Pour qualifier les observations saines, rapprocher les références M1 de
coordination, l’attestation d’absence de maintenance et les décisions
individuelles. Pour le développement, obtenir une cohorte train saine
et des épisodes validation indépendants, avec cibles, bornes et répétitions
prévues. Pour le test host, préenregistrer un inventaire distinct,
préserver sa non-exposition et figer la sélection à partir du développement.

Pour le disque, disposer de plusieurs essais indépendants sur un
filesystem canonique et autorisé. Pour chaque prévision, garder 360 s
d’historique et 300 s d’horizon contigus dans le même segment, avec
mesures réelles de pente, pic et récupération. Distinguer les
croissances qui restent sous le seuil des franchissements établis par
les séries canoniques.

La présentation collective et son reçu restent suivis dans #16.
La qualification host et la remise scientifique restent suivies dans #13.
