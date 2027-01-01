# Construction privée des datasets host

Utiliser le [protocole prospectif](host-prospectif-j10.md) et le
[catalogue v2](j10-execution.md). Les bornes proviennent de l’accord M1/M3
antérieur aux observations. Le run S2 importé le 1er janvier reste hors
partition. Le profil lab_api et les quatre UUID réservés restent hors de
l’extraction host. Les deux versions host nécessitent chacune un emplacement
neuf, privé et distinct.

## Préparer les entrées

- Obtenir les décisions M1/M3 par UUID, config hash et phase. Préparer une
  liste JSON indépendante des affectations attendues, au format
  `{"uuid":"train|validation|test"}`. Vérifier sa disjonction, l’ordre
  chronologique et les répétitions. En développement, retenir train et
  validation uniquement. Pour l’indépendant, exiger le gel M3 et
  l’autorisation préalable de lire les UUID test exacts.
- Préparer le snapshot NDJSON privé en reprenant le format et les filtres
  de [la lecture SQL validée](evidence/development-v1/read.sql). Adapter
  uniquement les cibles, les bornes et la liste autorisée. Garder le
  contrôle du registre réservé, la transaction en lecture seule et les
  métadonnées des autres runs host pour déceler les chevauchements.
  Limiter les lignes de features aux minutes complètes des UUID approuvés
  et aux seules cibles host. Conserver l’inventaire et son SHA-256.
- Pour l’indépendant, conserver à portée le développement host immuable
  et le SHA-256 de son manifeste fourni par le reçu. Utiliser le même
  contrat et les mêmes bornes train/validation. Un écart d’empreinte
  dans ces partitions bloque la remise.

## Commandes en staging privé

Dans une copie privée du checkout épinglé, appliquer l’adaptation
d’exporteur déjà revue. Le builder standard conserve son exigence de
trois partitions pour l’export scientifique.

```bash
set -euo pipefail
umask 077
patch -o data/datasets/development_exporter.py data/datasets/dataset_exporter.py \
  < docs/m2/evidence/development-v1/development-exporter.patch
export HOST_CODE_SHA="$(git rev-parse HEAD)"
```

Renseigner `HOST_MODE` avec `development` ou `independent`, `HOST_ACTION`
avec `dry-run` ou `build`, puis `HOST_SNAPSHOT`, `HOST_CATALOG`,
`HOST_ASSIGNMENTS`, `HOST_SOURCE_START`, `HOST_SOURCE_END`,
`HOST_TRAIN_END`, `HOST_VALIDATION_END`, `HOST_OUTPUT` et
`HOST_VERSION`. En mode indépendant, renseigner aussi
`HOST_DEVELOPMENT_ROOT` et `HOST_DEVELOPMENT_SHA`. Utiliser les dates UTC
explicitement approuvées. Exécuter d’abord en `dry-run`, puis en `build`
avec les mêmes champs, versions et fichiers privés.

```bash
python - <<'PY'
import json
import os
from datetime import datetime
from pathlib import Path

from data.datasets.build_dataset import load_approvals, prepare_dataset, summarize
from data.datasets.dataset_reader import DatasetSnapshot, feature_from_row, run_from_row
from data.datasets.dataset_splitter import SplitConfig
from ml.src.dataset_validation import (
    load_verified_dataset, load_verified_development_dataset, sha256_file,
)

env = os.environ
mode, action = env["HOST_MODE"], env["HOST_ACTION"]
if mode not in {"development", "independent"} or action not in {"dry-run", "build"}:
    raise SystemExit("Invalid mode or action")
targets = ("s1.host", "s2.host", "s3.host")
date = datetime.fromisoformat
features, runs = [], []
captured = None
with Path(env["HOST_SNAPSHOT"]).open() as source:
    for line in source:
        record = json.loads(line)
        if "captured" in record:
            if captured is not None:
                raise SystemExit("Duplicate snapshot timestamp")
            captured = date(record["captured"])
            continue
        is_run = "run" in record
        row = record["run" if is_run else "feature"]
        if row["target_id"] not in targets:
            raise SystemExit("Non-host target")
        keys = ("start_utc", "end_utc") if is_run else ("window_end", "ingested_at")
        for key in keys:
            if row[key]:
                row[key] = date(row[key])
        if is_run:
            runs.append(run_from_row(row))
        else:
            features.append(feature_from_row(row))
if captured is None:
    raise SystemExit("Missing snapshot timestamp")

expected = json.loads(Path(env["HOST_ASSIGNMENTS"]).read_text())
partitions = {"train", "validation"} if mode == "development" else {"train", "validation", "test"}
if set(expected.values()) != partitions:
    raise SystemExit("Wrong set of partitions")
snapshot = DatasetSnapshot(captured, date(env["HOST_SOURCE_START"]),
                           date(env["HOST_SOURCE_END"]), targets, features, runs)
approvals = load_approvals(Path(env["HOST_CATALOG"]), snapshot)
if set(expected) != set(approvals):
    raise SystemExit("Catalog and assignments differ")
eligible = [run for run in runs if run.run_id in approvals and run.end_utc is not None]
intervals = {
    target: [(run.start_utc, run.end_utc) for run in eligible if run.target_id == target]
    for target in targets
}
from datetime import timedelta
if any(not any(start <= f.window_end - timedelta(seconds=60) and f.window_end <= end
               for start, end in intervals[f.target_id]) for f in features):
    raise SystemExit("Snapshot includes unauthorized feature windows")
config = SplitConfig(date(env["HOST_TRAIN_END"]), date(env["HOST_VALIDATION_END"]), 360, 300)
result = prepare_dataset(snapshot, approvals, config)
if result.run_partitions != expected:
    raise SystemExit("Unexpected UUID placement or run omitted")
print(json.dumps(summarize(snapshot, result, len(approvals))["partitions"], indent=2))
if action == "dry-run":
    raise SystemExit(0)

output = Path(env["HOST_OUTPUT"])
version = env["HOST_VERSION"]
if not version or Path(version).name != version or version in {".", ".."}:
    raise SystemExit("Invalid version identifier")
if (output / version).exists() or (output / version).is_symlink():
    raise SystemExit("Dataset version already exists")
if mode == "development":
    from data.datasets.development_exporter import export_dataset
else:
    from data.datasets.dataset_exporter import export_dataset
root = export_dataset(snapshot, result, output, version, env["HOST_CODE_SHA"])
digest = sha256_file(root / "manifest.json")
if mode == "development":
    loaded = load_verified_development_dataset(root, digest)
else:
    prior = Path(env["HOST_DEVELOPMENT_ROOT"])
    load_verified_development_dataset(prior, env["HOST_DEVELOPMENT_SHA"])
    old = json.loads((prior / "manifest.json").read_text())
    new = json.loads((root / "manifest.json").read_text())
    if any(old[k] != new[k] for k in ("manifest_version", "feature_schema_version", "format", "split_policy")):
        raise SystemExit("Development contract changed")
    wanted = {"train", "validation"}
    if old["runs"] != [r for r in new["runs"] if r["partition"] in wanted]:
        raise SystemExit("Development run metadata changed")
    for partition in wanted:
        if old["partitions"][partition] != new["partitions"][partition]:
            raise SystemExit("Development partition metadata changed")
        for name in ("features.csv", "ground_truth.csv"):
            file = f"{partition}/{name}"
            if old["files"][file] != new["files"][file] or sha256_file(root / file) != sha256_file(prior / file):
                raise SystemExit("Development CSV changed")
    loaded = load_verified_dataset(root)
if any(item.window.profile != "host" for rows in loaded.partitions.values() for item in rows):
    raise SystemExit("Unexpected profile")
print(f"Private staged artifact: {root} manifest_sha256={digest}")
PY
if [ "$HOST_ACTION" = build ]; then
  (cd "$HOST_OUTPUT/$HOST_VERSION" && sha256sum --strict --check SHA256SUMS)
fi
```

La dernière commande concerne seulement un `build` terminé avec succès.
Comparer les classes et scénarios au protocole approuvé et joindre au reçu les
hashes des entrées, les exclusions, la distribution par scénario et les
révisions du builder et du loader. Pour le disque, consigner les segments
continus de prévision de 360 s + 300 s, la pente et la récupération.
Compter séparément les épisodes qui franchissent effectivement 80 %.
Contresigner l’autorisation d’évaluation avec le nouveau SHA du manifeste.
