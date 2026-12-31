# M3 - Runbook CloudLab ML

## Status

La PR #97 est integree. Cette procedure ne peut etre executee
sur les donnees reelles qu'apres publication et remise du dataset
J10 approuve par M2/M3.

Ne pas executer sur le candidat historique de 77 fenetres.

## 1. Prerequis

- Dataset immuable approuve par M2.
- Empreinte du manifeste communiquee par M2.
- Profils host et lab_api disponibles.
- Runs sains qualifies pour train.
- Classes normales et anormales en validation et test.
- Quatre runs held-out verifies sans exposition scientifique.
- CF6C exclu.
- Code revu, integre et versionne.

### Qualification scientifique J10 (M2/M3)

Suivre le [checklist de generation J10](https://github.com/aliiios/aiops-pfs/blob/main/docs/m2/j10-execution.md)
et la [remise de qualification M2](https://github.com/aliiios/aiops-pfs/blob/main/docs/m2/reconciliation-j10-20261229.md).
La reussite d'un import PostgreSQL ou l'existence d'un UUID ne
constitue pas une approbation scientifique.

Avant de lancer l'entrainement :

- Exiger des approvals M2 v2 pour chaque run admissible, avec UUID unique,
  `config_hash` verifie, `config_hash_verified`, `evidence_ref`, cible,
  profil et bornes UTC reconciles avec les preuves et le snapshot source.
  Verifier les phases, la qualite des fenetres et l'absence de conflit ou
  de contamination entre cibles. Conserver les exclusions explicites.
- Utiliser uniquement des runs sains approuves pour le train. Joindre
  les labels de ground truth aux observations separement, pour
  l'admissibilite, la calibration et l'evaluation. Les labels, phases,
  UUID et autres metadonnees de ground truth ne sont jamais des features
  d'entree du modele. Ajuster le preprocessing uniquement sur le train.
- Verifier les deux profils (host et lab_api), leurs classes en validation
  et test, les repetitions independantes des scenarios convenues avec
  M1/M2, ainsi que la couverture et la continuite exigees pour le forecast
  (six fenetres consecutives et cible a +300 s dans le meme segment et split).
  Exclure les transitions et fenetres non admissibles selon M2.
- Preserver la proposition J10 existante : fin train
  `2026-12-21T15:00:00Z`, fin validation `2026-12-26T20:30:00Z`,
  embargo de 660 s et partitions chronologiques disjointes par run.
  Ne pas reaffecter les runs historiques pour combler un manque.
  Toute extension necessaire exige une nouvelle proposition versionnee
  et un accord M1/M2/M3 avant le gel ; les collectes prospectives ne sont
  pas des affectations approuvees.
- Maintenir CF6C exclu du dataset ML et de toute evaluation.
- Verifier la remise du manifest immuable et de son SHA-256 par M2.
  Les brouillons d'approbation ne sont pas des approvals valides.

### Verification de non-exposition held-out

Les quatre UUID reserves dans le
[brouillon test M2](https://github.com/aliiios/aiops-pfs/blob/main/docs/m2/j10-drafts/test.draft.json)
doivent rester hors du developpement :

| Scenario | UUID reserve |
|---|---|
| healthy_variable | `2700cd26-a3c4-4b08-821e-f51d113391e1` |
| cpu_pressure | `5eb08ed8-d77d-4823-b887-3cb6d3b7fb07` |
| ram_pressure | `0cc0105c-8a19-4e34-9480-89b24985d7ba` |
| ram_pressure | `4b48f2ad-b56a-4e34-8711-272f8514303b` |

M3 doit confirmer explicitement, par une preuve datee et rattachee
aux UUID, que ni les observations ni les labels de ces runs n'ont
ete utilises pour l'EDA, l'ajustement du preprocessing, l'entrainement,
la calibration, le choix des features ou la selection des methodes.
Verifier les traces et jeux de developpement sans explorer le contenu
du test. Transmettre l'attestation a M2 avant la remise J10.

**Etat : confirmation M3 en attente.** Ne pas deduire cette confirmation
du seul passage des tests logiciels. Si une exposition est constatee ou
reste incertaine, bloquer la qualification, prevenir M2 et convenir d'un
test independant dans une nouvelle version ; ne jamais retirer cette
reserve silencieusement.

## 2. Environnement

Depuis la racine du depot :

    uv sync --project ml --locked

    uv run --project ml --locked python -m pytest tests/ml -q

    uv run --project ml --locked ruff check ml/src ml/train ml/eval tests/ml

Les variables suivantes doivent etre renseignees avec
des chemins et empreintes reellement approuves :

- DATASET_DIR
- APPROVED_MANIFEST_SHA256
- RELEASE_ID
- WORK_DIR

Utiliser un repertoire prive hors Git, deja cree avec permissions
restrictives. Ne pas remplacer une version existante. Executer les
commandes dans une session Bash dediee ; arreter au premier echec :

    set -euo pipefail

    sha256_file() {
        sha256sum < "$1" | cut -d ' ' -f 1
    }

    verify_sha256() {
        local path="$1" expected="$2"
        [[ "$expected" =~ ^[0-9a-f]{64}$ ]] &&
            [[ "$(sha256_file "$path")" == "$expected" ]] || {
                printf 'Empreinte invalide ou divergente : %s\n' "$path" >&2
                return 1
            }
    }

    record_sha256() {
        (set -C; printf '%s\n' "$2" > "$WORK_DIR/$1.sha256")
    }

`APPROVED_MANIFEST_SHA256` provient de la remise approuvee M2, et non
d'un calcul local utilise comme substitut a l'approbation. Verifier
avant toute utilisation du dataset :

    verify_sha256 "$DATASET_DIR/manifest.json" "$APPROVED_MANIFEST_SHA256"

Les empreintes consignees ci-dessous sont a conserver dans les preuves
de release protegees, avec la provenance, et a reprendre depuis ces
preuves lors d'une relance. Ne jamais recalculer une empreinte attendue
pour accepter un fichier qui a change. Aucune empreinte seule ne
constitue une approbation ou une preuve d'authenticite.

## 3. Entrainement et calibration

    uv run --project ml --locked python \
      -m ml.train.prepare_cloudlab_release \
      --dataset "$DATASET_DIR" \
      --approved-manifest-sha256 "$APPROVED_MANIFEST_SHA256" \
      --release-id "$RELEASE_ID" \
      --source-commit "$(git rev-parse HEAD)" \
      --output-dir "$WORK_DIR/candidate"

Le resultat est un candidat non deployable.

Le registre candidat est `candidate-registry.json`.
Immediatement apres la publication reussie, figer son empreinte
avant toute evaluation et en conserver la reference immuable :

    CANDIDATE_SHA256=$(sha256_file "$WORK_DIR/candidate/candidate-registry.json")
    record_sha256 candidate "$CANDIDATE_SHA256"

La commande `record_sha256` refuse de remplacer une preuve existante.
Lors d'une relance, reprendre `CANDIDATE_SHA256` depuis la preuve
de release enregistree, puis verifier le registre, sans le recalculer.

## 4. Evaluation de validation

Avant la commande :

    verify_sha256 "$DATASET_DIR/manifest.json" "$APPROVED_MANIFEST_SHA256"
    verify_sha256 "$WORK_DIR/candidate/candidate-registry.json" "$CANDIDATE_SHA256"

    uv run --project ml --locked python \
      -m ml.eval.evaluate_cloudlab_release \
      --dataset "$DATASET_DIR" \
      --approved-manifest-sha256 "$APPROVED_MANIFEST_SHA256" \
      --registry "$WORK_DIR/candidate/candidate-registry.json" \
      --registry-sha256 "$CANDIDATE_SHA256" \
      --partition validation \
      --output "$WORK_DIR/validation.json"

Apres evaluation reussie, consigner aussi l'empreinte du rapport :

    VALIDATION_SHA256=$(sha256_file "$WORK_DIR/validation.json")
    record_sha256 validation "$VALIDATION_SHA256"

Comparer F1, precision, recall, couverture,
faux positifs, delai de detection, MAE et RMSE.

## 5. Gel de la selection

Les variables HOST_METHOD, LAB_API_METHOD et FORECAST_METHOD
doivent correspondre a la decision issue de la validation.

Avant le gel, verifier le rapport contre son empreinte consignee :

    verify_sha256 "$WORK_DIR/validation.json" "$VALIDATION_SHA256"

    uv run --project ml --locked python \
      -m ml.eval.freeze_cloudlab_selection \
      --validation-report "$WORK_DIR/validation.json" \
      --host "$HOST_METHOD" \
      --lab-api "$LAB_API_METHOD" \
      --forecast "$FORECAST_METHOD" \
      --output "$WORK_DIR/selection.json"

Ne jamais choisir les methodes a partir du test. Apres le gel reussi,
consigner l'empreinte de la selection et la conserver sans modification :

    SELECTION_SHA256=$(sha256_file "$WORK_DIR/selection.json")
    record_sha256 selection "$SELECTION_SHA256"

Lors d'une relance, reprendre `SELECTION_SHA256` depuis cette preuve,
et non depuis une nouvelle mesure du fichier courant.

## 6. Evaluation finale

Ne proceder qu'apres confirmation held-out M3 et qualification M2
consignees, et apres verification des empreintes attendues :

    verify_sha256 "$DATASET_DIR/manifest.json" "$APPROVED_MANIFEST_SHA256"
    verify_sha256 "$WORK_DIR/candidate/candidate-registry.json" "$CANDIDATE_SHA256"
    verify_sha256 "$WORK_DIR/validation.json" "$VALIDATION_SHA256"
    verify_sha256 "$WORK_DIR/selection.json" "$SELECTION_SHA256"

    uv run --project ml --locked python \
      -m ml.eval.evaluate_cloudlab_release \
      --dataset "$DATASET_DIR" \
      --approved-manifest-sha256 "$APPROVED_MANIFEST_SHA256" \
      --registry "$WORK_DIR/candidate/candidate-registry.json" \
      --registry-sha256 "$CANDIDATE_SHA256" \
      --partition test \
      --selection "$WORK_DIR/selection.json" \
      --selection-sha256 "$SELECTION_SHA256" \
      --validation-report "$WORK_DIR/validation.json" \
      --output "$WORK_DIR/test.json"

Conserver le resultat sans modifier les seuils
ou les methodes d'apres les observations du test. Consigner son
empreinte pour la remise scientifique :

    TEST_SHA256=$(sha256_file "$WORK_DIR/test.json")
    record_sha256 test "$TEST_SHA256"

## 7. Promotion

Exiger un document approval.json explicitement approuve
et lie aux empreintes de la selection, des rapports,
du dataset, du registre et des configurations.

Son schema est defini dans `ml/train/release_approval.py`.
L'approbation doit provenir d'une remise explicite autorisee,
avec l'identite du responsable, la reference de preuve et les
empreintes de la selection, des rapports et de la release.
Obtenir `APPROVAL_SHA256` du responsable de cette remise ou de sa
preuve de reference protegee ; ne pas fabriquer une approbation
en calculant simplement le SHA-256 d'un JSON local.

Avant la promotion, comparer chaque fichier a l'empreinte deja
consignee ou communiquee :

    verify_sha256 "$WORK_DIR/candidate/candidate-registry.json" "$CANDIDATE_SHA256"
    verify_sha256 "$WORK_DIR/selection.json" "$SELECTION_SHA256"
    verify_sha256 "$WORK_DIR/validation.json" "$VALIDATION_SHA256"
    verify_sha256 "$WORK_DIR/test.json" "$TEST_SHA256"
    verify_sha256 "$WORK_DIR/approval.json" "$APPROVAL_SHA256"
    record_sha256 approval "$APPROVAL_SHA256"

En cas de relance, reprendre l'empreinte d'approbation deja
enregistree et verifier de nouveau les fichiers, sans reexecuter
`record_sha256` pour une preuve existante. Le CLI recoupe en plus les
identites et empreintes du dossier de preuves avant publication.

    uv run --project ml --locked python \
      -m ml.train.promote_cloudlab_release \
      --candidate "$WORK_DIR/candidate/candidate-registry.json" \
      --candidate-sha256 "$CANDIDATE_SHA256" \
      --selection "$WORK_DIR/selection.json" \
      --selection-sha256 "$SELECTION_SHA256" \
      --validation-report "$WORK_DIR/validation.json" \
      --test-report "$WORK_DIR/test.json" \
      --approval "$WORK_DIR/approval.json" \
      --approval-sha256 "$APPROVAL_SHA256" \
      --output-dir "$WORK_DIR/release"

La politique actuelle accepte Isolation Forest pour
les deux profils et la regression lineaire.

Si une autre methode gagne, coordonner une evolution
de la politique avec M4 avant promotion.

Ne jamais modifier la selection pour contourner ce controle.

## 8. Deploiement

Apres autorisation M1/M3/M4, utiliser le registre valide.

Commande de reference :

    uv run --project ml --locked python \
      -m ml.src.main \
      --model-registry "$WORK_DIR/release/registry.json"

Sur CloudLab, adapter les chemins et la configuration
au service et au montage en lecture seule approuves.

Ne jamais demarrer un second worker concurrent.

## 9. Validation operationnelle

- Verifier le chargement du registre.
- Verifier la fraicheur des fenetres traitees.
- Verifier les compteurs d'erreurs.
- Verifier les resultats PostgreSQL.
- Verifier le traitement par M4.
- Verifier les notifications sur une experience autorisee.
- Verifier l'absence de doublons.

## 10. Rollback

En cas d'echec, arreter le nouveau worker selon la
procedure de deploiement M1.

Restaurer le dernier registre approuve ou le mode
provisional apres decision coordonnee.

Ne pas supprimer les donnees, resultats ou preuves.

## 11. Preuves a conserver

- Commit source et versions des dependances.
- Dataset et manifeste approuves, approvals par UUID, bornes UTC et
  embargo, exclusions et attestation de non-exposition held-out M3.
- Empreintes de reference conservees pour chaque fichier consomme.
- Registre candidat et ses empreintes.
- Rapport de validation.
- Selection gelee.
- Rapport de test.
- Approbation de release.
- Registre valide.
- Validation M1/M3/M4.
