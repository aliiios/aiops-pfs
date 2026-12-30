# M3 - Runbook CloudLab ML

## Status

Procedure applicable apres integration de la PR #97
et publication du dataset J10 approuve.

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

Utiliser un repertoire prive hors Git.
Ne pas remplacer une version existante.

## 3. Entrainement et calibration

    uv run --project ml --locked python \
      -m ml.train.prepare_cloudlab_release \
      --dataset "$DATASET_DIR" \
      --approved-manifest-sha256 "$APPROVED_MANIFEST_SHA256" \
      --release-id "$RELEASE_ID" \
      --source-commit "$(git rev-parse HEAD)" \
      --output-dir "$WORK_DIR/candidate"

Le resultat est un candidat non deployable.

Le registre candidat est candidate-registry.json.

## 4. Evaluation de validation

    uv run --project ml --locked python \
      -m ml.eval.evaluate_cloudlab_release \
      --dataset "$DATASET_DIR" \
      --approved-manifest-sha256 "$APPROVED_MANIFEST_SHA256" \
      --registry "$WORK_DIR/candidate/candidate-registry.json" \
      --registry-sha256 "$CANDIDATE_SHA256" \
      --partition validation \
      --output "$WORK_DIR/validation.json"

Consigner les empreintes dans les preuves de release.

Comparer F1, precision, recall, couverture,
faux positifs, delai de detection, MAE et RMSE.

## 5. Gel de la selection

Les variables HOST_METHOD, LAB_API_METHOD et FORECAST_METHOD
doivent correspondre a la decision issue de la validation.

    uv run --project ml --locked python \
      -m ml.eval.freeze_cloudlab_selection \
      --validation-report "$WORK_DIR/validation.json" \
      --host "$HOST_METHOD" \
      --lab-api "$LAB_API_METHOD" \
      --forecast "$FORECAST_METHOD" \
      --output "$WORK_DIR/selection.json"

Ne jamais choisir les methodes a partir du test.

## 6. Evaluation finale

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
ou les methodes d'apres les observations du test.

## 7. Promotion

Exiger un document approval.json explicitement approuve
et lie aux empreintes de la selection, des rapports,
du dataset, du registre et des configurations.

Son schema est defini dans ml/train/release_approval.py.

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
- Dataset et manifeste approuves.
- Registre candidat et ses empreintes.
- Rapport de validation.
- Selection gelee.
- Rapport de test.
- Approbation de release.
- Registre valide.
- Validation M1/M3/M4.
