# Décisions par run pour la remise intermédiaire lab_api

[Feuille des 19 UUID](evidence/decisions-19-lab-api.csv). **M1 et M3 : merci de répondre par UUID** dans la PR, avec la décision, son motif et sa référence. Plusieurs lignes peuvent être regroupées dans un commentaire. Format :

| UUID complet | M1 : provenance, config, cible, intervalle/phases | M3 : usage et partition proposée | Réserve ou preuve manquante |
|---|---|---|---|
| … | accepté / refusé / à compléter + référence | accepté / refusé / à compléter + référence | … |

M2 consignera chaque décision après rapprochement. Une approbation générale de la PR valide la documentation seulement. Le CSV est une feuille de revue ; le builder consomme un catalogue v2 revu séparément.

## Lecture des colonnes

La feuille reprend l’audit SQL READ ONLY du 31 décembre à 13:46 UTC. Les comptes de couverture portent sur toutes les fenêtres UTC de 60 s entièrement dans le run. La couverture est le rapport valides/attendues. Les deux dernières colonnes de fenêtres ne retiennent que les minutes valides sans chevauchement, en phase stable et sous réserve d’approbation. Les minutes de récupération et de transition ne sont pas proposées comme exemples. Le statut SQL décrit l’import. Les empreintes sont celles des fichiers présents dans le [manifeste M1 #79](https://github.com/aliiios/aiops-pfs/blob/b160bfb5427d4d060492edde36f34f52e168f6ab/docs/m1/scenario-evidence/2026-12-27/manifest.json) (SHA-256 du manifeste : 39fdcbecf0422ce7c8657c3bf5a1affaaabeddf6fc8ba2525fc091f3b88de464). Retrouver configuration et artefacts par UUID ; la colonne preuve donne la corroboration du brouillon.

| Partition proposée | Scénario | Runs | Normales potentielles | Faute potentielle |
|---|---|---:|---:|---:|
| Train | healthy_variable | 16 | 945 | 0 |
| Validation | healthy_variable | 1 | 59 | 0 |
| Validation | cpu_pressure | 1 | 4 | 4 |
| Validation | ram_pressure | 1 | 4 | 4 |

## Préparation du build

Après les décisions individuelles, M2 crée une **nouvelle** entrée de travail v2 par run accepté (UUID, config_hash vérifié, evidence_ref, label sain ou phases validées). Pour cette remise, limiter le catalogue aux UUID explicitement retenus dans la feuille. Vérifier le hash des entrées, l’unicité des UUID, le profil, l’absence de CF6C et de tout UUID du brouillon test. Utiliser le snapshot privé immuable avec tous les runs concurrents de la période pour détecter les chevauchements. Depuis le checkout revu, compte PG de lecture configuré, exécuter le diagnostic suivant :

~~~bash
python -m data.datasets.build_dataset \
  --target s3.lab-api --start 2026-12-20T22:37:00Z --end 2026-12-26T20:42:00Z \
  --train-end 2026-12-21T15:00:00Z --validation-end 2026-12-26T20:30:00Z \
  --history-s 360 --forecast-horizon-s 300 --approvals "${APPROVALS_V2:?catalogue revu}"
~~~

La plage inclut les 19 candidats et satisfait la contrainte de fin de snapshot postérieure à l’embargo. Elle se termine avant le premier des quatre runs réservés. Contrôler les comptes effectivement obtenus par UUID, classe et partition et consigner les exclusions. Les totaux ci-dessus supposent 19 décisions favorables.

**Décision de format à obtenir de M3 en parallèle.** Le [builder v1](../../data/datasets/build_dataset.py) refuse la publication avec une partition vide. Ici le test comporte zéro run par construction. Pour remettre un artefact train/validation aujourd’hui, convenir d’un format intermédiaire versionné et d’un chemin de consommation M3 compatible, puis les valider avant export. Conserver le contrat v1, éviter tout faux test et garder les quatre UUID réservés. La remise approuvée devra avoir sa propre version, son manifeste SHA-256, une Data Card précisant le périmètre, et un reçu de vérification par M3.
