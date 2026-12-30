# Génération J10 après validation

Les candidatures issues de la matrice sont prêtes par partition :
[train](j10-drafts/train.draft.json),
[validation](j10-drafts/validation.draft.json) et
[test](j10-drafts/test.draft.json). Chaque fichier contient uniquement
des demandes en attente. Le chargeur refuse ce format de brouillon.
Les hashes observés servent à rapprocher les preuves et le snapshot SQL.
Ils ne constituent pas une déclaration d’approbation.

## Entrées à obtenir

1. Prendre les UUID, cibles, éventuels changements de scénarios ainsi
   que les dates et phases confirmés. Vérifier le config hash et le
   lien d’évidence pour chaque UUID sur le snapshot de lecture retenu.
2. Créer un fichier d’approbations v2 distinct des brouillons. Utiliser
   `{"version":2,"runs":[...]}`, un UUID unique par entrée et les champs
   `run_id`, `evidence_ref`, `config_hash` et `config_hash_verified`.
   Après vérification, les runs entièrement sains portent `label: "normal"`.
   Les runs phasés portent `phases` avec `phase`, `start_utc` et `end_utc`.
   Reprendre baseline, fault et récupération selon les phases validées.
   Les rampes et transitions restent hors labels binaires. Voir le
   [catalogue existant](../../data/catalog/approvals/cloudlab-20261220.json).
3. Consigner les bornes source, fins train/validation, liste des cibles,
   paramètres d’embargo et Git SHA validés. Vérifier la distribution
   par profil et scénario dans les partitions. Réserver les runs test
   ayant passé la vérification held-out. Maintenir CF6C hors ML.

## Commandes sur un snapshot autorisé

Depuis la racine du dépôt, avec le venv ETL actif et un compte PostgreSQL
en lecture seule pointant vers le snapshot retenu, renseigner les
variables ci-dessous avec les paramètres validés. Garder le même
snapshot immuable entre dry-run et export. Ne pas afficher le DSN
ni les secrets. Les options de génération ont été exécutées en
local sur la fixture de [répétition](soutenance-repetition.md).

```bash
set -euo pipefail
: "${J10_START:?borne source UTC}" "${J10_END:?borne source UTC}"
: "${J10_TRAIN_END:?borne train UTC}" "${J10_VALIDATION_END:?borne validation UTC}"
: "${J10_TARGETS_FILE:?une cible validée par ligne}" "${J10_APPROVALS:?JSON v2 approuvé}"
: "${J10_VERSION:?version nouvelle}" "${J10_SOURCE_REVISION:?SHA du code source}"
mapfile -t targets < "$J10_TARGETS_FILE"
test "${#targets[@]}" -gt 0
target_args=()
for target in "${targets[@]}"; do
    test -n "$target"
    target_args+=(--target "$target")
done
build_args=(
    --start "$J10_START" --end "$J10_END" "${target_args[@]}"
    --train-end "$J10_TRAIN_END" --validation-end "$J10_VALIDATION_END"
    --history-s 360 --forecast-horizon-s 300 --approvals "$J10_APPROVALS"
)
umask 077
staging=$(mktemp -d)
python -m data.datasets.build_dataset "${build_args[@]}" | tee "$staging/dry-run.txt"
sha256sum "$J10_APPROVALS" "$J10_TARGETS_FILE" > "$staging/inputs.sha256"
```

Vérifier les trois partitions, la couverture qualité et les exclusions
au dry-run. Une partition non vide ne garantit pas la couverture du
protocole #70. Confirmer en particulier le train sain uniquement et les
deux classes et répétitions en validation/test. Après décision de gel
et autorisation de produire l’artefact, exécuter dans la même session :

```bash
sha256sum -c "$staging/inputs.sha256"
test ! -e "$staging/$J10_VERSION"
python -m data.datasets.build_dataset "${build_args[@]}" \
    --publish --output-root "$staging" --version "$J10_VERSION" \
    --source-revision "$J10_SOURCE_REVISION"
PYTHONPATH="$PWD" python docs/m2/demo/verify_dataset.py "$staging/$J10_VERSION"
(cd "$staging/$J10_VERSION" && sha256sum -c SHA256SUMS)
```

L’option `--publish` écrit ici dans le répertoire privé de staging.
Revoir le manifest, le dictionnaire, la data card et les comptes d’exclusion
avant tout transfert. Comparer la liste des UUID exportés avec la répartition
validée par M3, les cibles/profils/scénarios attendus et les règles de forecast
dans des fenêtres contiguës. Confirmer la version et le hash manifest puis
utiliser le [transfert coordonné S1/S2](datasets.md#13-secure-delivery-to-m3).
Le destinataire vérifie les checksums avant mise à disposition du dossier.
Aucune opération ne réécrit le candidat immuable existant.

## Élargissement du train après #84

Le brouillon train contient 16 candidats pour 945 fenêtres potentielles.
Les 14 ajouts proviennent des runs de #84 qui se terminent au plus tard
à la borne train existante du 21 décembre à 15:00 UTC. Les 145 candidats
restants ne sont pas réaffectés. La fin validation du 26 décembre à
20:30 UTC, l’embargo 660 s, les quatre UUID held-out et l’exclusion CF6C
sont préservés. Les brouillons validation et test restent identiques.
Aucun UUID de la cohorte #84 ne figure dans le catalogue formel.

[Preuve #84](evidence/healthy-candidates-pr84-20261227.json) et
[plan d’import distinct #87](import-plan-pr87-20261228.md). Les fenêtres
persistées de #84 portent sur la cohorte présélectionnée pour sa couverture.
Le p95 opérationnel reste à mesurer sur un intervalle sain fixé à l’avance.

## Disposition des runs importés depuis #87

Le [reçu d’import](evidence/import-5-pr87-s1-20261228.json) couvre cinq UUID.
Les quatre runs sains cumulent 237/237 fenêtres valides sur les relevés
archivés. Leur ajout à un split exige des preuves de phase, des approbations
et une revue des bornes avec M1/M3. Le run `container_failure` compte
0/4 fenêtre valide pendant la panne. Conserver ses quatre fenêtres partielles
comme preuve d’interruption et le garder hors des splits actuels.
Les cinq UUID restent hors des brouillons. La répartition, l’embargo de
660 s et les quatre UUID held-out restent ceux de la proposition initiale.

## Reprise après l’intégration du chargeur et du protocole M3

#68 et #70 sont intégrées. #97 à `0873a88` attend un manifest
approuvé par SHA-256. La préparation M3 ajuste sur train et calibre
sur validation. M3 doit encore confirmer la non-utilisation des
quatre UUID réservés pour l’évaluation, puis geler son candidat avant
l’évaluation held-out.

Le catalogue de main conserve ses quatre approbations historiques.
Les brouillons restent à 16/3/4 candidats et en attente de revue.
Les trois fins supplémentaires connues restent hors du lot #87.
L’inventaire publié ne contient pas de nouveau run disque ou réseau
qualifié. La capacité mesurée de #96 permet d’évaluer une pente
sous le seuil sur le papier. Pour qualifier un forecast, il faut
un filesystem jetable, un mapping validé vers la série de profil
`host`, ainsi que six fenêtres valides et contiguës et la cible à
+300 s dans le même segment et le même split. Les métadonnées
`completed`/exit 0 sont importables en `done`, et une fin
`failed_or_interrupted` en `aborted`. Préserver partial/missing,
les phases incomplètes et l’exclusion CF6C. Une reprise de nettoyage
doit conserver tous les fichiers transférables après publication de
la fin. Cette correction est suivie dans la revue M2 de #96.

La mesure et le gel attendent les décisions par run et les
répétitions host/réseau/disque/interruption et CPU/RAM. Bornes
conservées : fin train le 21 décembre à 15:00 UTC et fin validation
le 26 décembre à 20:30 UTC. L’embargo de 660 s, les quatre UUID
held-out et les versions publiées sont préservés.


## Qualification incrémentale CloudLab du 28 décembre

La [matrice incrémentale](evidence/run-qualification-increment-20261228.csv)
ajoute 18 candidats sains de profil `lab_api`, dont les trois fins déjà
signalées après #87. Les 18 sont absents de `experiment_runs`. Les hashes
du config et du résumé k6 observés, les bornes UTC, les 1 063/1 063
fenêtres persistées valides, les comptes k6 et les slots de lag sont
consignés. Les 421 734 requêtes k6 ont zéro échec dans ces résumés.
Les intervalles vérifiés sont postérieurs aux deux bornes de développement.
Ils ne fournissent donc aucun ajout au train ou à la validation avec
les bornes actuelles. Garder la liste de test réservée à ses quatre UUID.

#100 ne qualifie aucun run host. Le catalogue contient toujours les quatre
approbations historiques. Le delta de #97 à `181e0c5` introduit le gel
du choix sur validation et les contrôles de hachage des rapports et
approbations avant sélection finale. Le dossier J10 reste au stade de
préparation jusqu’aux preuves de phase par run, à la décision sur les
répétitions et à la confirmation du held-out. L’embargo de 660 s ainsi
que CF6C hors ML restent applicables.


#101 ajoute un chemin de collecte host passive et de remise isolée. Il
reste en revue M2 pour l’alias SSH S1 et la préservation des preuves en
cas de nouveau fetch. Les tests locaux confirment le format d’entrée
du parseur M2. Aucun run host n’a été produit par cette PR à ce stade.


## Second incrément et remise host

Les six fins lab_api supplémentaires portent le lot factuel à 24 UUID
absents de PostgreSQL. Le [plan exact](import-plan-24-20261228.md)
consigne les checksums, la précondition SQL et les comptes de rejeu
attendus. Les six runs se terminent après les périodes de train et de
validation. Les quatre UUID held-out et les trois brouillons restent
inchangés. Le catalogue versionné contient toujours quatre approbations.

#100 est intégrée. #101 est approuvée par M2 sur le correctif de remise.
Aucun artefact host qualifié, nouveau run réseau, disque ou interruption
n’est apparu dans les inventaires consultés. #97 reste à `181e0c5`.
La preuve M3/M4 partagée depuis le précédent suivi est un contrôle
d’intégration synthétique. La confirmation des UUID held-out et des
répétitions réelles reste à consigner avant le gel.

## December 29 handoff

Use the [24-run import receipt](evidence/import-24-s1-20261228.json)
to reconcile provenance with the approved-input request. Import status
and scientific approval are separate. The
[qualification handoff](reconciliation-j10-20261229.md) records the
additional 17 candidates, the prospective collection proposal and the
pending held-out confirmation. The current partitions stay fixed.
